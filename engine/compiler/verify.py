"""Read back one rule's GDS and independently evaluate its rectangular witnesses.

The caller supplies the frozen rule and case targets. No generator, solver or
DRC deck participates in classification. Coordinates and dimensions are in nm.
"""
from collections import Counter
from pathlib import Path

import klayout.db as db


class VerificationError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _require(condition, code):
    if not condition:
        raise VerificationError(code)


def _read_layout(pattern, path):
    layout = db.Layout()
    try:
        layout.read(str(path))
    except (RuntimeError, OSError):
        raise VerificationError("VERIFY_FILE") from None

    cases = pattern["cases"]
    grid = pattern["gridNm"]
    _require(pattern["dbuNm"] == 1 and abs(layout.dbu - 0.001) < 1e-12, "VERIFY_DBU")
    _require(type(grid) is int and grid > 0, "VERIFY_GRID")
    _require(cases and all(c["boxes"] for c in cases), "VERIFY_EMPTY")

    # Empty layers do not survive serialization. Preserve their aliases so
    # that e.g. an uninstantiated subtraction layer denotes the empty set.
    aliases = {tuple(pair): name for name, pair in pattern["layerMap"].items()}
    _require(len(aliases) == len(pattern["layerMap"]), "VERIFY_LAYER")
    indices = {}
    for idx in layout.layer_indices():
        info = layout.get_info(idx)
        alias = aliases.get((info.layer, info.datatype))
        _require(alias is not None, "VERIFY_LAYER")
        indices[idx] = alias

    tops = layout.top_cells()
    _require(len(tops) == 1 and tops[0].name == "QA_TOP", "VERIFY_TOP")
    top = tops[0]
    _require(all(top.shapes(idx).is_empty() for idx in indices), "VERIFY_TOP")
    _require(layout.cells() == len(cases) + 1, "VERIFY_CELL")

    # Cross-check the placement contract of patterns.write_gds, including
    # rotated, duplicated, displaced, arrayed or omitted references.
    pitch = 3 * max(abs(v) for c in cases for _, *coords in c["boxes"] for v in coords)
    expected = {
        c["cell"]: db.Trans((i % 6) * pitch, -(i // 6) * pitch)
        for i, c in enumerate(cases)
    }
    _require(len(expected) == len(cases), "VERIFY_CELL")
    for inst in top.each_inst():
        _require(not inst.is_complex() and not inst.is_regular_array(), "VERIFY_INSTANCE")
        name = inst.cell.name
        _require(name in expected and expected.pop(name) == inst.trans, "VERIFY_INSTANCE")
    _require(not expected, "VERIFY_INSTANCE")
    return layout, indices


def _read_regions(layout, indices, pattern, case):
    cell = layout.cell(case["cell"])
    _require(cell is not None and cell.is_leaf(), "VERIFY_CELL")
    _require(case["axis"] in ("X", "Y"), "VERIFY_AXIS")
    regions = {name: db.Region() for name in pattern["layerMap"]}
    expected = Counter(tuple(box) for box in case["boxes"])
    for idx, alias in indices.items():
        for shape in cell.each_shape(idx):
            _require(shape.is_box(), "VERIFY_BOX")
            box = shape.box
            coords = (box.left, box.bottom, box.right, box.top)
            _require(box.width() > 0 and box.height() > 0, "VERIFY_BOX")
            _require(all(v % pattern["gridNm"] == 0 for v in coords), "VERIFY_GRID")
            expected[(alias, *coords)] -= 1
            if case["axis"] == "Y":
                box = db.Box(box.bottom, box.left, box.top, box.right)
            regions[alias].insert(box)
    _require(not any(expected.values()), "VERIFY_BOX")
    return regions


def _evaluate(expr, regions):
    if isinstance(expr, str):
        _require(expr in regions, "VERIFY_LAYER")
        return regions[expr]
    lhs = _evaluate(expr["left"], regions)
    rhs = _evaluate(expr["right"], regions)
    match expr["op"]:
        case "AND":
            return lhs & rhs
        case "OR":
            return lhs | rhs
        case "NOT":
            return lhs - rhs
        case "XOR":
            return lhs ^ rhs
        case _:
            raise VerificationError("VERIFY_RULE")


def _rectangles(region, count):
    polygons = list(region.each_merged())
    _require(len(polygons) == count and all(p.is_box() for p in polygons), "VERIFY_TOPOLOGY")
    return sorted((p.bbox() for p in polygons), key=lambda b: b.left)


def _matches(value, op, threshold):
    _require(op in (">=", ">"), "VERIFY_RULE")
    return value >= threshold if op == ">=" else value > threshold


def _marker(rule, regions, wires):
    if rule["exceptInside"] is None:
        return "none"
    region = regions[rule["exceptInside"]]
    mask = 0
    for index, box in enumerate(wires):
        wire = db.Region(box)
        if (wire - region).is_empty():
            mask |= 1 << index
        else:
            _require((wire & region).is_empty(), "VERIFY_PARTIAL_MARKER")
    return ("none", "left", "right", "both")[mask]


def _measure(rule, regions):
    layer = _evaluate(rule["expr"], regions)
    if rule["measure"] == "spacing":
        a, b = _rectangles(layer, 2)
        _require(a.right < b.left and a.width() == b.width()
                 and (a.bottom, a.top) == (b.bottom, b.top), "VERIFY_TOPOLOGY")
        # The batch grammar uses projected width along the local X axis,
        # independently of whether the parallel run is longer or shorter.
        return dict(targetNm=b.left - a.right, widthNm=a.width(), prlNm=a.height(),
                    marker=_marker(rule, regions, (a, b)))
    _require(not rule["when"] and not rule["tiers"] and rule["exceptInside"] is None,
             "VERIFY_RULE")
    outer, = _rectangles(layer, 1)
    if rule["measure"] == "width":
        return dict(targetNm=outer.width())
    _require(rule["measure"] == "enclosure", "VERIFY_RULE")
    inner, = _rectangles(regions[rule["inner"]], 1)
    margins = [inner.left - outer.left, inner.bottom - outer.bottom,
               outer.right - inner.right, outer.top - inner.top]
    _require(min(margins) >= 0, "VERIFY_TOPOLOGY")
    return dict(targetNm=min(margins), marginsNm=margins)


def _classify(rule, measured):
    limit = rule["limitNm"]
    for tier in rule["tiers"]:
        if measured["widthNm"] >= tier["widthNm"]:
            limit = tier["limitNm"]
    active = all(_matches(measured[guard["metric"] + "Nm"], guard["op"], guard["valueNm"])
                 for guard in rule["when"])
    if not active:
        intent = "INACTIVE"
    elif measured.get("marker") == "both":
        intent = "EXEMPT"
    else:
        intent = "GOOD" if _matches(measured["targetNm"], rule["op"], limit) else "BAD"
    return dict(limitNm=limit, intent=intent)


def verify_cases(layout, indices, rule: dict, pattern: dict) -> list[dict]:
    """Read back and independently evaluate every case cell for one rule in layout."""
    evidence = []
    for case in pattern["cases"]:
        regions = _read_regions(layout, indices, pattern, case)
        measured = _measure(rule, regions)
        for key in ("targetNm", "widthNm", "prlNm", "marker"):
            if key in measured:
                _require(case[key] == measured[key], "VERIFY_MEASUREMENT")
        verdict = _classify(rule, measured)
        _require(case["limitNm"] == verdict["limitNm"], "VERIFY_LIMIT")
        _require(case["intent"] == verdict["intent"], "VERIFY_INTENT")
        evidence.append(dict(cell=case["cell"], **measured, **verdict))
    return evidence


def verify(rule: dict, pattern: dict, path: Path) -> list[dict]:
    """Return measured evidence in case order, or reject the entire rule."""
    try:
        layout, indices = _read_layout(pattern, path)
        return verify_cases(layout, indices, rule, pattern)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise VerificationError("VERIFY_SCHEMA") from None
    except RuntimeError:
        raise VerificationError("VERIFY_GEOMETRY") from None
