"""Seeded synthetic rule benchmark and mutation fault-injection verifier.

Generates deterministic L1-L6 synthetic rule documents, runs the full batch
compiler and independent verifier, and injects semantic/geometric faults to
confirm zero false accepts.
"""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory

import klayout.db as db

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.compiler.coverage import first_on_grid
from engine.compiler.verify import VerificationError, verify


def _op(rng: random.Random) -> str:
    return rng.choice([">=", ">"])


def _derived_expr(rng: random.Random, layers: list[str]) -> tuple[list[str], str]:
    """Build 2-level derived layer declarations with guaranteed non-redundant inputs."""
    ops = ["AND", "OR", "XOR", "NOT"]
    a, b, c = layers[:3]
    op1 = rng.choice(ops)
    op2 = rng.choice(ops)
    # Forward reference order tests alias resolution across declarations.
    decls = [
        f"Layer D_OUT = D_BASE {op2} {c}",
        f"Layer D_BASE = {a} {op1} {b}",
    ]
    return decls, "D_OUT"


def generate_document(rng: random.Random, level: str, doc_index: int) -> dict:
    """Generate one deterministic synthetic rules.md document at level L1..L6."""
    grid = rng.choice([1, 2, 5, 7])
    lines = [f"# Synthetic {level} doc {doc_index}", f"Grid: {grid} nm"]
    expected_status = "GENERATED"

    if level == "L1":
        measure = rng.choice(["width", "spacing", "enclosure"])
        limit = rng.randint(grid * 2, grid * 15) + rng.choice([0, 1])
        op = _op(rng)
        if measure == "enclosure":
            lines.append(f"- R1: enclosure(M1, V1) {op} {limit} nm")
        else:
            lines.append(f"- R1: {measure}(M1) {op} {limit} nm")
    elif level == "L2":
        limit = rng.randint(grid * 2, grid * 10) + rng.choice([0, 1])
        op = _op(rng)
        w_min = rng.randint(grid * 3, grid * 12)
        p_min = rng.randint(grid * 4, grid * 14)
        guard_kind = rng.choice(["width", "prl", "both"])
        lines.append(f"- R1: spacing(M1) {op} {limit} nm")
        if guard_kind == "width":
            lines.append(f"  when width {_op(rng)} {w_min} nm")
        elif guard_kind == "prl":
            lines.append(f"  when prl {_op(rng)} {p_min} nm")
        else:
            lines.append(f"  when width {_op(rng)} {w_min} nm and prl {_op(rng)} {p_min} nm")
    elif level == "L3":
        decls, target = _derived_expr(rng, ["LA", "LB", "LC"])
        lines.extend(decls)
        limit1 = rng.randint(grid * 2, grid * 12) + rng.choice([0, 1])
        limit2 = rng.randint(grid * 2, grid * 12) + rng.choice([0, 1])
        lines.append(f"- W1: width({target}) {_op(rng)} {limit1} nm")
        lines.append(f"- S1: spacing(D_BASE) {_op(rng)} {limit2} nm")
    elif level == "L4":
        op = _op(rng)
        base_limit = rng.randint(grid * 3, grid * 8)
        base_edge = first_on_grid(base_limit, op, grid)
        w_tier1 = max(grid * 4, 2 * base_edge + grid * 2)
        tier1_limit = base_edge + grid * rng.randint(2, 4)
        w_tier2 = w_tier1 + grid * rng.randint(3, 6)
        tier2_limit = max(grid * 2, base_edge - grid) if rng.choice([True, False]) else tier1_limit + grid * 2
        if first_on_grid(tier2_limit, op, grid) == first_on_grid(tier1_limit, op, grid):
            tier2_limit = tier1_limit + grid * 2
        lines.append(f"- T1: spacing(M1) {op} {base_limit} nm")
        lines.append(f"  tier width >= {w_tier1} nm : {tier1_limit} nm")
        lines.append(f"  tier width >= {w_tier2} nm : {tier2_limit} nm")
        lines.append("  except both inside WAIVE")
    elif level == "L5":
        decls, target = _derived_expr(rng, ["P1", "P2", "P3"])
        lines.extend(decls)
        op = _op(rng)
        base_limit = rng.randint(grid * 3, grid * 7) + rng.choice([0, 1])
        w_guard = rng.randint(grid * 4, grid * 8)
        p_guard = rng.randint(grid * 5, grid * 10)
        w_guard_edge = first_on_grid(w_guard, ">=", grid)
        w_tier = w_guard_edge + grid * rng.randint(3, 6)
        tier_limit = first_on_grid(base_limit, op, grid) + grid * rng.randint(2, 4)
        lines.append(f"- C1: spacing({target}) {op} {base_limit} nm")
        lines.append(f"  when width >= {w_guard} nm and prl > {p_guard} nm")
        lines.append(f"  tier width >= {w_tier} nm : {tier_limit} nm")
        lines.append("  except both inside EXCL")
        lines.append(f"- C2: enclosure(M_OUT, V_IN) >= {grid * 2} nm")
    elif level == "L6":
        expected_status = "PARTIAL"
        lines.append(f"- OK1: width(A AND B) >= {grid * 3} nm")
        lines.append(f"- Redundant: width(A OR (A AND B)) >= {grid * 3} nm")
        lines.append("- Unsupported: area(A) >= 20 nm")
        lines.append(f"- OK2: enclosure(M1, V1) >= {grid * 2} nm")
    else:
        raise ValueError(f"Unknown level: {level}")

    return {"level": level, "source": "\n".join(lines) + "\n", "expectedStatus": expected_status}


def inject_faults(rule: dict, pattern: dict, gds_path: Path, scratch_dir: Path) -> list[dict]:
    """Run targeted semantic and geometric fault injections against one verified rule."""
    results = []

    def check_fault(name: str, mutated_rule: dict, mutated_pattern: dict, path: Path) -> None:
        try:
            verify(mutated_rule, mutated_pattern, path)
            results.append({"fault": name, "caught": False, "error": None})
        except VerificationError as err:
            results.append({"fault": name, "caught": True, "error": err.code})

    # 1. Flip >= <-> > on the rule (only meaningful when threshold is on-grid or boundary shifts).
    flipped_rule = deepcopy(rule)
    flipped_rule["op"] = ">" if rule["op"] == ">=" else ">="
    if first_on_grid(rule["limitNm"], rule["op"], pattern["gridNm"]) != first_on_grid(
        flipped_rule["limitNm"], flipped_rule["op"], pattern["gridNm"]
    ):
        check_fault("flip_op", flipped_rule, pattern, gds_path)

    # 2. Drop a tier when tiers are present.
    if rule["tiers"]:
        no_tier = deepcopy(rule)
        no_tier["tiers"] = no_tier["tiers"][:-1]
        check_fault("drop_tier", no_tier, pattern, gds_path)

    # 3. Drop a when guard when guards are present.
    if rule["when"]:
        no_when = deepcopy(rule)
        no_when["when"] = no_when["when"][:-1]
        check_fault("drop_when", no_when, pattern, gds_path)

    # 4. Drop exception marker when exceptInside is present.
    if rule["exceptInside"]:
        no_exc = deepcopy(rule)
        no_exc["exceptInside"] = None
        check_fault("drop_exception", no_exc, pattern, gds_path)

    # 5. Swap claimed intent on first case.
    swapped = deepcopy(pattern)
    swapped["cases"][0]["intent"] = "GOOD" if swapped["cases"][0]["intent"] != "GOOD" else "BAD"
    check_fault("swap_intent", rule, swapped, gds_path)

    # 6. Shift one box edge in GDS by +gridNm.
    shifted_gds = scratch_dir / f"{pattern['cases'][0]['cell']}_shifted.gds"
    layout = db.Layout()
    layout.read(str(gds_path))
    cell = layout.cell(pattern["cases"][0]["cell"])
    box_layer, left, bottom, right, top = pattern["cases"][0]["boxes"][0]
    layer_idx = layout.layer(*pattern["layerMap"][box_layer])
    shapes = cell.shapes(layer_idx)
    mutated_shapes = [s.box for s in shapes.each()]
    shapes.clear()
    shifted = False
    for box in mutated_shapes:
        if not shifted and (box.left, box.bottom, box.right, box.top) == (left, bottom, right, top):
            shapes.insert(db.Box(box.left, box.bottom, box.right + pattern["gridNm"], box.top))
            shifted = True
        else:
            shapes.insert(box)
    layout.write(str(shifted_gds))
    check_fault("shift_box", rule, pattern, shifted_gds)

    return results


def run_benchmark(seed: int = 42, count: int = 12) -> dict:
    """Generate synthetic L1-L6 rules, compile, verify and run fault injection."""
    from engine.batch import compile_batch, verify_batch

    rng = random.Random(seed)
    levels = ["L1", "L2", "L3", "L4", "L5", "L6"]
    by_level = {lvl: {"documents": 0, "compiled": 0, "review": 0, "cases": 0} for lvl in levels}

    rules_total = 0
    rules_compiled = 0
    rules_review = 0
    cases_verified = 0
    controls_verified = 0
    faults_injected = 0
    faults_caught = 0
    status_mismatches = 0
    fault_counts = Counter()

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for idx in range(count):
            level = levels[idx % len(levels)]
            spec = generate_document(rng, level, idx + 1)
            work = root / f"work_{idx}"
            out = root / f"out_{idx}"
            scratch = root / f"scratch_{idx}"
            work.mkdir()
            scratch.mkdir()
            (work / "rules.md").write_text(spec["source"], encoding="utf-8")

            summary = compile_batch(work, out)
            if summary["status"] != spec["expectedStatus"]:
                status_mismatches += 1
            job_dir = out / summary["job"]
            verify_batch(job_dir)

            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            by_level[level]["documents"] += 1
            by_level[level]["compiled"] += summary["compiled"]
            by_level[level]["review"] += summary["review"]
            by_level[level]["cases"] += summary["cases"]

            rules_total += summary["total"]
            rules_compiled += summary["compiled"]
            rules_review += summary["review"]
            cases_verified += summary["cases"]

            for item in manifest["rules"]:
                if item["status"] != "COMPILED":
                    continue
                controls_verified += item["controls"]
                rule_dir = job_dir / item["dir"]
                rule_doc = json.loads((rule_dir / "rule.json").read_text("utf-8"))
                pattern_doc = json.loads((rule_dir / "pattern.json").read_text("utf-8"))
                faults = inject_faults(
                    rule_doc["entry"]["rule"],
                    pattern_doc,
                    rule_dir / "pattern.gds",
                    scratch,
                )
                for f in faults:
                    faults_injected += 1
                    if f["caught"]:
                        faults_caught += 1
                        fault_counts[f["fault"]] += 1

    false_accepts = faults_injected - faults_caught
    return {
        "version": 1,
        "seed": seed,
        "documents": count,
        "rulesTotal": rules_total,
        "rulesCompiled": rules_compiled,
        "rulesReview": rules_review,
        "casesVerified": cases_verified,
        "controlsVerified": controls_verified,
        "faultsInjected": faults_injected,
        "faultsCaught": faults_caught,
        "falseAccepts": false_accepts,
        "statusMismatches": status_mismatches,
        "faultsByKind": dict(sorted(fault_counts.items())),
        "byLevel": by_level,
        "passed": false_accepts == 0 and status_mismatches == 0 and faults_injected > 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run seeded synthetic QA compiler benchmark.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--count", type=int, default=12)
    args = parser.parse_args(argv)
    report = run_benchmark(seed=args.seed, count=args.count)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
