"""Tests for the compiler capability registry and sanitized gap analyzer."""
import json
from pathlib import Path
import unittest

from engine.compiler.capabilities import analyze_document, inspect_capabilities, route_error

ROOT = Path(__file__).resolve().parents[1]


class CapabilityTests(unittest.TestCase):
    def test_capabilities_manifest_is_json_safe_and_complete(self):
        caps = inspect_capabilities()
        self.assertEqual(caps, json.loads(json.dumps(caps)))
        self.assertEqual(set(caps["measures"].keys()), {"width", "spacing", "enclosure"})
        self.assertEqual(set(caps["booleanOperators"].keys()), {"AND", "OR", "XOR", "NOT"})
        self.assertEqual(caps["limits"]["maxRules"], 4096)
        self.assertEqual(caps["limits"]["maxPhysicalMasks"], 8)
        self.assertEqual(set(caps["contracts"]), {"rule", "coverage", "ssp", "pattern", "manifest"})

    def test_analyze_batch_example_all_ready(self):
        source = (ROOT / "examples/batch/rules.md").read_text("utf-8")
        report = analyze_document(source)
        self.assertEqual(report["status"], "READY")
        self.assertEqual(report["summary"]["total"], 3)
        self.assertEqual(report["summary"]["ready"], 3)
        self.assertEqual(report["summary"]["gaps"], 0)
        self.assertEqual(report["summary"]["routes"], {"REUSE": 3})
        self.assertEqual(report["summary"]["measures"], {"enclosure": 1, "spacing": 1, "width": 1})
        # No raw layer names or rule expressions leak into the report.
        serialized = json.dumps(report)
        self.assertNotIn("ACTIVE_WIRE", serialized)
        self.assertNotIn("WAIVER", serialized)

    def test_analyze_mixed_gaps_routes_semantics_and_extensions(self):
        source = """Grid: 5 nm
- Good1: width(A AND B) >= 20 nm
- UnsupportedMetric: area(A) >= 20 nm
- TooManyMasks: width(A OR B OR C OR D OR E OR F OR G OR H OR I) >= 20 nm
- Redundant: width(A OR (A AND B)) >= 20 nm
- TooSmall: width(A) >= 5 nm
"""
        report = analyze_document(source)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["summary"]["ready"], 1)
        self.assertEqual(report["summary"]["gaps"], 4)
        self.assertEqual(
            report["summary"]["routes"],
            {"EXTEND_OPERATOR": 2, "REUSE": 1, "REVIEW_SEMANTICS": 2},
        )
        self.assertEqual(route_error("MASK_BUDGET"), "EXTEND_OPERATOR")
        self.assertEqual(route_error("REDUNDANT_MASK"), "REVIEW_SEMANTICS")

    def test_document_level_error(self):
        report = analyze_document("Layer A = B\nLayer B = A\n- R1: width(A) >= 10 nm\n")
        self.assertEqual(report["status"], "DOCUMENT_ERROR")
        self.assertEqual(report["error"], "LAYER_CYCLE")
        self.assertEqual(report["line"], 1)
        self.assertEqual(report["route"], "REVIEW_SEMANTICS")


if __name__ == "__main__":
    unittest.main()
