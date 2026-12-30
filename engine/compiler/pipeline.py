"""Compile and independently verify one parsed rule into four JSON contracts and GDS.

Each stage writes its artifact and reads the previous contract back from disk so
no unserialized Python state can bypass the published contracts.
"""
from collections import Counter
import json
from pathlib import Path
import shutil
import uuid

from engine.patterns import write_gds
from . import CompileError, coverage, symbolic
from .verify import VerificationError, verify

RULE_ARTIFACTS = ("rule.json", "coverage.json", "ssp.json", "pattern.json", "pattern.gds")


def _dump_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _load_json(path: Path) -> dict:
    try:
        if path.is_symlink() or not path.is_file():
            raise VerificationError("VERIFY_FILE")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise VerificationError("VERIFY_FILE") from None
    if not isinstance(data, dict):
        raise VerificationError("VERIFY_SCHEMA")
    return data


def _resolve_layer_map(rule: dict, layer_map: dict | None) -> dict[str, list[int]]:
    required = symbolic.aliases(rule)
    if layer_map is None:
        return {name: [i, 0] for i, name in enumerate(required, 1)}
    resolved = {}
    for name in required:
        if name not in layer_map:
            raise CompileError("MISSING_LAYER")
        pair = layer_map[name]
        if (not isinstance(pair, list) or len(pair) != 2 or type(pair[0]) is not int
                or type(pair[1]) is not int or not 1 <= pair[0] <= 65535 or pair[1] != 0):
            raise CompileError("INVALID_LAYER_MAP")
        resolved[name] = [pair[0], pair[1]]
    return resolved


def intent_counts(cases: list[dict]) -> dict[str, int]:
    counts = Counter(case["intent"] for case in cases)
    return {
        "cases": len(cases),
        "good": counts["GOOD"],
        "bad": counts["BAD"],
        "exempt": counts["EXEMPT"],
        "inactive": counts["INACTIVE"],
    }


def compile_rule(
    entry: dict,
    source_sha256: str,
    grid_nm: int,
    ordinal: int,
    out_dir: Path,
    *,
    layer_map: dict | None = None,
) -> dict:
    """Compile one validated entry atomically into out_dir and return verified metadata."""
    if "rule" not in entry or "error" in entry:
        raise CompileError(entry.get("error", "INVALID_ENTRY"))
    if out_dir.exists() or out_dir.is_symlink():
        raise CompileError("OUTPUT_EXISTS")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    stage = out_dir.parent / f".{out_dir.name}.{uuid.uuid4().hex[:8]}"
    stage.mkdir(mode=0o700)
    try:
        frozen = {
            "version": 1,
            "sourceSha256": source_sha256,
            "gridNm": grid_nm,
            "entry": {
                "id": entry["id"],
                "sourceLine": entry["sourceLine"],
                "endLine": entry["endLine"],
                "rule": entry["rule"],
            },
        }
        rule_path = stage / "rule.json"
        _dump_json(rule_path, frozen)

        rule_doc = _load_json(rule_path)
        rule = rule_doc["entry"]["rule"]

        cov_path = stage / "coverage.json"
        _dump_json(cov_path, coverage.plan(rule, rule_doc["gridNm"]))

        ssp_path = stage / "ssp.json"
        _dump_json(ssp_path, symbolic.synthesize(rule))

        cov_doc = _load_json(cov_path)
        ssp_doc = _load_json(ssp_path)
        resolved_layers = _resolve_layer_map(rule, layer_map)
        pattern_doc = symbolic.realize(ssp_doc, cov_doc, resolved_layers, ordinal)

        gds_path = stage / "pattern.gds"
        write_gds(pattern_doc, gds_path)
        evidence = verify(rule, pattern_doc, gds_path)
        pattern_doc["evidence"] = evidence

        pattern_path = stage / "pattern.json"
        _dump_json(pattern_path, pattern_doc)

        # Final disk round-trip verification before atomic publication.
        verified = verify_rule_dir(stage)
        stage.rename(out_dir)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    counts = intent_counts(pattern_doc["cases"])
    return {
        "id": rule_doc["entry"]["id"],
        "ordinal": ordinal,
        "sourceLine": rule_doc["entry"]["sourceLine"],
        "endLine": rule_doc["entry"]["endLine"],
        "measure": rule["measure"],
        "goals": len(cov_doc["goals"]),
        "controls": len(cov_doc["controls"]),
        "families": len(ssp_doc["families"]),
        **counts,
        "layerMap": resolved_layers,
        "evidenceCount": len(verified),
    }


def verify_rule_dir(rule_dir: Path) -> list[dict]:
    """Independently re-verify a published rule directory from disk artifacts."""
    if rule_dir.is_symlink() or not rule_dir.is_dir():
        raise VerificationError("VERIFY_FILE")
    rule_doc = _load_json(rule_dir / "rule.json")
    cov_doc = _load_json(rule_dir / "coverage.json")
    ssp_doc = _load_json(rule_dir / "ssp.json")
    pattern_doc = _load_json(rule_dir / "pattern.json")
    gds_path = rule_dir / "pattern.gds"
    if gds_path.is_symlink() or not gds_path.is_file():
        raise VerificationError("VERIFY_FILE")

    try:
        rule = rule_doc["entry"]["rule"]
        grid = rule_doc["gridNm"]
        expected_goals = {g["key"] for g in cov_doc["goals"]}
        pivots = [f["pivot"] for f in ssp_doc["families"]]
    except (KeyError, TypeError):
        raise VerificationError("VERIFY_SCHEMA") from None

    if pattern_doc.get("gridNm") != grid or cov_doc.get("gridNm") != grid:
        raise VerificationError("VERIFY_GRID")

    observed = verify(rule, pattern_doc, gds_path)
    if pattern_doc.get("evidence") != observed:
        raise VerificationError("VERIFY_EVIDENCE")

    # Confirm every coverage goal was realized on both axes for every witness pivot.
    for pivot in pivots:
        for axis in ("X", "Y"):
            covered = {
                g
                for case in pattern_doc["cases"]
                if case["pivot"] == pivot and case["axis"] == axis
                for g in case["goals"]
            }
            if covered != expected_goals:
                raise VerificationError("VERIFY_COVERAGE")
    return observed
