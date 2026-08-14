# Construction Cost Estimator (MVP)

A working prototype that turns a 2D floor plan (or manually entered room
list) into a material Bill of Quantities (BOQ) and a cost estimate, with
Excel/PDF export. Built and tested in this sandbox with the Flask test
client (no network available here) — run it locally with `python app.py`
to use it in a browser.

## What actually works right now

- **`dxf_parser.py`** — a dependency-free ASCII DXF reader. Extracts wall
  segments and closed room polygons (LWPOLYLINE/POLYLINE), computes area
  and perimeter (shoelace formula), and matches TEXT/MTEXT labels to rooms
  by point-in-polygon. Tested against `sample_data/sample_plan.dxf`
  (3 rooms, verified correct areas: 168 / 224 / 80 sqft).
- **`estimator.py`** — converts room geometry into a BOQ using
  per-sqft/per-100-sqft consumption coefficients (cement, steel, sand,
  aggregate, bricks, plaster, flooring, paint, doors/windows, electrical
  and plumbing points), then rolls up contractor margin, contingency, and
  GST into a grand total and a cost-per-sqft figure.
- **`rates.json` + `rate_provider.py`** — all coefficients and unit rates
  live in one editable JSON file, accessed through a `RateProvider`
  interface so the pricing source can be swapped without touching the
  estimation logic.
- **`obj_parser.py`** — a dependency-free Wavefront OBJ reader for a
  *3D* house model. Reads each named `o`/`g` group as one room, takes its
  axis-aligned bounding box, and reports footprint area, perimeter, and
  wall height — feeding the exact same `Room` objects the DXF path uses.
  Tested against `sample_data/sample_model.obj` (3 box rooms matching the
  DXF sample's dimensions exactly, to cross-check both paths agree) and
  confirmed to produce an *identical* cost estimate to the 2D path
  (₹1,435,323.87 grand total either way).
- **`app.py`** — a Flask app: upload a DXF (2D plan, auto-fills the room
  list), or upload an OBJ (3D model, same), or type rooms in by hand —
  hit calculate, see the BOQ broken down by category, download it as
  Excel or PDF. A dedicated **`/rates`** page lets you override any
  material's unit price (and the contractor margin / contingency / tax
  percentages) with your own local supplier quotes, right in the browser
  — no JSON editing required — with the changes written back to
  `rates.json` and a one-click "reset to bundled defaults" if you want to
  start over. Consumption coefficients (how much cement per sqft, etc.)
  stay read-only here on purpose — those are engineering ratios, not
  prices; edit `rates.json` directly if you need to recalibrate those.
- Verified end-to-end (DXF upload → prefill → estimate → export, OBJ
  upload → prefill → estimate → export, a malformed OBJ failing
  gracefully, and rate-editing → save → new estimate reflects the new
  price → reset restores defaults) via Flask's test client — see the
  bottom of this file for the actual sample output numbers.

## What this is *not* (be clear-eyed about this)

- **3D support is bounding-box takeoff, not real BIM understanding.**
  `obj_parser.py` reads a plain 3D mesh's *geometry* (room = named group's
  bounding box), not semantic BIM data — it has no idea what's a wall vs.
  a window vs. furniture, so it cannot count doors/windows or detect wall
  material the way a real IFC/BIM pipeline could. It only works if each
  room was exported as its own named group, and box-shaped (or close to
  it) — an L-shaped or curved room's bounding box will overstate its real
  floor area. This gets you real, working 3D-to-cost for typical
  rectangular rooms today; true BIM semantics need `ifcopenshell` (see
  "Extending" below).
- **Not scanned-plan/PDF aware.** If your only "2D plan" is a raster image
  or a flattened PDF, this can't read it — you'd need a vision-model-based
  room/wall detector, or just enter room areas manually (which is fully
  supported and takes under a minute for a typical house).
- **Rates are indicative, not live.** `rates.json` ships with generic
  placeholder unit prices (marked in `_meta`). `rate_provider.py` includes
  a documented `CachedLiveRateProvider` *stub* showing exactly where and
  how to wire in a real market-rate API — it isn't connected to one,
  because this sandbox has no network access to build and test that
  integration honestly.
- **Coefficients are thumb rules, not a structural BOQ.** Standard,
  published construction-industry ratios (e.g. ~0.4 bags cement/sqft,
  ~4 kg steel/sqft for an RCC-framed house) get you within roughly ±15%
  for a typical residential build — good enough for early budgeting, not
  for a tender document. A real BOQ needs a structural engineer's design.

## Deploying (e.g. via GitHub + a host like Render/Railway/Fly.io)

GitHub itself only stores and version-controls the code — it doesn't run
a Flask app (GitHub Pages is static-sites-only). The usual pattern is:
push this repo to GitHub, then connect a host (Render, Railway, Fly.io,
Heroku, PythonAnywhere, etc.) to that repo for it to build and run.

**Environment variables to set in your host's dashboard** (not in the
GitHub repo itself — `.gitignore` already excludes `.env` so secrets never
get committed):

| Variable | Required? | Purpose |
|---|---|---|
| `SECRET_KEY` | **Yes**, in production | Signs Flask's session cookie. The app now refuses to start without one unless `FLASK_DEBUG=true`. Generate a real one with `python -c "import secrets; print(secrets.token_hex(32))"` — never reuse the placeholder in `.env.example`. |
| `FLASK_DEBUG` | No | Leave unset or `false` in production (enables the interactive debugger and auto-reload otherwise — a real security risk if left on publicly). |
| `PORT` | Usually auto-set by the platform | Render/Railway/Heroku inject this themselves; the app already reads it (`os.environ.get("PORT", 5000)`), so you typically don't set it yourself. |
| `RATES_PATH` | No | Only needed if you want `rates.json` to live somewhere other than the app folder — see the persistence caveat below. |

Copy `.env.example` to `.env` for local development (already gitignored).
For an actual host, set these as real environment variables in its
dashboard, not in a file.

**Important limitation — read before relying on saved rates in
production:** most free/hobby tiers (Render free, Railway hobby, Heroku
dynos) use an **ephemeral filesystem** — any changes written to
`rates.json` via the `/rates` editor, and the in-memory `_RESULTS` dict
that export links depend on, are wiped on every restart/redeploy (which
happens often — dyno sleep/wake, new deploys, etc.). For a real multi-user
deployment: move rate storage to a real database or an attached
persistent volume (point `RATES_PATH` at it), and replace `_RESULTS` with
a database or Redis-backed store instead of an in-memory dict.

**Production server:** `app.run()` (Flask's dev server) is not meant for
production. This repo now ships a `Procfile` (`web: gunicorn app:app`) for
platforms that use one, and `gunicorn` is in `requirements.txt` — most
hosts will pick this up automatically; if yours needs an explicit start
command, use `gunicorn app:app`.

## Running it locally

```bash
cd cost-estimator
pip install -r requirements.txt
cp .env.example .env   # then edit .env, at minimum leave FLASK_DEBUG=true for local dev
python app.py
# open http://127.0.0.1:5000
```

Try it immediately with the bundled sample: on the home page, upload
`sample_data/sample_plan.dxf`, review the pre-filled 3 rooms, click
Calculate.

## Project structure

```
cost-estimator/
├── app.py              Flask routes (2D/3D upload, manual entry, rates editor, estimate, export)
├── dxf_parser.py        Dependency-free ASCII DXF reader (2D plan)
├── obj_parser.py         Dependency-free Wavefront OBJ reader (3D model)
├── estimator.py            Room/ProjectInput -> BOQ -> EstimateResult
├── rate_provider.py         Static JSON rates today; live-API adapter stub
├── export_utils.py          Excel (openpyxl) + PDF (reportlab) generation
├── rates.json                 Editable coefficients & unit rates (edited in-app via /rates)
├── rates.default.json          Pristine backup used by the "reset to defaults" button
├── requirements.txt
├── templates/
│   ├── index.html               DXF upload + OBJ upload + manual room entry
│   ├── results.html             BOQ by category + cost summary
│   └── rates.html                In-browser rate editor
├── static/style.css
└── sample_data/
    ├── sample_plan.dxf        2D sample: 3 rooms, 168/224/80 sqft
    └── sample_model.obj       3D sample: same 3 rooms, same dimensions
```

## Extending toward the original vision

**1. Real DXF/DWG parsing (robustness)**
Swap `dxf_parser.py` for [`ezdxf`](https://ezdxf.mannheim.io/) — handles
binary DXF, all DXF versions, blocks/inserts, layers, arcs/splines in
walls, and DWG via `ODAFileConverter`. The `ParsedPlan` shape in this repo
was deliberately kept close to what `ezdxf` gives you, so this swap is
mostly a rewrite of the `parse_dxf_*` functions, not the rest of the app.

**2. True 3D model / BIM input**
Use [`ifcopenshell`](https://ifcopenshell.org/) to read IFC files exported
from Revit/ArchiCAD/SketchUp+plugins. IFC carries actual semantic
quantities (`IfcWall`, `IfcWindow`, `IfcSlab`, material layers, quantity
sets) — this is the honest path to "3D model → accurate material takeoff,"
far more reliable than trying to infer materials from a bare mesh.

**3. Scanned/PDF plan support**
Add a vision-model pass (e.g. a multimodal LLM or a trained CV model) that
detects room boundaries and OCRs room labels/dimensions from a raster
plan, then feeds the same `Room` objects this app already consumes. Keep
manual review/correction in the UI regardless — automated plan reading
will make mistakes on real-world drawings.

**4. Live market rates**
Implement `CachedLiveRateProvider._fetch_live_rate()` in `rate_provider.py`
against a real commodities/materials price API for steel/cement/etc.,
keep labour rates in the static JSON (labour rarely has a public API —
source from local contractor rate cards), and always keep the
static-fallback behavior for resilience.

**5. Production hardening**
Replace the in-memory `_RESULTS` dict with a real database, add user
accounts if multi-tenant, move the Flask dev server to Gunicorn/behind
nginx, and add input validation/rate limiting on the upload endpoint.

## Sample output (from the bundled sample plan, 3 rooms, 566 sqft carpet → ~680 sqft BUA)

```
Material & Labour Subtotal:  INR 1,057,718.40
Contractor Margin (10%):     INR   105,771.84
Contingency (5%):            INR    52,885.92
Pre-tax Total:                INR 1,216,376.16
GST (18%):                    INR   218,947.71
GRAND TOTAL:                  INR 1,435,323.87
Cost per sqft (BUA):           INR      2,534.12
```

(Numbers will vary once you replace `rates.json` with real local supplier
quotes — that's the point of keeping it in one editable file.)
