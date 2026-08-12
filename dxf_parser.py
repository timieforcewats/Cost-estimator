"""
dxf_parser.py
-------------
A minimal, dependency-free ASCII DXF reader.

DXF (R12-style ASCII, which nearly every CAD tool can export) is a plain-text
group-code/value format, so it can be parsed without any third-party library.
This parser extracts what the cost estimator needs from a 2D floor plan:

  * LINE / LWPOLYLINE / POLYLINE entities  -> wall segments
  * Closed LWPOLYLINE/POLYLINE entities     -> candidate room boundaries
  * TEXT / MTEXT entities                   -> room labels (e.g. "Bedroom 1")

Limitations (documented, not hidden):
  * Only handles ASCII DXF (not binary DXF, and not DWG - convert DWG/binary
    DXF to ASCII DXF first, e.g. via `ODAFileConverter` or Fusion360/AutoCAD
    "Save As DXF R12/2000 ASCII").
  * Assumes a single, unrotated, unscaled coordinate system (typical for a
    plan exported directly from CAD in real-world units, e.g. mm or ft).
  * Room *area* comes from a polygon (shoelace formula); if a plan only has
    wall centerlines and no closed room polylines, the estimator's manual
    room entry mode should be used instead, or rooms should be reconstructed
    from wall segments (a much harder, error-prone graph problem this parser
    intentionally does not attempt, to avoid silently wrong areas).

For robust production use with arbitrary real-world DXF/DWG/RVT/IFC files
from any CAD tool, swap this module for `ezdxf` (DXF/DWG) and/or
`ifcopenshell` (BIM/IFC, which also carries 3D wall/room data) - see
README.md "Extending to real CAD/BIM files".
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field


@dataclass
class WallSegment:
    x1: float
    y1: float
    x2: float
    y2: float
    layer: str = "0"

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)


@dataclass
class RoomPolygon:
    points: list  # list of (x, y)
    layer: str = "0"
    label: str | None = None

    @property
    def area(self) -> float:
        """Shoelace formula, returns absolute area in drawing units^2."""
        pts = self.points
        n = len(pts)
        if n < 3:
            return 0.0
        s = 0.0
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            s += x1 * y2 - x2 * y1
        return abs(s) / 2.0

    @property
    def perimeter(self) -> float:
        pts = self.points
        n = len(pts)
        if n < 2:
            return 0.0
        p = 0.0
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            p += math.hypot(x2 - x1, y2 - y1)
        return p


@dataclass
class TextLabel:
    x: float
    y: float
    text: str


@dataclass
class ParsedPlan:
    walls: list = field(default_factory=list)
    rooms: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    units_hint: str = "unknown"


def _iter_dxf_pairs(lines):
    """Yield (group_code:int, value:str) pairs from raw DXF lines."""
    it = iter(lines)
    for code_line in it:
        try:
            value_line = next(it)
        except StopIteration:
            break
        code_line = code_line.strip()
        value_line = value_line.rstrip("\n").rstrip("\r")
        try:
            code = int(code_line)
        except ValueError:
            continue
        yield code, value_line


def parse_dxf_file(path: str) -> ParsedPlan:
    with open(path, "r", errors="replace") as f:
        lines = f.readlines()
    return parse_dxf_text(lines)


def parse_dxf_text(lines) -> ParsedPlan:
    plan = ParsedPlan()
    pairs = list(_iter_dxf_pairs(lines))

    i = 0
    n = len(pairs)
    while i < n:
        code, val = pairs[i]

        if code == 0 and val == "LINE":
            entity, i = _consume_entity(pairs, i)
            x1 = entity.get(10, 0.0); y1 = entity.get(20, 0.0)
            x2 = entity.get(11, 0.0); y2 = entity.get(21, 0.0)
            layer = entity.get("layer", "0")
            plan.walls.append(WallSegment(x1, y1, x2, y2, layer))
            continue

        if code == 0 and val in ("LWPOLYLINE", "POLYLINE"):
            entity, verts, closed, i = _consume_polyline(pairs, i)
            layer = entity.get("layer", "0")
            if len(verts) >= 2:
                for k in range(len(verts) - 1):
                    x1, y1 = verts[k]; x2, y2 = verts[k + 1]
                    plan.walls.append(WallSegment(x1, y1, x2, y2, layer))
                if closed and len(verts) >= 2:
                    x1, y1 = verts[-1]; x2, y2 = verts[0]
                    plan.walls.append(WallSegment(x1, y1, x2, y2, layer))
            if closed and len(verts) >= 3:
                plan.rooms.append(RoomPolygon(points=verts, layer=layer))
            continue

        if code == 0 and val in ("TEXT", "MTEXT"):
            entity, i = _consume_entity(pairs, i)
            x = entity.get(10, 0.0); y = entity.get(20, 0.0)
            text = entity.get(1, "")
            if text:
                plan.labels.append(TextLabel(x, y, text))
            continue

        if code == 9 and val == "$INSUNITS":
            # DXF unit codes: 1=inches,2=feet,4=mm,5=cm,6=m ... (subset)
            if i + 1 < n and pairs[i + 1][0] == 70:
                unit_map = {"0": "unspecified", "1": "in", "2": "ft",
                            "4": "mm", "5": "cm", "6": "m"}
                plan.units_hint = unit_map.get(pairs[i + 1][1], "unknown")
            i += 1
            continue

        i += 1

    _attach_labels_to_rooms(plan)
    return plan


def _consume_entity(pairs, i):
    """Consume group codes for a simple entity (LINE/TEXT) until next code==0."""
    entity = {}
    n = len(pairs)
    i += 1
    while i < n and pairs[i][0] != 0:
        code, val = pairs[i]
        if code == 8:
            entity["layer"] = val
        else:
            try:
                entity[code] = float(val)
            except ValueError:
                entity[code] = val
        i += 1
    return entity, i


def _consume_polyline(pairs, i):
    """Consume LWPOLYLINE (or classic POLYLINE+VERTEX...SEQEND) group codes."""
    n = len(pairs)
    entity_type = pairs[i][1]
    entity = {}
    verts = []
    closed = False
    i += 1

    if entity_type == "LWPOLYLINE":
        cur_x = None
        while i < n and pairs[i][0] != 0:
            code, val = pairs[i]
            if code == 8:
                entity["layer"] = val
            elif code == 70:
                try:
                    closed = (int(float(val)) & 1) == 1
                except ValueError:
                    pass
            elif code == 10:
                cur_x = float(val)
            elif code == 20 and cur_x is not None:
                verts.append((cur_x, float(val)))
                cur_x = None
            i += 1
        return entity, verts, closed, i

    # classic POLYLINE: entity header, then VERTEX...VERTEX, then SEQEND
    while i < n and pairs[i][0] != 0:
        code, val = pairs[i]
        if code == 8:
            entity["layer"] = val
        elif code == 70:
            try:
                closed = (int(float(val)) & 1) == 1
            except ValueError:
                pass
        i += 1
    while i < n and pairs[i][1] == "VERTEX":
        vx, vy = None, None
        i += 1
        while i < n and pairs[i][0] != 0:
            code, val = pairs[i]
            if code == 10:
                vx = float(val)
            elif code == 20:
                vy = float(val)
            i += 1
        if vx is not None and vy is not None:
            verts.append((vx, vy))
        if i < n and pairs[i][1] == "SEQEND":
            i += 1
            break
    return entity, verts, closed, i


def _point_in_polygon(px, py, poly):
    inside = False
    n = len(poly)
    for k in range(n):
        x1, y1 = poly[k]
        x2, y2 = poly[(k + 1) % n]
        if ((y1 > py) != (y2 > py)) and \
           (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def _attach_labels_to_rooms(plan: ParsedPlan):
    for room in plan.rooms:
        for label in plan.labels:
            if _point_in_polygon(label.x, label.y, room.points):
                room.label = label.text
                break


def convert_area(value: float, from_units: str, to_units: str = "sqft") -> float:
    """Convert an area value between common drawing units and sqft/sqm."""
    to_m2 = {"mm": 1e-6, "cm": 1e-4, "m": 1.0, "in": 0.00064516,
              "ft": 0.09290304, "unspecified": None, "unknown": None}
    factor = to_m2.get(from_units)
    if factor is None:
        # unknown units: assume already sqft (common export default)
        return value
    area_m2 = value * factor
    if to_units == "sqm":
        return area_m2
    return area_m2 / 0.09290304  # sqft
