"""Tests for offline DRC verdict sanitization, paired-control evaluation and report schema."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator

from engine.batch import compile_batch
from engine.compiler.compare import CompareError, compare_job, expected_for_intent, parse_verdicts

ROOT = Path(__file__).resolve().parents[1]


class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((ROOT / "schemas/report.schema.json").read_text("utf-8"))
        Draft202012Validator.check_schema(schema)
        cls.validator = Draft202012Validator(schema)

    def _golden_verdicts(self, job_dir: Path) -> dict[str, str]:
        manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
        verdicts = {}
        for item in manifest["rules"]:
            if item["status"] != "COMPILED":
                continue
            pat = json.loads((job_dir / item["dir"] / "pattern.json").read_text("utf-8"))
            for case in pat["cases"]:
                verdicts[case["cell"]] = expected_for_intent(case["intent"])
        return verdicts

    def test_exact_match_and_broken_exception_control_detection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_bytes((ROOT / "examples/batch/rules.md").read_bytes())
            summary = compile_batch(work, out)
            job_dir = out / summary["job"]

            golden = self._golden_verdicts(job_dir)
            report = compare_job(job_dir, golden)
            self.validator.validate(report)
            self.assertEqual(report["status"], "MATCH")
            self.assertEqual(report["summary"]["matched"], 194)
            self.assertEqual(report["summary"]["controlsFailed"], 0)
            self.assertEqual(report["summary"]["controlsDiscriminated"], report["summary"]["controlsTotal"])

            # Simulate a DRC deck bug: EXEMPT cells wrongly trigger violations (false positive)
            buggy = dict(golden)
            exempt_cells = [c for c in buggy if c.endswith("_EXEMPT")]
            for c in exempt_cells:
                buggy[c] = "ERROR"
            bad_report = compare_job(job_dir, buggy)
            self.validator.validate(bad_report)
            self.assertEqual(bad_report["status"], "MISMATCH")
            self.assertEqual(bad_report["summary"]["falsePositives"], len(exempt_cells))
            self.assertEqual(bad_report["summary"]["falseNegatives"], 0)
            failed_kinds = {fc["kind"] for r in bad_report["rules"] if r["status"] != "NEEDS_REVIEW" for fc in r["failedControls"]}
            self.assertEqual(failed_kinds, {"exception_left", "exception_right"})
            # Report never leaks layer names or raw text
            serialized = json.dumps(bad_report)
            self.assertNotIn("WAIVER", serialized)
            self.assertNotIn("ACTIVE_WIRE", serialized)

    def test_partial_batch_never_claims_full_match_and_handles_missing_and_unknown(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text(
                "Grid: 5 nm\n- OK: width(A) >= 15 nm\n- Bad: width(A NOT A) >= 20 nm\n",
                encoding="utf-8",
            )
            summary = compile_batch(work, out)
            job_dir = out / summary["job"]

            golden = self._golden_verdicts(job_dir)
            report = compare_job(job_dir, golden)
            self.validator.validate(report)
            # Even when compiled rules match 100%, a PARTIAL batch stays INCOMPLETE.
            self.assertEqual(report["status"], "INCOMPLETE")
            self.assertEqual(report["rules"][0]["status"], "MATCH")
            self.assertEqual(report["rules"][1]["status"], "NEEDS_REVIEW")

            # Dropping one verdict and marking another UNKNOWN keeps controls inconclusive
            cells = sorted(golden)
            partial_verdicts = dict(golden)
            del partial_verdicts[cells[0]]
            partial_verdicts[cells[1]] = "UNKNOWN"
            inc = compare_job(job_dir, partial_verdicts)
            self.validator.validate(inc)
            self.assertEqual(inc["status"], "INCOMPLETE")
            self.assertEqual(inc["summary"]["missing"], 1)
            self.assertEqual(inc["summary"]["unknown"], 1)
            self.assertGreater(inc["summary"]["controlsInconclusive"], 0)

    def test_csv_sanitization_cli_and_error_rejections(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text("Grid: 5 nm\n- R1: width(A) >= 15 nm\n", encoding="utf-8")
            summary = compile_batch(work, out)
            job_dir = out / summary["job"]
            golden = self._golden_verdicts(job_dir)

            # CSV with extra private columns that must be stripped
            csv_path = root / "drc.csv"
            lines = ["cell,actual,deck_path,raw_rule_text"]
            for cell, act in golden.items():
                lines.append(f"{cell},{'PASS' if act == 'CLEAN' else 'FAIL'},/secret/deck.drc,CONFIDENTIAL")
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            report_out = root / "report.json"
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "engine/compiler/compare.py"),
                 str(job_dir), str(csv_path), "--out", str(report_out)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertNotIn("CONFIDENTIAL", proc.stdout)
            self.assertNotIn("/secret/deck.drc", proc.stdout)
            report = json.loads(report_out.read_text("utf-8"))
            self.validator.validate(report)
            self.assertEqual(report["status"], "MATCH")

            # Reject duplicate cell, invalid actual, unknown cell
            dup_csv = root / "dup.csv"
            first_cell = next(iter(golden))
            dup_csv.write_text(f"cell,actual\n{first_cell},PASS\n{first_cell},PASS\n", encoding="utf-8")
            with self.assertRaisesRegex(CompareError, "DUPLICATE_CELL"):
                parse_verdicts(dup_csv)

            with self.assertRaisesRegex(CompareError, "UNKNOWN_CELL"):
                compare_job(job_dir, {**golden, "Q9999_0001_X_GOOD": "CLEAN"})


if __name__ == "__main__":
    unittest.main()
