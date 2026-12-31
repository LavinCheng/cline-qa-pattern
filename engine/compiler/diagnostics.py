"""Minimal failure localization and structured verification diagnostics.

1. minimize_compile_failure(rule, grid): delta-debugs a failing rule IR to a
   minimal sub-rule that reproduces the exact same CompileError code.
2. explain_verification_failure(rule, pattern, gds_path): inspects a layout and
   pinpoints expected vs observed geometry/measurements for failing cells
   without leaking raw PDK text.
"""
from copy import deepcopy
from pathlib import Path

from . import CompileError, coverage, symbolic
from .verify import (
    VerificationError,
    _classify,
    _measure,
    _read_layout,
    _read_regions,
    verify,
)


def _reproduces(rule: dict, grid: int, target_code: str) -> bool:
    try:
        coverage.plan(rule, grid)
        symbolic.synthesize(rule)
    except CompileError as err:
        return err.code == target_code
    return False


def _shrink_expr(expr, predicate):
    """Greedily replace compound boolean nodes with a smaller sub-expression if predicate holds."""
    if isinstance(expr, str):
        return expr
    for branch in (expr["left"], expr["right"]):
        if predicate(branch):
            return _shrink_expr(branch, predicate)
    left = _shrink_expr(expr["left"], lambda sub: predicate({**expr, "left": sub}))
    expr = {**expr, "left": left}
    right = _shrink_expr(expr["right"], lambda sub: predicate({**expr, "right": sub}))
    return {**expr, "right": right}


def minimize_compile_failure(rule: dict, grid: int) -> dict:
    """Return the original error code and a minimal rule IR triggering the same CompileError."""
    try:
        coverage.plan(rule, grid)
        symbolic.synthesize(rule)
    except CompileError as err:
        code = err.code
    else:
        return {"status": "OK", "error": None, "minimizedRule": deepcopy(rule), "dropped": []}

    current = deepcopy(rule)
    dropped: list[str] = []

    # 1. Try dropping exceptInside
    if current.get("exceptInside") is not None:
        cand = deepcopy(current)
        cand["exceptInside"] = None
        if _reproduces(cand, grid, code):
            current = cand
            dropped.append("exceptInside")

    # 2. Try dropping individual when guards
    if current.get("when"):
        kept = []
        for idx, guard in enumerate(current["when"]):
            cand = deepcopy(current)
            cand["when"] = kept + current["when"][idx + 1:]
            if _reproduces(cand, grid, code):
                dropped.append(f"when.{guard['metric']}")
            else:
                kept.append(guard)
        current["when"] = kept

    # 3. Try dropping irrelevant tiers (iterate until fixpoint)
    if current.get("tiers"):
        changed = True
        while changed and current["tiers"]:
            changed = False
            for idx in range(len(current["tiers"])):
                cand = deepcopy(current)
                removed = cand["tiers"].pop(idx)
                if _reproduces(cand, grid, code):
                    current = cand
                    dropped.append(f"tier@{removed['widthNm']}")
                    changed = True
                    break

    # 4. Try shrinking boolean expression tree (only for non-enclosure rules)
    if current.get("measure") != "enclosure" and not isinstance(current.get("expr"), str):
        shrunk = _shrink_expr(
            current["expr"],
            lambda sub: _reproduces({**current, "expr": sub}, grid, code),
        )
        if shrunk != current["expr"]:
            current["expr"] = shrunk
            dropped.append("expr.subtrees")

    return {
        "status": "MINIMIZED",
        "error": code,
        "minimizedRule": current,
        "dropped": dropped,
    }


def _phase_for_code(code: str) -> str:
    if code in ("VERIFY_FILE", "VERIFY_DBU", "VERIFY_GRID", "VERIFY_EMPTY", "VERIFY_LAYER", "VERIFY_TOP"):
        return "LAYOUT_HEADER"
    if code in ("VERIFY_CELL", "VERIFY_INSTANCE", "VERIFY_OVERLAP"):
        return "PLACEMENT"
    if code in ("VERIFY_BOX", "VERIFY_AXIS"):
        return "SHAPE_READBACK"
    if code in ("VERIFY_TOPOLOGY", "VERIFY_PARTIAL_MARKER"):
        return "TOPOLOGY"
    if code in ("VERIFY_MEASUREMENT",):
        return "MEASUREMENT"
    if code in ("VERIFY_LIMIT", "VERIFY_INTENT", "VERIFY_EVIDENCE"):
        return "CLASSIFICATION"
    return "SCHEMA"


def explain_verification_failure(rule: dict, pattern: dict, path: Path) -> dict:
    """Return structured, cell-level expected vs observed diagnostics for a GDS layout."""
    try:
        evidence = verify(rule, pattern, path)
        return {"status": "VERIFIED", "cases": len(evidence), "failures": []}
    except VerificationError:
        pass

    try:
        layout, indices = _read_layout(pattern, path)
    except VerificationError as err:
        return {
            "status": "FAILED",
            "phase": _phase_for_code(err.code),
            "error": err.code,
            "failures": [{"scope": "layout", "phase": _phase_for_code(err.code), "error": err.code}],
        }
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        return {
            "status": "FAILED",
            "phase": "SCHEMA",
            "error": "VERIFY_SCHEMA",
            "failures": [{"scope": "layout", "phase": "SCHEMA", "error": "VERIFY_SCHEMA"}],
        }

    failures: list[dict] = []
    for case in pattern["cases"]:
        cell_name = case.get("cell", "<unknown>")
        base = {
            "scope": "cell",
            "cell": cell_name,
            "axis": case.get("axis"),
            "pivot": case.get("pivot"),
            "goals": list(case.get("goals", [])),
        }
        try:
            regions = _read_regions(layout, indices, pattern, case)
        except VerificationError as err:
            failures.append({**base, "phase": _phase_for_code(err.code), "error": err.code})
            continue

        try:
            measured = _measure(rule, regions)
        except VerificationError as err:
            failures.append({**base, "phase": _phase_for_code(err.code), "error": err.code})
            continue

        mismatches = {}
        for key in ("targetNm", "widthNm", "prlNm", "marker"):
            if key in measured and case.get(key) != measured[key]:
                mismatches[key] = {"expected": case.get(key), "observed": measured[key]}
        if mismatches:
            failures.append({
                **base,
                "phase": "MEASUREMENT",
                "error": "VERIFY_MEASUREMENT",
                "diff": mismatches,
            })
            continue

        try:
            verdict = _classify(rule, measured)
        except VerificationError as err:
            failures.append({**base, "phase": _phase_for_code(err.code), "error": err.code})
            continue

        if case.get("limitNm") != verdict["limitNm"]:
            failures.append({
                **base,
                "phase": "CLASSIFICATION",
                "error": "VERIFY_LIMIT",
                "diff": {"limitNm": {"expected": case.get("limitNm"), "observed": verdict["limitNm"]}},
                "observed": {**measured, **verdict},
            })
            continue

        if case.get("intent") != verdict["intent"]:
            failures.append({
                **base,
                "phase": "CLASSIFICATION",
                "error": "VERIFY_INTENT",
                "diff": {"intent": {"expected": case.get("intent"), "observed": verdict["intent"]}},
                "observed": {**measured, **verdict},
            })

    first_error = failures[0]["error"] if failures else "VERIFY_SCHEMA"
    return {
        "status": "FAILED",
        "phase": _phase_for_code(first_error),
        "error": first_error,
        "failedCases": len(failures),
        "totalCases": len(pattern["cases"]),
        "failures": failures,
    }
