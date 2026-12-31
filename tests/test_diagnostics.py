"""Tests for failure minimization and structured GDS verification diagnostics."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import klayout.db as db

from engine.compiler import coverage, frontend, symbolic
from engine.compiler.diagnostics import explain_verification_failure, minimize_compile_failure
from engine.patterns import write_gds


class DiagnosticsTests(unittest.TestCase):
    def test_minimize_redundant_mask_strips_irrelevant_clauses_and_branches(self):
        source = """Grid: 5 nm
Layer RED = A OR (A AND B)
Layer BIG = (RED OR C) XOR F
- R1: spacing(BIG) >= 80 nm
  when width >= 100 nm and prl > 200 nm
  tier width >= 300 nm : 120 nm
  except both inside WAIVE
"""
        doc = frontend.parse_document(source)
        rule = doc["entries"][0]["rule"]
        result = minimize_compile_failure(rule, doc["gridNm"])
        self.assertEqual(result["status"], "MINIMIZED")
        self.assertEqual(result["error"], "REDUNDANT_MASK")
        minimized = result["minimizedRule"]
        self.assertEqual(minimized["when"], [])
        self.assertEqual(minimized["tiers"], [])
        self.assertIsNone(minimized["exceptInside"])
        # Minimized expression pinpoints RED = A OR (A AND B), stripping C and F.
        self.assertEqual(
            minimized["expr"],
            {"op": "OR", "left": "A", "right": {"op": "AND", "left": "A", "right": "B"}},
        )
        self.assertIn("exceptInside", result["dropped"])
        self.assertIn("expr.subtrees", result["dropped"])

    def test_minimize_indistinguishable_tier_isolates_conflicting_band(self):
        source = """Grid: 5 nm
- R1: spacing((A AND B) NOT C) >= 80 nm
  when width >= 100 nm and prl > 200 nm
  tier width >= 200 nm : 100 nm
  tier width >= 300 nm : 98 nm
  tier width >= 400 nm : 140 nm
  except both inside MARK
"""
        doc = frontend.parse_document(source)
        rule = doc["entries"][0]["rule"]
        result = minimize_compile_failure(rule, doc["gridNm"])
        self.assertEqual(result["status"], "MINIMIZED")
        self.assertEqual(result["error"], "INDISTINGUISHABLE_TIER")
        minimized = result["minimizedRule"]
        # Only the two conflicting tiers (200->100 and 300->98, both round to 100 on grid 5) remain.
        self.assertEqual(
            minimized["tiers"],
            [{"widthNm": 200, "limitNm": 100}, {"widthNm": 300, "limitNm": 98}],
        )
        self.assertIsInstance(minimized["expr"], str)
        self.assertIsNone(minimized["exceptInside"])

    def test_explain_verification_failure_pinpoints_intent_and_measurement_diffs(self):
        doc = frontend.parse_document("""Grid: 5 nm
- R1: spacing(A AND B) >= 20 nm
  when width >= 40 nm
""")
        rule = doc["entries"][0]["rule"]
        cov = coverage.plan(rule, 5)
        ssp = symbolic.synthesize(rule)
        layers = {k: [i, 0] for i, k in enumerate(symbolic.aliases(rule), 1)}
        pattern = symbolic.realize(ssp, cov, layers, 1)

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pattern.gds"
            write_gds(pattern, path)
            ok = explain_verification_failure(rule, pattern, path)
            self.assertEqual(ok["status"], "VERIFIED")
            self.assertEqual(ok["failures"], [])

            # Mutate intent on two cells and targetNm on a third
            tampered = deepcopy(pattern)
            tampered["cases"][0]["intent"] = "GOOD"
            tampered["cases"][1]["targetNm"] = 999
            report = explain_verification_failure(rule, tampered, path)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["failedCases"], 2)
            self.assertEqual(report["failures"][0]["phase"], "CLASSIFICATION")
            self.assertEqual(report["failures"][0]["error"], "VERIFY_INTENT")
            self.assertEqual(
                report["failures"][0]["diff"]["intent"],
                {"expected": "GOOD", "observed": "BAD"},
            )
            self.assertEqual(report["failures"][1]["phase"], "MEASUREMENT")
            self.assertEqual(report["failures"][1]["error"], "VERIFY_MEASUREMENT")
            self.assertEqual(report["failures"][1]["diff"]["targetNm"]["expected"], 999)

            # Mutate layout DBU to verify layout-level header diagnostics
            bad_dbu = Path(tmp) / "bad_dbu.gds"
            layout = db.Layout()
            layout.read(str(path))
            layout.dbu = 0.002
            layout.write(str(bad_dbu))
            header_err = explain_verification_failure(rule, pattern, bad_dbu)
            self.assertEqual(header_err["status"], "FAILED")
            self.assertEqual(header_err["phase"], "LAYOUT_HEADER")
            self.assertEqual(header_err["error"], "VERIFY_DBU")


if __name__ == "__main__":
    unittest.main()
