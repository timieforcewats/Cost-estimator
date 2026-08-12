"""
estimator.py
------------
Core Bill-of-Quantities (BOQ) and cost estimation engine.

Design:
  * Geometry in -> BOQ + cost out. Geometry can come from the DXF parser
    (dxf_parser.py) or from manual room entry (no CAD file needed at all).
  * Material quantities are derived from *coefficients* (consumption per
    sqft of built-up area / wall area / floor area), not hardcoded numbers,
    so they can be recalibrated per region/construction type.
  * Rates come from a `RateProvider` (see rate_provider.py) so unit prices
    can be swapped: static JSON today, a live market-rate API tomorrow,
    without touching this file.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import math


DEFAULT_WALL_HEIGHT_FT = 10.0  # floor-to-floor height used for plaster/paint area


@dataclass
class Room:
    name: str
    floor_area_sqft: float
    perimeter_ft: float | None = None  # if None, estimated from area assuming near-square room
    wall_height_ft: float = DEFAULT_WALL_HEIGHT_FT

    def estimated_perimeter(self) -> float:
        if self.perimeter_ft:
            return self.perimeter_ft
        # crude fallback: assume a roughly square room
        side = math.sqrt(max(self.floor_area_sqft, 0.0))
        return 4 * side

    @property
    def wall_area_sqft(self) -> float:
        return self.estimated_perimeter() * self.wall_height_ft


@dataclass
class ProjectInput:
    rooms: list[Room]
    num_floors: int = 1
    location: str = ""
    project_name: str = "Untitled Project"

    @property
    def total_floor_area_sqft(self) -> float:
        return sum(r.floor_area_sqft for r in self.rooms)

    @property
    def total_wall_area_sqft(self) -> float:
        return sum(r.wall_area_sqft for r in self.rooms)

    @property
    def built_up_area_sqft(self) -> float:
        """BUA = carpet/floor area * num_floors * a wall/circulation factor.
        1.2 is a common thumb-rule factor to go from usable floor area to
        built-up area (accounts for wall thickness, corridors, stairwell)."""
        return self.total_floor_area_sqft * self.num_floors * 1.2


@dataclass
class BOQLineItem:
    category: str
    material: str
    unit: str
    quantity: float
    unit_rate: float
    coeff_basis: str

    @property
    def amount(self) -> float:
        return round(self.quantity * self.unit_rate, 2)


@dataclass
class EstimateResult:
    project: ProjectInput
    line_items: list[BOQLineItem]
    overheads: dict
    currency: str = "INR"

    @property
    def material_labour_subtotal(self) -> float:
        return round(sum(li.amount for li in self.line_items), 2)

    @property
    def contractor_margin(self) -> float:
        pct = self.overheads.get("contractor_margin_pct", 0)
        return round(self.material_labour_subtotal * pct / 100, 2)

    @property
    def contingency(self) -> float:
        pct = self.overheads.get("contingency_pct", 0)
        return round(self.material_labour_subtotal * pct / 100, 2)

    @property
    def pre_tax_total(self) -> float:
        return round(self.material_labour_subtotal + self.contractor_margin + self.contingency, 2)

    @property
    def gst(self) -> float:
        pct = self.overheads.get("gst_pct", 0)
        return round(self.pre_tax_total * pct / 100, 2)

    @property
    def grand_total(self) -> float:
        return round(self.pre_tax_total + self.gst, 2)

    @property
    def cost_per_sqft(self) -> float:
        bua = self.project.built_up_area_sqft
        return round(self.grand_total / bua, 2) if bua else 0.0

    def by_category(self) -> dict:
        out: dict[str, list[BOQLineItem]] = {}
        for li in self.line_items:
            out.setdefault(li.category, []).append(li)
        return out

    def category_subtotals(self) -> dict:
        out = {}
        for cat, items in self.by_category().items():
            out[cat] = round(sum(li.amount for li in items), 2)
        return out


def estimate(project: ProjectInput, rate_provider) -> EstimateResult:
    """
    rate_provider: object with:
        .get_category(name) -> dict of {material: {unit, consumption_coeff,
                                                     coeff_basis, unit_rate}}
        .get_overheads() -> dict
        .currency
    """
    bua = project.built_up_area_sqft
    wall_area = project.total_wall_area_sqft * project.num_floors
    floor_area = project.total_floor_area_sqft * project.num_floors

    line_items: list[BOQLineItem] = []

    def add_items(category_key, category_label, base_quantity):
        cat = rate_provider.get_category(category_key)
        for material, spec in cat.items():
            qty = base_quantity * spec["consumption_coeff"]
            line_items.append(BOQLineItem(
                category=category_label,
                material=material.replace("_", " ").title(),
                unit=spec["unit"],
                quantity=round(qty, 2),
                unit_rate=spec["unit_rate"],
                coeff_basis=spec["coeff_basis"],
            ))

    # Coefficients are per-100-sqft for doors/windows/points; per-sqft for the rest.
    add_items("structure", "Structure (RCC)", bua)
    add_items("masonry", "Masonry", bua)
    add_items("plastering", "Plastering", wall_area)
    add_items("flooring", "Flooring", floor_area)
    add_items("finishing", "Finishing (Paint/Putty)", wall_area)
    add_items("doors_windows", "Doors & Windows", bua / 100.0)
    add_items("electrical", "Electrical", bua)
    add_items("plumbing", "Plumbing", bua)

    return EstimateResult(
        project=project,
        line_items=line_items,
        overheads=rate_provider.get_overheads(),
        currency=rate_provider.currency,
    )


def rooms_from_parsed_model(parsed_model, source_units="ft") -> list[Room]:
    """Convert an obj_parser.ParsedModel's room bounding boxes into Room
    objects (in sqft/ft). OBJ has no embedded unit metadata, so the caller
    must state what unit the 3D model was exported in."""
    from obj_parser import convert_length
    rooms = []
    for i, rv in enumerate(parsed_model.rooms):
        width_ft = convert_length(rv.width, source_units, "ft")
        depth_ft = convert_length(rv.depth, source_units, "ft")
        height_ft = convert_length(rv.height, source_units, "ft") or DEFAULT_WALL_HEIGHT_FT
        area_sqft = width_ft * depth_ft
        perimeter_ft = 2 * (width_ft + depth_ft)
        name = rv.name or f"Room {i+1}"
        rooms.append(Room(name=name, floor_area_sqft=round(area_sqft, 2),
                           perimeter_ft=round(perimeter_ft, 2),
                           wall_height_ft=round(height_ft, 2) if height_ft > 0 else DEFAULT_WALL_HEIGHT_FT))
    return rooms


def rooms_from_parsed_plan(parsed_plan, floor_area_unit_hint="ft") -> list[Room]:
    """Convert a dxf_parser.ParsedPlan's room polygons into Room objects
    (in sqft), using the DXF's declared $INSUNITS when available."""
    from dxf_parser import convert_area
    rooms = []
    for i, poly in enumerate(parsed_plan.rooms):
        raw_area = poly.area
        raw_perimeter = poly.perimeter
        units = parsed_plan.units_hint if parsed_plan.units_hint != "unknown" else floor_area_unit_hint
        area_sqft = convert_area(raw_area, units, "sqft")
        # perimeter: convert length units (linear), reuse convert_area with a trick:
        # convert 1-unit "square" scaling isn't valid for length, so scale linearly.
        linear_factor = {"mm": 0.00328084, "cm": 0.0328084, "m": 3.28084,
                          "in": 0.0833333, "ft": 1.0}.get(units, 1.0)
        perimeter_ft = raw_perimeter * linear_factor
        name = poly.label or f"Room {i+1}"
        rooms.append(Room(name=name, floor_area_sqft=round(area_sqft, 2),
                           perimeter_ft=round(perimeter_ft, 2)))
    return rooms
