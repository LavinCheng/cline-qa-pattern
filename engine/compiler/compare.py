"""Offline DRC verdict sanitizer and paired-control comparator for batch QA jobs.

Compares frozen GOOD/BAD/EXEMPT/INACTIVE expectations and single-variable
controls against offline EDA DRC results (CSV or JSON). Never reads or emits
raw PDK coordinates, deck text or layer names.
"""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.compiler.verify import VerificationError

_ACTUAL_MAP = {
    "PASS": "CLEAN",
    "CLEAN": "CLEAN",
    "FAIL": "ERROR",
    "ERROR": "ERROR",
    "SKIPPED": "UNKNOWN",
    "UNKNOWN": "UNKNOWN",
}
_CELL_PATTERN = re.compile(r"^Q[0-9]{4}_[0-9]{4}_[XY]_(GOOD|BAD|EXEMPT|INACTIVE)$")


class CompareError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def parse_verdicts(path: Path) -> dict[str, str]:
    """Read and sanitize CSV (cell,actual) or JSON ([{cell,actual}]) DRC verdicts."""
    if path.is_symlink() or not path.is_file():
        raise CompareError("BAD_VERDICT_FILE")
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise CompareError("BAD_VERDICT_FILE") from None

    rows: list[tuple[str, str]] = []
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise CompareError("BAD_VERDICT_FILE") from None
        if not isinstance(data, list):
            raise CompareError("BAD_VERDICT_FILE")
        for item in data:
            if not isinstance(item, dict) or "cell" not in item or "actual" not in item:
                raise CompareError("INVALID_ROW")
            rows.append((str(item["cell"]).strip(), str(item["actual"]).strip()))
    else:
        reader = csv.DictReader(raw.splitlines())
        if not reader.fieldnames or "cell" not in reader.fieldnames or "actual" not in reader.fieldnames:
            raise CompareError("BAD_CSV_HEADER")
        for row in reader:
            cell = (row.get("cell") or "").strip()
            actual = (row.get("actual") or "").strip()
            if not cell and not actual:
                continue
            rows.append((cell, actual))

    verdicts: dict[str, str] = {}
    for cell, actual_raw in rows:
        if not _CELL_PATTERN.fullmatch(cell):
            raise CompareError("INVALID_CELL")
        normalized = _ACTUAL_MAP.get(actual_raw.upper())
        if normalized is None:
            raise CompareError("INVALID_ACTUAL")
        if cell in verdicts:
            raise CompareError("DUPLICATE_CELL")
        verdicts[cell] = normalized
    return verdicts


def expected_for_intent(intent: str) -> str:
    return "ERROR" if intent == "BAD" else "CLEAN"


def compare_job(job_dir: Path, verdicts: dict[str, str], *, verify_first: bool = True) -> dict:
    """Compare sanitized DRC verdicts against a verified batch compiler job."""
    if verify_first:
        from engine.batch import verify_batch

        try:
            verify_batch(job_dir)
        except VerificationError as err:
            raise CompareError(err.code) from None

    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    all_known_cells: set[str] = set()
    loaded_rules: list[tuple[dict, dict | None, dict | None]] = []

    for item in manifest["rules"]:
        if item["status"] != "COMPILED":
            loaded_rules.append((item, None, None))
            continue
        rule_dir = job_dir / item["dir"]
        cov_doc = json.loads((rule_dir / "coverage.json").read_text(encoding="utf-8"))
        pat_doc = json.loads((rule_dir / "pattern.json").read_text(encoding="utf-8"))
        for case in pat_doc["cases"]:
            all_known_cells.add(case["cell"])
        loaded_rules.append((item, cov_doc, pat_doc))

    unknown_cells = set(verdicts) - all_known_cells
    if unknown_cells:
        raise CompareError("UNKNOWN_CELL")

    totals = {
        "rulesTotal": len(manifest["rules"]),
        "rulesCompiled": manifest["summary"]["compiled"],
        "rulesReview": manifest["summary"]["review"],
        "casesTotal": 0,
        "matched": 0,
        "falseNegatives": 0,
        "falsePositives": 0,
        "unknown": 0,
        "missing": 0,
        "controlsTotal": 0,
        "controlsDiscriminated": 0,
        "controlsFailed": 0,
        "controlsInconclusive": 0,
    }
    rule_reports: list[dict] = []

    for item, cov_doc, pat_doc in loaded_rules:
        if item["status"] != "COMPILED" or cov_doc is None or pat_doc is None:
            rule_reports.append({
                "ordinal": item["ordinal"],
                "id": item["id"],
                "status": "NEEDS_REVIEW",
                "error": item["error"],
            })
            continue

        matched = fn = fp = unk = miss = 0
        mismatches: list[dict] = []
        case_outcomes: dict[str, str] = {}
        goal_index: dict[tuple[str, str, str], dict] = {}
        pivots: list[str] = []

        for case in pat_doc["cases"]:
            cell = case["cell"]
            if case["pivot"] not in pivots:
                pivots.append(case["pivot"])
            for g in case["goals"]:
                goal_index[(case["pivot"], case["axis"], g)] = case

            exp = expected_for_intent(case["intent"])
            act = verdicts.get(cell)
            if act is None:
                miss += 1
                case_outcomes[cell] = "MISSING"
            elif act == "UNKNOWN":
                unk += 1
                case_outcomes[cell] = "UNKNOWN"
            elif act == exp:
                matched += 1
                case_outcomes[cell] = "MATCH"
            else:
                kind = "FALSE_NEGATIVE" if exp == "ERROR" else "FALSE_POSITIVE"
                if kind == "FALSE_NEGATIVE":
                    fn += 1
                else:
                    fp += 1
                case_outcomes[cell] = kind
                mismatches.append({
                    "cell": cell,
                    "intent": case["intent"],
                    "expected": exp,
                    "actual": act,
                    "kind": kind,
                })

        ctrl_total = ctrl_ok = ctrl_fail = ctrl_inc = 0
        failed_controls: list[dict] = []
        for pivot in pivots:
            for axis in ("X", "Y"):
                for ctrl in cov_doc["controls"]:
                    ctrl_total += 1
                    ca = goal_index[(pivot, axis, ctrl["a"])]
                    cb = goal_index[(pivot, axis, ctrl["b"])]
                    oa = case_outcomes[ca["cell"]]
                    ob = case_outcomes[cb["cell"]]
                    if oa in ("MISSING", "UNKNOWN") or ob in ("MISSING", "UNKNOWN"):
                        ctrl_inc += 1
                    elif oa == "MATCH" and ob == "MATCH":
                        ctrl_ok += 1
                    else:
                        ctrl_fail += 1
                        failed_controls.append({
                            "kind": ctrl["kind"],
                            "axis": axis,
                            "a": ctrl["a"],
                            "b": ctrl["b"],
                            "cellA": ca["cell"],
                            "cellB": cb["cell"],
                        })

        if fn > 0 or fp > 0:
            r_status = "MISMATCH"
        elif unk > 0 or miss > 0:
            r_status = "INCOMPLETE"
        else:
            r_status = "MATCH"

        cases_total = len(pat_doc["cases"])
        totals["casesTotal"] += cases_total
        totals["matched"] += matched
        totals["falseNegatives"] += fn
        totals["falsePositives"] += fp
        totals["unknown"] += unk
        totals["missing"] += miss
        totals["controlsTotal"] += ctrl_total
        totals["controlsDiscriminated"] += ctrl_ok
        totals["controlsFailed"] += ctrl_fail
        totals["controlsInconclusive"] += ctrl_inc

        rule_reports.append({
            "ordinal": item["ordinal"],
            "id": item["id"],
            "status": r_status,
            "casesTotal": cases_total,
            "matched": matched,
            "falseNegatives": fn,
            "falsePositives": fp,
            "unknown": unk,
            "missing": miss,
            "controlsTotal": ctrl_total,
            "controlsDiscriminated": ctrl_ok,
            "controlsFailed": ctrl_fail,
            "controlsInconclusive": ctrl_inc,
            "mismatches": mismatches,
            "failedControls": failed_controls,
        })

    if totals["falseNegatives"] > 0 or totals["falsePositives"] > 0:
        overall = "MISMATCH"
    elif totals["rulesCompiled"] == 0:
        overall = "INCONCLUSIVE"
    elif totals["missing"] > 0 or totals["unknown"] > 0 or totals["rulesReview"] > 0:
        overall = "INCOMPLETE"
    else:
        overall = "MATCH"

    return {
        "version": 1,
        "job": manifest["job"],
        "batchStatus": manifest["status"],
        "status": overall,
        "summary": totals,
        "rules": rule_reports,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare offline DRC verdicts against a batch QA job.")
    parser.add_argument("job_dir", type=Path, help="Published batch job directory")
    parser.add_argument("verdicts", type=Path, help="CSV (cell,actual) or JSON verdict file")
    parser.add_argument("--out", type=Path, help="Optional output path for sanitized report.json")
    args = parser.parse_args(argv)
    try:
        verdicts = parse_verdicts(args.verdicts)
        report = compare_job(args.job_dir, verdicts)
    except CompareError as err:
        print(json.dumps({"status": "INVALID", "error": err.code}))
        return 1
    rendered = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
