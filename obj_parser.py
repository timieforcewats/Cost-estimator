"""
obj_parser.py
-------------
A minimal, dependency-free Wavefront OBJ reader for extracting room
geometry from a simple 3D house model.

Why OBJ and not IFC/BIM: OBJ is a plain-text format nearly every 3D tool
(SketchUp, Blender, Fusion360, Revit-via-export, Rhino, etc.) can produce,
so it can be parsed without a third-party library - matching the
philosophy of dxf_parser.py. IFC is the *correct* long-term answer for
real BIM data (see README "Extending"), but needs `ifcopenshell`.

What this parser actually does:
  * Reads `v x y z` vertex lines.
  * Treats each `o <name>` or `g <name>` statement as the start of a new
    "room" group; every vertex line that follows belongs to that group,
    until the next `o`/`g` (or end of file).
  * For each group, takes the axis-aligned bounding box of its vertices
    and reports the box's *footprint area* (width x depth) and *height*.

Honest limitations (this is a simplification, not full mesh analysis):
  * Rooms are assumed to be roughly box-shaped. An L-shaped room's
    bounding box will overstate its real floor area - for non-rectangular
    rooms, use the DXF/manual-entry path instead, or split the room into
    multiple box sub-volumes in your 3D model before exporting.
  * Only faces/vertices matter for this parser; face winding, normals,
    materials, and textures are ignored entirely.
  * OBJ carries no unit metadata (unlike DXF's $INSUNITS) - the caller
    must specify what unit the model was exported in (ft or m); this
    parser cannot detect it automatically.
  * Assumes Z is the "up" axis by default (common for CAD/architecture
    exports); pass `up_axis="y"` for tools that export Y-up (common in
    game-engine-oriented tools like Blender's default, some glTF/OBJ
    pipelines).
  * A model with ungrouped geometry (no `o`/`g` statements) produces zero
    rooms - group your geometry per room before exporting, or fall back
    to manual entry.
"""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class RoomVolume:
    name: str
    min_x: float
    max_x: float
    min_y: float
    max_y: float
    min_z: float
    max_z: float

    @property
    def width(self) -> float:
        return abs(self.max_x - self.min_x)

    @property
    def depth(self) -> float:
        return abs(self.max_y - self.min_y)

    @property
    def height(self) -> float:
        return abs(self.max_z - self.min_z)

    @property
    def footprint_area(self) -> float:
        return self.width * self.depth

    @property
    def perimeter(self) -> float:
        return 2 * (self.width + self.depth)


@dataclass
class ParsedModel:
    rooms: list = field(default_factory=list)  # list[RoomVolume]
    ungrouped_vertex_count: int = 0


def parse_obj_text(lines, up_axis: str = "z") -> ParsedModel:
    model = ParsedModel()
    current_name = None
    current_bbox = None  # [minx,maxx,miny,maxy,minz,maxz]

    def flush():
        if current_name is not None and current_bbox is not None:
            minx, maxx, miny, maxy, minz, maxz = current_bbox
            model.rooms.append(RoomVolume(current_name, minx, maxx, miny, maxy, minz, maxz))

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        tag = parts[0]

        if tag in ("o", "g"):
            flush()
            current_name = " ".join(parts[1:]).strip() or None
            current_bbox = None
            continue

        if tag == "v" and len(parts) >= 4:
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError:
                continue
            if up_axis == "y":
                # convert Y-up (x, y=up, z=depth) -> our Z-up convention (x, y=depth, z=up)
                x, y, z = x, z, y

            if current_name is None:
                model.ungrouped_vertex_count += 1
                continue

            if current_bbox is None:
                current_bbox = [x, x, y, y, z, z]
            else:
                current_bbox[0] = min(current_bbox[0], x)
                current_bbox[1] = max(current_bbox[1], x)
                current_bbox[2] = min(current_bbox[2], y)
                current_bbox[3] = max(current_bbox[3], y)
                current_bbox[4] = min(current_bbox[4], z)
                current_bbox[5] = max(current_bbox[5], z)
            continue

        # f (faces), vt, vn, mtllib, usemtl, s, etc. are all ignored -
        # only vertex positions and grouping matter for a bounding-box takeoff.

    flush()
    return model


def parse_obj_file(path: str, up_axis: str = "z") -> ParsedModel:
    with open(path, "r", errors="replace") as f:
        lines = f.readlines()
    return parse_obj_text(lines, up_axis=up_axis)


def convert_length(value: float, from_units: str, to_units: str = "ft") -> float:
    to_m = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "ft": 0.3048}
    factor = to_m.get(from_units)
    if factor is None:
        return value
    meters = value * factor
    if to_units == "m":
        return meters
    return meters / 0.3048  # ft
