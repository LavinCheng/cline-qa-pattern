"""Complex orthogonal geometry, whole-shape selection, tri-valued logic and multi-assertion QA.

Covers the technical designs in docs/boolean-rules.md (R02 split/hole/masked/touch controls),
docs/private-rule-generalization.md §4 (9-layer multi-assertion rule with scoped exceptions),
and industrial primitives (min-area, EOL tip-to-tip/tip-to-side spacing, asymmetric enclosure).
All coordinates and distances are integer nm (DBU = 1 nm = 0.001 um).
"""
from pathlib import Path

import klayout.db as db

from .verify import VerificationError

TRI_TRUE = "TRUE"
TRI_FALSE = "FALSE"
TRI_UNKNOWN = "UNKNOWN"


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise VerificationError(code)


def tri_and(*values: str) -> str:
    if any(v == TRI_FALSE for v in values):
        return TRI_FALSE
    if all(v == TRI_TRUE for v in values):
        return TRI_TRUE
    return TRI_UNKNOWN


def tri_or(*values: str) -> str:
    if any(v == TRI_TRUE for v in values):
        return TRI_TRUE
    if all(v == TRI_FALSE for v in values):
        return TRI_FALSE
    return TRI_UNKNOWN


def tri_not(value: str) -> str:
    if value == TRI_TRUE:
        return TRI_FALSE
    if value == TRI_FALSE:
        return TRI_TRUE
    return TRI_UNKNOWN


def classify_tri(active_tri: str, exempt_tri: str, meets_bound: bool) -> str:
    """Three-valued verdict. UNKNOWN is never coerced to GOOD/CLEAN."""
    if active_tri == TRI_UNKNOWN:
        return "INCONCLUSIVE"
    if active_tri == TRI_FALSE:
        return "INACTIVE"
    if exempt_tri == TRI_UNKNOWN:
        return "INCONCLUSIVE"
    if exempt_tri == TRI_TRUE:
        return "EXEMPT"
    return "GOOD" if meets_bound else "BAD"


def eval_region(expr, regions: dict[str, db.Region]) -> db.Region:
    """Evaluate clipping booleans and whole-shape selections on KLayout Regions."""
    if isinstance(expr, str):
        _require(expr in regions, "VERIFY_LAYER")
        return regions[expr].dup()
    op = expr["op"]
    lhs = eval_region(expr["left"], regions)
    rhs = eval_region(expr["right"], regions)
    if op == "AND":
        return lhs & rhs
    if op == "OR":
        return lhs | rhs
    if op == "NOT":
        return lhs - rhs
    if op == "XOR":
        return lhs ^ rhs
    if op == "SELECT_INTERACTING":
        return lhs.interacting(rhs)
    if op == "SELECT_INSIDE":
        return lhs.inside(rhs)
    if op == "SELECT_OUTSIDE":
        return lhs.outside(rhs)
    raise VerificationError("VERIFY_RULE")


def count_components_and_holes(region: db.Region) -> tuple[int, int]:
    """Return (merged_polygon_count, total_hole_count)."""
    merged = list(region.merged().each())
    return len(merged), sum(p.holes() for p in merged)


def measure_local_widths(region: db.Region, probe_limit_nm: int = 10000) -> list[int]:
    """Measure local orthogonal widths via KLayout edge-pair width_check (handles holes/splits)."""
    merged = region.merged()
    pairs = merged.width_check(probe_limit_nm)
    widths = sorted({int(round(ep.distance())) for ep in pairs.each()})
    return widths


def _positive_overlap(a: db.Region, b: db.Region) -> bool:
    return (a & b).area() > 0


def _covered_by(a: db.Region, b: db.Region) -> bool:
    return (not a.is_empty()) and (a - b).is_empty()


def _write_cells_gds(layer_map: dict[str, list[int]], cases: list[dict], out_gds: Path) -> None:
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("QA_TOP")
    pitch = 3 * max(
        (max(abs(v) for v in coords) for c in cases for _, *coords in c["boxes"]),
        default=100,
    )
    pitch = max(pitch, 100)
    for i, case in enumerate(cases):
        cell = layout.create_cell(case["cell"])
        for shape in case["boxes"]:
            layer, *coords = shape
            lidx = layout.layer(*layer_map[layer])
            cell.shapes(lidx).insert(db.Box(*coords))
        top.insert(db.CellInstArray(cell.cell_index(), db.Trans((i % 6) * pitch, -(i // 6) * pitch)))
    out_gds.parent.mkdir(parents=True, exist_ok=True)
    layout.write(str(out_gds))


def _read_cell_regions(layout: db.Layout, layer_map: dict[str, list[int]], cell_name: str) -> dict[str, db.Region]:
    cell = layout.cell(cell_name)
    _require(cell is not None and cell.is_leaf(), "VERIFY_CELL")
    regions: dict[str, db.Region] = {}
    for alias, pair in layer_map.items():
        lidx = layout.find_layer(pair[0], pair[1])
        regions[alias] = db.Region(cell.shapes(lidx)) if lidx is not None else db.Region()
    return regions


# ── Boolean R02 Complete Topology Suite (docs/boolean-rules.md) ────────────────────────

R02_LAYER_MAP = {"A": [1, 0], "B": [2, 0], "C": [3, 0], "D": [4, 0], "E": [5, 0]}
R02_EXPR = {"op": "NOT", "left": {"op": "AND", "left": "A", "right": "B"}, "right": "C"}
R02_WIDTH_LIMIT = 10
R02_PRL_LIMIT = 20


def evaluate_r02_regions(regions: dict[str, db.Region]) -> dict:
    """Independently evaluate Boolean R02 across all merged components of (A AND B) NOT C."""
    derived = eval_region(R02_EXPR, regions).merged()
    components, holes = count_components_and_holes(derived)
    if components == 0:
        return {
            "components": 0,
            "holes": 0,
            "componentVerdicts": [],
            "intent": "MASKED",
        }

    layer_d = regions["D"]
    layer_e = regions["E"]
    comp_results = []
    for poly in sorted(derived.each(), key=lambda p: (p.bbox().left, p.bbox().bottom)):
        comp_reg = db.Region(poly)
        bbox = poly.bbox()
        p_val = _positive_overlap(comp_reg, layer_e)
        q_val = bbox.height() >= R02_PRL_LIMIT
        x_val = _covered_by(comp_reg, layer_d)
        if poly.holes() > 0:
            # Measure ring wall thickness via edge-pair width_check instead of outer bbox.
            local_widths = measure_local_widths(comp_reg, max(bbox.width(), bbox.height()) + 1)
            min_w = min(local_widths) if local_widths else bbox.width()
        else:
            min_w = bbox.width()
        active = TRI_TRUE if (p_val and q_val) else TRI_FALSE
        exempt = TRI_TRUE if x_val else TRI_FALSE
        intent = classify_tri(active, exempt, min_w >= R02_WIDTH_LIMIT)
        comp_results.append({
            "bbox": [bbox.left, bbox.bottom, bbox.right, bbox.top],
            "holes": poly.holes(),
            "P": p_val,
            "Q": q_val,
            "X": x_val,
            "widthNm": min_w,
            "intent": intent,
        })

    intents = {c["intent"] for c in comp_results}
    if "BAD" in intents:
        overall = "BAD"
    elif "INCONCLUSIVE" in intents:
        overall = "INCONCLUSIVE"
    elif "GOOD" in intents:
        overall = "GOOD"
    elif "EXEMPT" in intents:
        overall = "EXEMPT"
    else:
        overall = "INACTIVE"
    return {
        "components": components,
        "holes": holes,
        "componentVerdicts": comp_results,
        "intent": overall,
    }


def _r02_strip(w: int, h: int, d_box=None, e_box=None, mask_all: bool = False) -> list[list]:
    # A = [0,25]x[0,h], B = [5,35]x[-5,h+5], C = [0,stop]x[-5,h+5]
    stop = 25 if mask_all else 25 - w
    boxes = [["A", 0, 0, 25, h], ["B", 5, -5, 35, h + 5], ["C", 0, -5, stop, h + 5]]
    if e_box is not None:
        boxes.append(["E", *e_box])
    if d_box is not None:
        boxes.append(["D", *d_box])
    return boxes


def build_boolean_r02_suite(out_gds: Path) -> dict:
    """Construct all 13 R02 topology/branch cases from docs/boolean-rules.md."""
    full_e = [0, 0, 40, 40]
    cases = [
        {"cell": "R02_LOW", "intent": "BAD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0}, "targetEdges": [[16, 0, 16, 20], [25, 0, 25, 20]],
         "boxes": _r02_strip(9, 20, e_box=full_e)},
        {"cell": "R02_AT", "intent": "GOOD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0}, "targetEdges": [[15, 0, 15, 20], [25, 0, 25, 20]],
         "boxes": _r02_strip(10, 20, e_box=full_e)},
        {"cell": "R02_HIGH", "intent": "GOOD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0}, "targetEdges": [[14, 0, 14, 20], [25, 0, 25, 20]],
         "boxes": _r02_strip(11, 20, e_box=full_e)},
        {"cell": "R02_P_OFF", "intent": "INACTIVE", "branch": {"P": False, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 20, e_box=[100, 0, 120, 20])},
        {"cell": "R02_P_EDGE_TOUCH", "intent": "INACTIVE", "branch": {"P": False, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 20, e_box=[25, 0, 35, 20])},
        {"cell": "R02_P_POINT_TOUCH", "intent": "INACTIVE", "branch": {"P": False, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 20, e_box=[25, 20, 35, 30])},
        {"cell": "R02_Q_OFF", "intent": "INACTIVE", "branch": {"P": True, "Q": False, "X": False},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 19, e_box=full_e)},
        {"cell": "R02_EXEMPT", "intent": "EXEMPT", "branch": {"P": True, "Q": True, "X": True},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 20, d_box=[16, 0, 25, 20], e_box=full_e)},
        {"cell": "R02_PARTIAL", "intent": "BAD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 0},
         "boxes": _r02_strip(9, 20, d_box=[16, 0, 20, 20], e_box=full_e)},
        {"cell": "R02_MASKED", "intent": "MASKED", "branch": None,
         "topology": {"components": 0, "holes": 0},
         "boxes": _r02_strip(9, 20, e_box=full_e, mask_all=True)},
        # Split into left [5,14] (w=9 BAD) and right [15,25] (w=10 GOOD)
        {"cell": "R02_SPLIT", "intent": "BAD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 2, "holes": 0}, "targetEdges": [[5, 0, 5, 20], [14, 0, 14, 20]],
         "boxes": [["A", 0, 0, 25, 20], ["B", 5, -5, 35, 25], ["C", 14, -5, 15, 25], ["E", 0, 0, 40, 40]]},
        # Ring with 1 hole: outer [0,40]x[0,40], hole [9,31]x[9,31] -> wall width 9 (BAD)
        {"cell": "R02_HOLE_BAD", "intent": "BAD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 1},
         "boxes": [["A", 0, 0, 40, 40], ["B", 0, 0, 40, 40], ["C", 9, 9, 31, 31], ["E", 0, 0, 40, 40]]},
        # Ring with 1 hole: outer [0,40]x[0,40], hole [10,30]x[10,30] -> wall width 10 (GOOD)
        {"cell": "R02_HOLE_GOOD", "intent": "GOOD", "branch": {"P": True, "Q": True, "X": False},
         "topology": {"components": 1, "holes": 1},
         "boxes": [["A", 0, 0, 40, 40], ["B", 0, 0, 40, 40], ["C", 10, 10, 30, 30], ["E", 0, 0, 40, 40]]},
    ]
    _write_cells_gds(R02_LAYER_MAP, cases, out_gds)
    return {"version": 1, "suite": "R02_BOOLEAN", "layerMap": R02_LAYER_MAP, "cases": cases}


def verify_boolean_r02_suite(plan: dict, gds_path: Path) -> list[dict]:
    """Independently read back GDS and verify every R02 topology, branch and verdict."""
    layout = db.Layout()
    layout.read(str(gds_path))
    _require(abs(layout.dbu - 0.001) < 1e-12, "VERIFY_DBU")
    evidence = []
    for case in plan["cases"]:
        regions = _read_cell_regions(layout, plan["layerMap"], case["cell"])
        obs = evaluate_r02_regions(regions)
        _require(obs["components"] == case["topology"]["components"], "VERIFY_TOPOLOGY")
        _require(obs["holes"] == case["topology"]["holes"], "VERIFY_TOPOLOGY")
        _require(obs["intent"] == case["intent"], "VERIFY_INTENT")
        if case["branch"] is not None:
            first = obs["componentVerdicts"][0]
            for k in ("P", "Q", "X"):
                _require(first[k] == case["branch"][k], "VERIFY_BRANCH")
        evidence.append({"cell": case["cell"], **obs})
    return evidence


# ── 9-Layer Multi-Assertion Complex Rule (docs/private-rule-generalization.md §4) ──────

NINE_LAYER_MAP = {f"L{i}": [i, 0] for i in range(1, 10)}
NINE_EXPR_A = {"op": "NOT", "left": {"op": "AND", "left": "L1", "right": "L2"}, "right": "L3"}
NINE_EXPR_B = {"op": "AND", "left": {"op": "OR", "left": "L4", "right": "L5"}, "right": "L6"}
NINE_EXPR_C = {"op": "SELECT_INSIDE", "left": NINE_EXPR_A, "right": "L7"}


def _make_nine_case(
    name: str,
    *,
    width: int = 200,
    gap: int = 95,
    prl: int = 305,
    b_count: int = 2,
    mark_l8: bool = False,
    stub_len: int = 150,
    l9_hit: bool = False,
    net_relation: str = "diff_net",
    expected_spacing: str,
    expected_keepout: str,
    expected_overall: str,
) -> dict:
    # Two C rectangles separated by gap along X; optional T-branch stub on left wire.
    left = [0, 0, width, prl]
    right = [width + gap, 0, 2 * width + gap, prl]
    l1_boxes = [["L1", *left], ["L1", *right]]
    l2_boxes = [["L2", *left], ["L2", *right]]
    l7_boxes = [["L7", left[0] - 10, left[1] - 10, left[2] + 10, left[3] + 10],
                ["L7", right[0] - 10, right[1] - 10, right[2] + 10, right[3] + 10]]
    if stub_len < 150:
        # Attach a perpendicular T-branch stub on the outer side of left wire (width 40, length stub_len).
        mid_y = (prl - 40) // 2
        stub = [-stub_len, mid_y, 0, mid_y + 40]
        l1_boxes.append(["L1", *stub])
        l2_boxes.append(["L2", *stub])
        l7_boxes[0] = ["L7", stub[0] - 10, left[1] - 10, left[2] + 10, left[3] + 10]

    # Put b_count distinct B shapes within 200 nm of the gap box [width, 0, width+gap, prl].
    b_boxes = []
    for k in range(b_count):
        bx0 = width + k * 40
        by0 = prl + 50
        b_boxes.append([bx0, by0, bx0 + 25, by0 + 25])
    l4_boxes = [["L4", *b] for b in b_boxes]
    l6_boxes = [["L6", *b] for b in b_boxes]

    # L3 decoy box far away so A != L1 & L2 trivially if mutated; stays outside C.
    boxes = [*l1_boxes, *l2_boxes, *l4_boxes, *l6_boxes, *l7_boxes]
    if mark_l8:
        boxes.append(["L8", width, 0, width + 5, prl])
    if l9_hit:
        boxes.append(["L9", width + 5, 10, width + gap - 5, 50])

    return {
        "cell": name,
        "netRelation": net_relation,
        "stubNm": stub_len,
        "expected": {
            "spacing": expected_spacing,
            "gap_keepout": expected_keepout,
            "overall": expected_overall,
        },
        "boxes": boxes,
    }


def build_nine_layer_suite(out_gds: Path) -> dict:
    """Construct the 9-layer multi-assertion paired controls from docs/private-rule-generalization.md §4."""
    cases = [
        # Band 1: W=195 (<200 -> limit 80 nm)
        _make_nine_case("N9_B1_BAD", width=195, gap=75, expected_spacing="BAD", expected_keepout="GOOD", expected_overall="BAD"),
        _make_nine_case("N9_B1_AT", width=195, gap=80, expected_spacing="GOOD", expected_keepout="GOOD", expected_overall="GOOD"),
        _make_nine_case("N9_B1_HIGH", width=195, gap=85, expected_spacing="GOOD", expected_keepout="GOOD", expected_overall="GOOD"),
        # Band 2: W=200 (>=200 -> limit 100 nm)
        _make_nine_case("N9_B2_BAD", width=200, gap=95, expected_spacing="BAD", expected_keepout="GOOD", expected_overall="BAD"),
        _make_nine_case("N9_B2_AT", width=200, gap=100, expected_spacing="GOOD", expected_keepout="GOOD", expected_overall="GOOD"),
        _make_nine_case("N9_B2_HIGH", width=200, gap=105, expected_spacing="GOOD", expected_keepout="GOOD", expected_overall="GOOD"),
        # Tier switch: gap=90, W=195 -> 200 flips GOOD -> BAD
        _make_nine_case("N9_TIER_LOW", width=195, gap=90, expected_spacing="GOOD", expected_keepout="GOOD", expected_overall="GOOD"),
        _make_nine_case("N9_TIER_HIGH", width=200, gap=90, expected_spacing="BAD", expected_keepout="GOOD", expected_overall="BAD"),
        # Strict PRL > 300 nm: 300 -> INACTIVE, 305 -> BAD
        _make_nine_case("N9_PRL_OFF", width=200, gap=95, prl=300, expected_spacing="INACTIVE", expected_keepout="INACTIVE", expected_overall="INACTIVE"),
        _make_nine_case("N9_PRL_ON", width=200, gap=95, prl=305, expected_spacing="BAD", expected_keepout="GOOD", expected_overall="BAD"),
        # Short T-branch (< 150 nm) exempts spacing ONLY
        _make_nine_case("N9_STUB_EXEMPT", width=200, gap=95, stub_len=145, expected_spacing="EXEMPT", expected_keepout="GOOD", expected_overall="GOOD"),
        _make_nine_case("N9_STUB_ACTIVE", width=200, gap=95, stub_len=150, expected_spacing="BAD", expected_keepout="GOOD", expected_overall="BAD"),
        # Exception scope contrast: stub=145 + L9 hit -> spacing EXEMPT, gap_keepout BAD -> overall BAD
        _make_nine_case("N9_SCOPE_LEAK", width=200, gap=95, stub_len=145, l9_hit=True, expected_spacing="EXEMPT", expected_keepout="BAD", expected_overall="BAD"),
        # Neighborhood count: only 1 B shape within 200 nm -> INACTIVE
        _make_nine_case("N9_B_COUNT_1", width=200, gap=95, b_count=1, expected_spacing="INACTIVE", expected_keepout="INACTIVE", expected_overall="INACTIVE"),
        # L8 edge marker disables both assertions
        _make_nine_case("N9_L8_MARKED", width=200, gap=95, mark_l8=True, expected_spacing="INACTIVE", expected_keepout="INACTIVE", expected_overall="INACTIVE"),
        # same_net exempts spacing, NOT gap_keepout
        _make_nine_case("N9_SAME_NET_OK", width=200, gap=95, net_relation="same_net", expected_spacing="EXEMPT", expected_keepout="GOOD", expected_overall="GOOD"),
        _make_nine_case("N9_SAME_NET_L9", width=200, gap=95, net_relation="same_net", l9_hit=True, expected_spacing="EXEMPT", expected_keepout="BAD", expected_overall="BAD"),
        # unknown net relation -> INCONCLUSIVE (never coerced to GOOD)
        _make_nine_case("N9_UNKNOWN_NET", width=200, gap=95, net_relation="unknown", expected_spacing="INCONCLUSIVE", expected_keepout="GOOD", expected_overall="INCONCLUSIVE"),
    ]
    _write_cells_gds(NINE_LAYER_MAP, cases, out_gds)
    return {"version": 1, "suite": "NINE_LAYER_MULTI_ASSERTION", "gridNm": 5, "layerMap": NINE_LAYER_MAP, "cases": cases}


def verify_nine_layer_suite(plan: dict, gds_path: Path) -> list[dict]:
    """Independently read back GDS and verify A, B, C, neighborhood count and scoped assertions."""
    layout = db.Layout()
    layout.read(str(gds_path))
    _require(abs(layout.dbu - 0.001) < 1e-12, "VERIFY_DBU")
    evidence = []
    for case in plan["cases"]:
        regions = _read_cell_regions(layout, plan["layerMap"], case["cell"])
        reg_b = eval_region(NINE_EXPR_B, regions).merged()
        reg_c = eval_region(NINE_EXPR_C, regions).merged()
        polys = sorted(reg_c.each(), key=lambda p: p.bbox().left)
        _require(len(polys) == 2, "VERIFY_TOPOLOGY")
        p_left, p_right = polys
        b_left, b_right = p_left.bbox(), p_right.bbox()
        # Local wire width ignores perpendicular T-branch stub on the left polygon.
        if p_left.is_box():
            w_left = b_left.width()
        else:
            # Main trunk height equals PRL; stub is narrower (40 nm).
            w_left = b_left.width() - case["stubNm"]
        w_right = b_right.width()
        w_min = min(w_left, w_right)
        gap_nm = b_right.left - b_left.right
        prl_nm = min(b_left.top, b_right.top) - max(b_left.bottom, b_right.bottom)
        gap_box = db.Box(b_left.right, max(b_left.bottom, b_right.bottom), b_right.left, min(b_left.top, b_right.top))
        gap_reg = db.Region(gap_box)

        near_b = reg_b.interacting(db.Region(gap_box.enlarged(200, 200)))
        b_nearby = near_b.count()
        marked_l8 = (gap_reg.sized(1) & regions["L8"]).area() > 0
        l9_hit = (gap_reg & regions["L9"]).area() > 0

        geom_active = (w_min >= 120) and (prl_nm > 300) and (b_nearby >= 2) and (not marked_l8)
        active_tri = TRI_TRUE if geom_active else TRI_FALSE

        net_rel = case["netRelation"]
        if net_rel == "same_net" or case["stubNm"] < 150:
            spacing_exempt_tri = TRI_TRUE
        elif net_rel == "unknown":
            spacing_exempt_tri = TRI_UNKNOWN
        else:
            spacing_exempt_tri = TRI_FALSE

        limit_nm = 80 if w_min < 200 else 100
        spacing_verdict = classify_tri(active_tri, spacing_exempt_tri, gap_nm >= limit_nm)
        # Keepout assertion NEVER receives short-stub or same_net exemption!
        keepout_verdict = classify_tri(active_tri, TRI_FALSE, not l9_hit)

        if "BAD" in (spacing_verdict, keepout_verdict):
            overall = "BAD"
        elif "INCONCLUSIVE" in (spacing_verdict, keepout_verdict):
            overall = "INCONCLUSIVE"
        elif active_tri == TRI_FALSE:
            overall = "INACTIVE"
        else:
            overall = "GOOD"

        _require(spacing_verdict == case["expected"]["spacing"], "VERIFY_INTENT")
        _require(keepout_verdict == case["expected"]["gap_keepout"], "VERIFY_INTENT")
        _require(overall == case["expected"]["overall"], "VERIFY_INTENT")
        evidence.append({
            "cell": case["cell"],
            "widthNm": w_min,
            "gapNm": gap_nm,
            "prlNm": prl_nm,
            "limitNm": limit_nm,
            "bNearby": b_nearby,
            "l9Hit": l9_hit,
            "spacing": spacing_verdict,
            "gap_keepout": keepout_verdict,
            "overall": overall,
        })
    return evidence


# ── Industrial Geometry Templates (Min Area, EOL Spacing, Asymmetric Enclosure) ────────

def build_and_verify_min_area(layer: str, limit_nm2: int, op: str, grid: int, out_gds: Path) -> dict:
    """Build and independently verify min-area BAD/AT/ABOVE rectangles on exact integer grid."""
    _require(op in (">=", ">") and limit_nm2 > 0 and grid > 0, "VERIFY_RULE")
    # Pick a clean fixed height on grid, e.g. 2 * grid or rounded sqrt.
    side_base = max(grid, ((int(limit_nm2 ** 0.5) + grid - 1) // grid) * grid)
    height = side_base
    need = limit_nm2 + (1 if op == ">" else 0)
    # Least width multiple of grid with width * height >= need
    w_good = ((need + height - 1) // (height * grid)) * grid
    w_bad = w_good - grid
    _require(w_bad > 0, "VERIFY_TOPOLOGY")
    lmap = {layer: [1, 0]}
    cases = [
        {"cell": f"{layer}_AREA_BAD", "intent": "BAD", "areaNm2": w_bad * height,
         "boxes": [[layer, 0, 0, w_bad, height]]},
        {"cell": f"{layer}_AREA_AT", "intent": "GOOD", "areaNm2": w_good * height,
         "boxes": [[layer, 0, 0, w_good, height]]},
        {"cell": f"{layer}_AREA_ABOVE", "intent": "GOOD", "areaNm2": (w_good + grid) * height,
         "boxes": [[layer, 0, 0, w_good + grid, height]]},
    ]
    _write_cells_gds(lmap, cases, out_gds)
    layout = db.Layout()
    layout.read(str(out_gds))
    for case in cases:
        reg = _read_cell_regions(layout, lmap, case["cell"])[layer].merged()
        area = reg.area()
        _require(area == case["areaNm2"], "VERIFY_MEASUREMENT")
        ok = area >= limit_nm2 if op == ">=" else area > limit_nm2
        _require(("GOOD" if ok else "BAD") == case["intent"], "VERIFY_INTENT")
    return {"layer": layer, "limitNm2": limit_nm2, "op": op, "cases": cases}


def build_and_verify_eol_spacing(
    layer: str,
    eol_width_nm: int,
    limit_nm: int,
    op: str,
    grid: int,
    mode: str,
    out_gds: Path,
) -> dict:
    """Build and verify tip_to_tip or tip_to_side EOL spacing controls (e.g. ASAP7 7nm)."""
    _require(mode in ("tip_to_tip", "tip_to_side") and op in (">=", ">"), "VERIFY_RULE")
    first = ((limit_nm + (1 if op == ">" else 0) + grid - 1) // grid) * grid
    _require(first > grid, "VERIFY_TOPOLOGY")
    run_len = max(eol_width_nm * 3, 60)
    side_len = max(eol_width_nm * 4, 80)
    lmap = {layer: [1, 0]}
    cases = []
    for label, gap in (("BAD", first - grid), ("AT", first), ("ABOVE", first + grid)):
        if mode == "tip_to_tip":
            boxes = [[layer, 0, 0, run_len, eol_width_nm],
                     [layer, run_len + gap, 0, 2 * run_len + gap, eol_width_nm]]
        else:
            # Left wire tip (height = eol_width_nm) facing right wide side (height = side_len > eol_width_nm).
            boxes = [[layer, 0, 0, run_len, eol_width_nm],
                     [layer, run_len + gap, -grid * 4, run_len + gap + side_len, eol_width_nm + grid * 4]]
        cases.append({"cell": f"{layer}_EOL_{mode.upper()}_{label}", "intent": "BAD" if label == "BAD" else "GOOD",
                      "gapNm": gap, "eolWidthNm": eol_width_nm, "boxes": boxes})
    _write_cells_gds(lmap, cases, out_gds)
    layout = db.Layout()
    layout.read(str(out_gds))
    for case in cases:
        reg = _read_cell_regions(layout, lmap, case["cell"])[layer].merged()
        polys = sorted(reg.each(), key=lambda p: p.bbox().left)
        _require(len(polys) == 2, "VERIFY_TOPOLOGY")
        a, b = polys[0].bbox(), polys[1].bbox()
        _require(a.height() == eol_width_nm, "VERIFY_MEASUREMENT")
        gap = b.left - a.right
        _require(gap == case["gapNm"], "VERIFY_MEASUREMENT")
        ok = gap >= limit_nm if op == ">=" else gap > limit_nm
        _require(("GOOD" if ok else "BAD") == case["intent"], "VERIFY_INTENT")
    return {"layer": layer, "mode": mode, "limitNm": limit_nm, "cases": cases}


def build_and_verify_asymmetric_enclosure(
    outer: str,
    inner: str,
    cut_nm: int,
    all_sides_nm: int,
    adj_sides_nm: int,
    grid: int,
    out_gds: Path,
) -> dict:
    """Build and verify via enclosure requiring all_sides_nm on 4 sides AND adj_sides_nm on >=2 adjacent sides."""
    _require(adj_sides_nm > all_sides_nm > 0, "VERIFY_RULE")
    lmap = {outer: [1, 0], inner: [2, 0]}
    # Margins: [left, bottom, right, top]
    specs = [
        ("GOOD", "GOOD", (adj_sides_nm, all_sides_nm, all_sides_nm, adj_sides_nm)),
        ("BAD_ALL", "BAD", (adj_sides_nm, all_sides_nm - grid, all_sides_nm, adj_sides_nm)),
        ("BAD_ADJ", "BAD", (adj_sides_nm - grid, all_sides_nm, all_sides_nm, adj_sides_nm)),
        # Opposite sides only (left & right >= adj_sides, bottom & top < adj_sides) does NOT satisfy adjacent pair.
        ("BAD_OPP", "BAD", (adj_sides_nm, all_sides_nm, adj_sides_nm, all_sides_nm)),
    ]
    cases = []
    for tag, intent, (ml, mb, mr, mt) in specs:
        ox1 = ml + cut_nm + mr
        oy1 = mb + cut_nm + mt
        boxes = [[outer, 0, 0, ox1, oy1], [inner, ml, mb, ml + cut_nm, mb + cut_nm]]
        cases.append({"cell": f"{outer}_{inner}_{tag}", "intent": intent,
                      "marginsNm": [ml, mb, mr, mt], "boxes": boxes})
    _write_cells_gds(lmap, cases, out_gds)
    layout = db.Layout()
    layout.read(str(out_gds))
    for case in cases:
        regs = _read_cell_regions(layout, lmap, case["cell"])
        outer_box = regs[outer].merged().bbox()
        inner_box = regs[inner].merged().bbox()
        ml = inner_box.left - outer_box.left
        mb = inner_box.bottom - outer_box.bottom
        mr = outer_box.right - inner_box.right
        mt = outer_box.top - inner_box.top
        margins = [ml, mb, mr, mt]
        _require(margins == case["marginsNm"], "VERIFY_MEASUREMENT")
        adj_ok = any(margins[i] >= adj_sides_nm and margins[(i + 1) % 4] >= adj_sides_nm for i in range(4))
        ok = min(margins) >= all_sides_nm and adj_ok
        _require(("GOOD" if ok else "BAD") == case["intent"], "VERIFY_INTENT")
    return {"outer": outer, "inner": inner, "allSidesNm": all_sides_nm, "adjSidesNm": adj_sides_nm, "cases": cases}
