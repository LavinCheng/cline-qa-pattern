"""Tests for the per-rule compiler pipeline and independent directory verification."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator

from engine.compiler import CompileError, frontend
from engine.compiler.pipeline import RULE_ARTIFACTS, compile_rule, verify_rule_dir
from engine.compiler.verify import VerificationError

ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validators = {
            name: Draft202012Validator(json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text()))
            for name in ("rule", "coverage", "ssp", "pattern")
        }

    def test_compile_all_batch_examples_and_validate_schemas(self):
        raw = (ROOT / "examples/batch/rules.md").read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        doc = frontend.parse_document(raw.decode("utf-8"))

        with TemporaryDirectory() as tmp:
            for ordinal, entry in enumerate(doc["entries"], 1):
                out_dir = Path(tmp) / f"{ordinal:04}_{entry['id']}"
                summary = compile_rule(entry, sha, doc["gridNm"], ordinal, out_dir)
                self.assertEqual(sorted(p.name for p in out_dir.iterdir()), sorted(RULE_ARTIFACTS))
                for name, validator in self.validators.items():
                    artifact = json.loads((out_dir / f"{name}.json").read_text("utf-8"))
                    validator.validate(artifact)
                evidence = verify_rule_dir(out_dir)
                self.assertEqual(len(evidence), summary["cases"])
                self.assertEqual(summary["cases"], summary["good"] + summary["bad"] + summary["exempt"] + summary["inactive"])

    def test_custom_layer_map_subset_and_failure_cleanup(self):
        doc = frontend.parse_document("Grid: 5 nm\n- W1: width(A AND B) >= 20 nm\n")
        sha = hashlib.sha256(b"x").hexdigest()
        entry = doc["entries"][0]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "0001_W1"
            summary = compile_rule(entry, sha, 5, 1, out_dir, layer_map={"A": [7, 0], "B": [9, 0], "Z": [12, 0]})
            self.assertEqual(summary["layerMap"], {"A": [7, 0], "B": [9, 0]})
            verify_rule_dir(out_dir)

            # Failing compilation must leave no output or staging directory behind.
            bad_doc = frontend.parse_document("Grid: 5 nm\n- Bad: width(A NOT A) >= 20 nm\n")
            bad_dir = root / "0002_Bad"
            with self.assertRaisesRegex(CompileError, "REDUNDANT_MASK"):
                compile_rule(bad_doc["entries"][0], sha, 5, 2, bad_dir)
            self.assertEqual([p.name for p in root.iterdir()], ["0001_W1"])

    def test_tampered_evidence_or_coverage_is_rejected(self):
        doc = frontend.parse_document("Grid: 5 nm\n- W1: width(A) >= 20 nm\n")
        sha = hashlib.sha256(b"y").hexdigest()
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "0001_W1"
            compile_rule(doc["entries"][0], sha, 5, 1, out_dir)

            # Tamper recorded evidence in pattern.json
            p_path = out_dir / "pattern.json"
            original = p_path.read_text("utf-8")
            tampered = json.loads(original)
            tampered["evidence"][0]["intent"] = "GOOD" if tampered["evidence"][0]["intent"] == "BAD" else "BAD"
            p_path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(VerificationError, "VERIFY_EVIDENCE"):
                verify_rule_dir(out_dir)

            # Restore pattern.json, tamper coverage.json by adding an uncovered goal
            p_path.write_text(original, encoding="utf-8")
            c_path = out_dir / "coverage.json"
            cov = json.loads(c_path.read_text("utf-8"))
            cov["goals"].append({**cov["goals"][0], "key": "G999"})
            c_path.write_text(json.dumps(cov), encoding="utf-8")
            with self.assertRaisesRegex(VerificationError, "VERIFY_COVERAGE"):
                verify_rule_dir(out_dir)


if __name__ == "__main__":
    unittest.main()
