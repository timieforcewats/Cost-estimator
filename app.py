"""
app.py — Construction Cost Estimator (Flask web app)

Run locally:
    pip install -r requirements.txt
    python app.py
    -> open http://127.0.0.1:5000

Two ways to provide the plan:
  1. Upload an ASCII DXF file (2D CAD plan) — room polygons are auto-detected.
  2. Manually enter rooms (name + area, and optional perimeter) — no CAD
     file needed. Useful when you only have a scanned/PDF plan, since this
     sandbox does not include OCR/image-based room detection (see README
     for how to add that with a vision model).
"""
import io
import os
import json
import uuid

from flask import Flask, render_template, request, send_file, session, redirect, url_for

from dxf_parser import parse_dxf_text
from obj_parser import parse_obj_text
from estimator import Room, ProjectInput, estimate, rooms_from_parsed_plan, rooms_from_parsed_model
from rate_provider import StaticRateProvider
from export_utils import export_to_excel, export_to_pdf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RATES_PATH = os.environ.get("RATES_PATH", os.path.join(BASE_DIR, "rates.json"))


def _load_dotenv_if_present():
    """Minimal .env loader (no python-dotenv dependency needed). Only sets
    a variable if it isn't already set in the real environment, so real
    platform env vars (Render/Railway/Heroku dashboard, etc.) always win
    over a local .env file."""
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


_load_dotenv_if_present()

DEBUG = os.environ.get("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-secret-not-for-production"
    else:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. Generate one with "
            "`python -c \"import secrets; print(secrets.token_hex(32))\"` "
            "and set it in your deployment platform's environment variables "
            "(or in a local .env file for development)."
        )

app = Flask(__name__)
app.secret_key = SECRET_KEY

# In-memory store of last computed estimate per session (demo-grade; use a
# real DB/session store for multi-user production use — see README
# "Deploying" section for why this and rates.json edits don't survive
# restarts on most free-tier hosts).
_RESULTS = {}


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/parse-dxf", methods=["POST"])
def parse_dxf():
    """Upload a DXF, auto-extract rooms, and drop into the manual-entry form
    pre-filled so the user can review/correct before estimating."""
    file = request.files.get("dxf_file")
    if not file or file.filename == "":
        return render_template("index.html", error="Please choose a DXF file.")
    try:
        text = file.read().decode("utf-8", errors="replace").splitlines(keepends=True)
        parsed = parse_dxf_text(text)
        rooms = rooms_from_parsed_plan(parsed)
    except Exception as e:
        return render_template("index.html", error=f"Could not parse DXF: {e}")

    if not rooms:
        return render_template(
            "index.html",
            error=("No closed room polygons found in that DXF. Rooms must be "
                   "closed LWPOLYLINE/POLYLINE entities. You can still enter "
                   "rooms manually below."),
        )
    return render_template("index.html", prefill_rooms=rooms, project_name=file.filename)


@app.route("/parse-obj", methods=["POST"])
def parse_obj():
    """Upload a 3D model (Wavefront OBJ), auto-extract room bounding boxes,
    and drop into the manual-entry form pre-filled so the user can
    review/correct before estimating."""
    file = request.files.get("obj_file")
    if not file or file.filename == "":
        return render_template("index.html", error="Please choose an OBJ file.")
    units = request.form.get("obj_units", "ft")
    up_axis = request.form.get("obj_up_axis", "z")
    try:
        text = file.read().decode("utf-8", errors="replace").splitlines(keepends=True)
        parsed = parse_obj_text(text, up_axis=up_axis)
        rooms = rooms_from_parsed_model(parsed, source_units=units)
    except Exception as e:
        return render_template("index.html", error=f"Could not parse OBJ: {e}")

    if not rooms:
        return render_template(
            "index.html",
            error=("No named room groups found in that OBJ. Rooms must be "
                   "'o <name>' or 'g <name>' groups, each with its own "
                   "vertices. You can still enter rooms manually below."),
        )
    return render_template("index.html", prefill_rooms=rooms, project_name=file.filename)


@app.route("/rates", methods=["GET"])
def rates_page():
    """Editable table of every material's unit price (and its consumption
    coefficient, shown read-only for context) so a user can override the
    defaults with real local supplier quotes without hand-editing JSON."""
    with open(RATES_PATH, "r") as f:
        data = json.load(f)
    categories = {k: v for k, v in data.items() if k not in ("_meta", "overheads")}
    return render_template("rates.html", categories=categories,
                            overheads=data.get("overheads", {}),
                            meta=data.get("_meta", {}),
                            saved=request.args.get("saved") == "1")


@app.route("/rates/save", methods=["POST"])
def rates_save():
    """Persist edited unit_rate (and overhead %) values back to rates.json.
    Consumption coefficients are intentionally NOT editable here — those
    are engineering ratios, not prices; edit rates.json directly if you
    need to recalibrate coefficients themselves."""
    with open(RATES_PATH, "r") as f:
        data = json.load(f)

    for key, value in request.form.items():
        if key.startswith("rate__"):
            _, category, material = key.split("__", 2)
            if category in data and material in data[category]:
                try:
                    data[category][material]["unit_rate"] = float(value)
                except ValueError:
                    pass
        elif key.startswith("overhead__"):
            _, field = key.split("__", 1)
            if "overheads" in data and field in data["overheads"]:
                try:
                    data["overheads"][field] = float(value)
                except ValueError:
                    pass

    currency = request.form.get("currency")
    if currency:
        data.setdefault("_meta", {})["currency"] = currency

    with open(RATES_PATH, "w") as f:
        json.dump(data, f, indent=2)

    return redirect(url_for("rates_page", saved="1"))


@app.route("/rates/reset", methods=["POST"])
def rates_reset():
    """Restore the bundled default rates.json from the packaged backup."""
    backup_path = os.path.join(BASE_DIR, "rates.default.json")
    if os.path.exists(backup_path):
        with open(backup_path, "r") as f:
            data = json.load(f)
        with open(RATES_PATH, "w") as f:
            json.dump(data, f, indent=2)
    return redirect(url_for("rates_page", saved="1"))


@app.route("/estimate", methods=["POST"])
def do_estimate():
    names = request.form.getlist("room_name")
    areas = request.form.getlist("room_area")
    perims = request.form.getlist("room_perimeter")
    num_floors = int(request.form.get("num_floors", 1))
    project_name = request.form.get("project_name") or "Untitled Project"
    location = request.form.get("location", "")

    rooms = []
    for name, area, perim in zip(names, areas, perims):
        if not name or not area:
            continue
        try:
            area_val = float(area)
        except ValueError:
            continue
        perim_val = float(perim) if perim else None
        rooms.append(Room(name=name, floor_area_sqft=area_val, perimeter_ft=perim_val))

    if not rooms:
        return render_template("index.html", error="Please add at least one room with a valid area.")

    project = ProjectInput(rooms=rooms, num_floors=num_floors,
                            location=location, project_name=project_name)
    provider = StaticRateProvider(RATES_PATH)
    result = estimate(project, provider)

    result_id = str(uuid.uuid4())
    _RESULTS[result_id] = result
    session["last_result_id"] = result_id

    return render_template(
        "results.html",
        result=result,
        result_id=result_id,
        category_subtotals=result.category_subtotals(),
    )


@app.route("/export/<result_id>/<fmt>")
def export(result_id, fmt):
    result = _RESULTS.get(result_id)
    if not result:
        return redirect(url_for("index"))
    if fmt == "xlsx":
        buf = export_to_excel(result)
        return send_file(buf, as_attachment=True,
                          download_name=f"{result.project.project_name}_BOQ.xlsx",
                          mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if fmt == "pdf":
        buf = export_to_pdf(result)
        return send_file(buf, as_attachment=True,
                          download_name=f"{result.project.project_name}_estimate.pdf",
                          mimetype="application/pdf")
    return redirect(url_for("index"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=DEBUG, host="0.0.0.0", port=port)
