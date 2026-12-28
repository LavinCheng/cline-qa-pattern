"""Synthetic KLayout demo. Input is a fixed suite name, never an external deck."""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

import klayout.db as db

RULES = json.loads((Path(__file__).resolve().parents[1] / "fixtures/rules.json").read_text())
LAYERS = {"A": 1, "B": 2, "C": 3}
DBU = 0.001  # Synthetic layout unit in micrometres, unrelated to any foundry.


def plan(suite):
    rule = RULES[suite]
    cases = []
    for name, expected in rule["expect"].items():
        n = rule["minimum"] + {"LOW": -1, "AT": 0, "HIGH": 1, "MASKED": -1}[name] * rule["grid"]
        if suite == "spacing":
            boxes = [["A", 0, 0, 20, 40], ["A", 20 + n, 0, 40 + n, 40]]
        else:
            # A and B overlap on [5,25]. C trims the left edge to x = 25 - n.
            # MASKED removes the entire overlap, leaving no derived shape.
            stop = 25 if name == "MASKED" else 25 - n
            boxes = [["A", 0, 0, 25, 40], ["B", 5, -5, 35, 45], ["C", 0, -5, stop, 45]]
        for axis in ("X", "Y"):
            oriented = boxes if axis == "X" else [[l, y, x, v, u] for l, x, y, u, v in boxes]
            cases.append({"id": rule["id"] + "_" + name + "_" + axis,
                          "scenario": name, "axis": axis, "expected": expected,
                          "target": None if name == "MASKED" else n, "boxes": oriented})
    return cases


def write_gds(cases, path):
    layout = db.Layout()
    layout.dbu = DBU
    top = layout.create_cell("QA_TOP")
    for index, case in enumerate(cases):
        cell = layout.create_cell(case["id"])
        for layer, *coords in case["boxes"]:
            cell.shapes(layout.layer(LAYERS[layer], 0)).insert(db.Box(*coords))
        top.insert(db.CellInstArray(cell.cell_index(), db.Trans(index * 100, 0)))
    layout.write(str(path))


def region(expr, layers):
    if isinstance(expr, str):
        return layers[expr]
    (op, children), = expr.items()
    left, right = (region(child, layers) for child in children)
    if op == "intersection":
        return left & right
    if op == "difference":
        return left - right
    raise ValueError("Unsupported expression")


def check_gds(suite, cases, path, *, deck_limit=10):
    # The check has its own threshold. Never derive the verdict from measured >= target.
    layout = db.Layout()
    layout.read(str(path))
    if abs(layout.dbu - DBU) > 1e-12 or layout.top_cell().name != "QA_TOP":
        raise ValueError("Invalid layout metadata")
    rows = []
    for case in cases:
        cell = layout.cell(case["id"])
        if cell is None:
            raise ValueError("Missing cell")
        layers = {key: db.Region(cell.shapes(layout.layer(layer, 0))) for key, layer in LAYERS.items()}
        for key, shapes in layers.items():
            intended = db.Region()
            for layer, *coords in case["boxes"]:
                if key == layer:
                    intended.insert(db.Box(*coords))
            if not (shapes ^ intended).is_empty():
                raise ValueError("GDS readback differs from geometry plan")
        derived = region(RULES[suite]["layer"], layers)
        spans = sorted((p.bbox().left, p.bbox().right) if case["axis"] == "X"
                       else (p.bbox().bottom, p.bbox().top) for p in derived.each())
        if suite == "spacing":
            if len(spans) != 2:
                raise ValueError("Expected two separate shapes")
            measured = spans[1][0] - spans[0][1]
            markers = layers["A"].space_check(deck_limit)
        else:
            if len(spans) != (0 if case["scenario"] == "MASKED" else 1):
                raise ValueError("Invalid derived shape count")
            measured = spans[0][1] - spans[0][0] if spans else None
            # Independent expression for the demo check, separate from the IR interpreter.
            markers = ((layers["A"] & layers["B"]) - layers["C"]).width_check(deck_limit)
        if measured != case["target"]:
            raise ValueError("Unexpected measured dimension")
        actual = "CLEAN" if markers.is_empty() else "ERROR"
        rows.append({"id": case["id"], "expected": case["expected"], "actual": actual,
                     "measured": measured, "markers": [str(m) for m in markers.each()]})
    return rows


def run(suite, out):
    job = uuid4().hex
    root = out / job
    root.mkdir(parents=True, mode=0o700, exist_ok=False)
    cases = plan(suite)
    (root / "rule.json").write_text(json.dumps(RULES[suite], indent=2))
    (root / "testplan.json").write_text(json.dumps(
        [{k: v for k, v in c.items() if k != "boxes"} for c in cases], indent=2))
    (root / "pattern.json").write_text(json.dumps(cases, indent=2))
    path = root / "pattern.gds"
    write_gds(cases, path)
    rows = check_gds(suite, cases, path)
    failed = [r["id"] for r in rows if r["expected"] != r["actual"]]
    summary = {"job": job, "suite": suite, "synthetic": True,
               "status": "MISMATCH" if failed else "MATCH", "total": len(rows),
               "violations": sum(r["actual"] == "ERROR" for r in rows), "mismatches": failed}
    (root / "report.json").write_text(json.dumps({**summary, "cases": rows}, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=RULES)
    args = parser.parse_args()
    print(json.dumps(run(args.suite, Path(os.environ["QA_OUTPUT_DIR"]))))
