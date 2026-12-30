"""Combine verified per-rule GDS files into one batch GDS and independently verify it.

Each rule gets a non-overlapping wrapper cell under QA_TOP using a unified batch
layer map. Independent readback re-evaluates every leaf cell in the combined GDS
against each rule's frozen IR and recorded evidence.
"""
import json
import math
from pathlib import Path
import re

import klayout.db as db

from . import CompileError
from .verify import VerificationError, verify_cases

_ORDINAL_CELL = re.compile(r"^Q([0-9]{4})_")


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise VerificationError(code)


def _read_rule_artifacts(rule_dir: Path) -> tuple[dict, dict, Path]:
    if rule_dir.is_symlink() or not rule_dir.is_dir():
        raise VerificationError("VERIFY_FILE")
    try:
        rule_path = rule_dir / "rule.json"
        pattern_path = rule_dir / "pattern.json"
        gds_path = rule_dir / "pattern.gds"
        for p in (rule_path, pattern_path, gds_path):
            if p.is_symlink() or not p.is_file():
                raise VerificationError("VERIFY_FILE")
        rule_doc = json.loads(rule_path.read_text(encoding="utf-8"))
        pattern_doc = json.loads(pattern_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise VerificationError("VERIFY_FILE") from None
    if not isinstance(rule_doc, dict) or not isinstance(pattern_doc, dict):
        raise VerificationError("VERIFY_SCHEMA")
    return rule_doc, pattern_doc, gds_path


def _rule_ordinal(pattern_doc: dict) -> int:
    cases = pattern_doc.get("cases")
    if not cases:
        raise CompileError("EMPTY_RULE")
    match = _ORDINAL_CELL.match(cases[0]["cell"])
    if not match:
        raise CompileError("INVALID_CELL")
    ordinal = int(match[1])
    prefix = f"Q{ordinal:04}_"
    if any(not c["cell"].startswith(prefix) for c in cases):
        raise CompileError("INVALID_CELL")
    return ordinal


def _case_pitch(cases: list[dict]) -> int:
    return 3 * max(abs(v) for c in cases for _, *coords in c["boxes"] for v in coords)


def _unified_layer_map(patterns: list[dict]) -> dict[str, list[int]]:
    names = sorted({name for p in patterns for name in p["layerMap"]})
    if not names or len(names) > 65535:
        raise CompileError("LAYER_LIMIT")
    return {name: [i, 0] for i, name in enumerate(names, 1)}


def combine_batch(rule_dirs: list[Path], out_gds: Path) -> dict:
    """Merge verified per-rule GDS files into out_gds under QA_TOP with a unified layerMap."""
    if not rule_dirs:
        raise CompileError("EMPTY_BATCH")

    loaded = [_read_rule_artifacts(d) for d in rule_dirs]
    layer_map = _unified_layer_map([p for _, p, _ in loaded])

    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("QA_TOP")
    target_layers = {name: layout.layer(pair[0], pair[1]) for name, pair in layer_map.items()}

    seen_wrappers: set[str] = set()
    seen_cells: set[str] = set()
    placements: list[dict] = []
    cols = max(1, math.ceil(math.sqrt(len(loaded))))
    max_grid = max(p["gridNm"] for _, p, _ in loaded)
    margin = ((1000 + max_grid - 1) // max_grid) * max_grid
    cursor_x = 0
    cursor_y = 0
    row_height = 0
    total_cases = 0

    for rule_index, (rule_doc, pattern_doc, gds_path) in enumerate(loaded):
        ordinal = _rule_ordinal(pattern_doc)
        wrapper_name = f"RULE_{ordinal:04}"
        if wrapper_name in seen_wrappers:
            raise CompileError("DUPLICATE_RULE")
        seen_wrappers.add(wrapper_name)

        src = db.Layout()
        try:
            src.read(str(gds_path))
        except (RuntimeError, OSError):
            raise CompileError("BAD_SOURCE_GDS") from None
        if abs(src.dbu - 0.001) >= 1e-12:
            raise CompileError("BAD_SOURCE_GDS")

        src_aliases = {tuple(pair): name for name, pair in pattern_doc["layerMap"].items()}
        src_indices = {}
        for idx in src.layer_indices():
            info = src.get_info(idx)
            alias = src_aliases.get((info.layer, info.datatype))
            if alias is None:
                raise CompileError("BAD_SOURCE_GDS")
            src_indices[idx] = alias

        wrapper = layout.create_cell(wrapper_name)
        cases = pattern_doc["cases"]
        pitch = _case_pitch(cases)

        for i, case in enumerate(cases):
            cell_name = case["cell"]
            if cell_name in seen_cells:
                raise CompileError("DUPLICATE_CELL")
            seen_cells.add(cell_name)

            src_cell = src.cell(cell_name)
            if src_cell is None or not src_cell.is_leaf():
                raise CompileError("BAD_SOURCE_GDS")

            dst_cell = layout.create_cell(cell_name)
            for idx, alias in src_indices.items():
                dst_layer = target_layers[alias]
                for shape in src_cell.each_shape(idx):
                    if not shape.is_box():
                        raise CompileError("BAD_SOURCE_GDS")
                    dst_cell.shapes(dst_layer).insert(shape.box)

            wrapper.insert(db.CellInstArray(
                dst_cell.cell_index(),
                db.Trans((i % 6) * pitch, -(i // 6) * pitch),
            ))

        bbox = wrapper.bbox()
        if bbox.empty():
            raise CompileError("EMPTY_RULE")
        dx = cursor_x - bbox.left
        dy = cursor_y - bbox.top
        top.insert(db.CellInstArray(wrapper.cell_index(), db.Trans(dx, dy)))
        row_height = max(row_height, bbox.height())
        if (rule_index + 1) % cols == 0:
            cursor_x = 0
            cursor_y -= row_height + margin
            row_height = 0
        else:
            cursor_x += bbox.width() + margin

        placements.append({
            "cell": wrapper_name,
            "ruleId": rule_doc["entry"]["id"],
            "ordinal": ordinal,
            "x": dx,
            "y": dy,
            "cases": len(cases),
        })
        total_cases += len(cases)

    out_gds.parent.mkdir(parents=True, exist_ok=True)
    layout.write(str(out_gds))
    return {
        "layerMap": layer_map,
        "placements": placements,
        "totalCases": total_cases,
    }


def _require_disjoint_boxes(boxes: list[db.Box]) -> None:
    """Reject any pair of overlapping or touching wrapper bounding boxes in O(n log n) typical time."""
    ordered = sorted(boxes, key=lambda b: (b.left, b.bottom))
    active: list[db.Box] = []
    for box in ordered:
        active = [prior for prior in active if prior.right >= box.left]
        for prior in active:
            if not (box.top < prior.bottom or prior.top < box.bottom):
                raise VerificationError("VERIFY_OVERLAP")
        active.append(box)


def verify_combined(rule_dirs: list[Path], unified_layer_map: dict, combined_gds: Path) -> dict:
    """Independently read back combined_gds and verify structure, non-overlap and every case."""
    try:
        _require(bool(rule_dirs), "VERIFY_EMPTY")
        if combined_gds.is_symlink() or not combined_gds.is_file():
            raise VerificationError("VERIFY_FILE")

        loaded = [_read_rule_artifacts(d) for d in rule_dirs]

        layout = db.Layout()
        try:
            layout.read(str(combined_gds))
        except (RuntimeError, OSError):
            raise VerificationError("VERIFY_FILE") from None

        _require(abs(layout.dbu - 0.001) < 1e-12, "VERIFY_DBU")

        aliases = {tuple(pair): name for name, pair in unified_layer_map.items()}
        _require(len(aliases) == len(unified_layer_map) and len(aliases) > 0, "VERIFY_LAYER")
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

        expected_wrappers: dict[str, tuple[dict, dict]] = {}
        total_cases = 0
        for rule_doc, pattern_doc, _ in loaded:
            cases = pattern_doc["cases"]
            _require(bool(cases) and all(c["boxes"] for c in cases), "VERIFY_EMPTY")
            try:
                ordinal = _rule_ordinal(pattern_doc)
            except CompileError:
                raise VerificationError("VERIFY_CELL") from None
            wrapper_name = f"RULE_{ordinal:04}"
            _require(wrapper_name not in expected_wrappers, "VERIFY_CELL")
            expected_wrappers[wrapper_name] = (rule_doc, pattern_doc)
            total_cases += len(cases)

        _require(layout.cells() == 1 + len(expected_wrappers) + total_cases, "VERIFY_CELL")

        # Verify QA_TOP instances and pairwise non-overlap of rule wrapper bounding boxes.
        placed_boxes: list[db.Box] = []
        remaining_wrappers = dict(expected_wrappers)
        for inst in top.each_inst():
            _require(not inst.is_complex() and not inst.is_regular_array(), "VERIFY_INSTANCE")
            _require(inst.trans.rot == 0 and not inst.trans.is_mirror(), "VERIFY_INSTANCE")
            name = inst.cell.name
            _require(name in remaining_wrappers, "VERIFY_INSTANCE")
            remaining_wrappers.pop(name)
            inst_box = inst.bbox()
            _require(not inst_box.empty(), "VERIFY_EMPTY")
            placed_boxes.append(inst_box)
        _require(not remaining_wrappers, "VERIFY_INSTANCE")
        _require_disjoint_boxes(placed_boxes)

        # Verify each rule wrapper cell and independently re-measure every leaf case.
        verified_cases = 0
        for wrapper_name, (rule_doc, pattern_doc) in expected_wrappers.items():
            wrapper = layout.cell(wrapper_name)
            _require(wrapper is not None and not wrapper.is_leaf(), "VERIFY_CELL")
            _require(all(wrapper.shapes(idx).is_empty() for idx in indices), "VERIFY_TOP")

            cases = pattern_doc["cases"]
            pitch = _case_pitch(cases)
            expected_children = {
                c["cell"]: db.Trans((i % 6) * pitch, -(i // 6) * pitch)
                for i, c in enumerate(cases)
            }
            _require(len(expected_children) == len(cases), "VERIFY_CELL")
            for inst in wrapper.each_inst():
                _require(not inst.is_complex() and not inst.is_regular_array(), "VERIFY_INSTANCE")
                cname = inst.cell.name
                _require(cname in expected_children and expected_children.pop(cname) == inst.trans,
                         "VERIFY_INSTANCE")
            _require(not expected_children, "VERIFY_INSTANCE")

            combined_pattern = {**pattern_doc, "layerMap": unified_layer_map}
            observed = verify_cases(layout, indices, rule_doc["entry"]["rule"], combined_pattern)
            _require(observed == pattern_doc.get("evidence"), "VERIFY_EVIDENCE")
            verified_cases += len(observed)

        return {"rules": len(expected_wrappers), "cases": verified_cases}
    except VerificationError:
        raise
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise VerificationError("VERIFY_SCHEMA") from None
    except RuntimeError:
        raise VerificationError("VERIFY_GEOMETRY") from None
