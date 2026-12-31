"""End-to-end tests for batch compilation, partial isolation, CLI and offline verification."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator
import klayout.db as db

from engine.batch import MAX_SUMMARY_REVIEWS, compile_batch, verify_batch
from engine.compiler.frontend import DocumentError
from engine.compiler.verify import VerificationError

ROOT = Path(__file__).resolve().parents[1]


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((ROOT / "schemas/manifest.schema.json").read_text("utf-8"))
        Draft202012Validator.check_schema(schema)
        cls.manifest_validator = Draft202012Validator(schema)
        cls.contract_validators = {
            name: Draft202012Validator(json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text("utf-8")))
            for name in ("rule", "coverage", "ssp", "pattern")
        }

    def test_compile_batch_example_and_verify_all_contracts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_bytes((ROOT / "examples/batch/rules.md").read_bytes())

            summary = compile_batch(work, out)
            self.assertEqual(summary["status"], "GENERATED")
            self.assertEqual(summary["profile"], "batch")
            self.assertEqual((summary["total"], summary["compiled"], summary["review"]), (3, 3, 0))
            self.assertEqual(summary["cases"], 194)
            self.assertEqual(summary["reviews"], [])
            self.assertFalse(summary["reviewsTruncated"])

            job_dir = out / summary["job"]
            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["status"], "GENERATED")
            self.manifest_validator.validate(manifest)

            for entry in manifest["rules"]:
                rule_dir = job_dir / entry["dir"]
                for name, validator in self.contract_validators.items():
                    validator.validate(json.loads((rule_dir / f"{name}.json").read_text("utf-8")))

            verified = verify_batch(job_dir)
            self.assertEqual(verified["status"], "VERIFIED")
            self.assertEqual(verified["cases"], 194)

    def test_compile_complex_suite_example(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_bytes((ROOT / "examples/batch/complex-rules.md").read_bytes())

            summary = compile_batch(work, out)
            self.assertEqual(summary["status"], "GENERATED")
            self.assertEqual((summary["total"], summary["compiled"], summary["review"]), (11, 11, 0))
            self.assertGreater(summary["cases"], 500)
            self.assertGreater(summary["exempt"], 0)
            self.assertGreater(summary["inactive"], 0)

            job_dir = out / summary["job"]
            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            self.manifest_validator.validate(manifest)
            verified = verify_batch(job_dir)
            self.assertEqual(verified["status"], "VERIFIED")
            self.assertEqual(verified["cases"], summary["cases"])

    def test_partial_batch_isolates_parse_and_compile_errors(self):
        source = """# Mixed batch
Grid: 5 nm
- OK1: width(A) >= 15 nm
- BadUnit: density(A) > 2%
- BadMetric: area(A) >= 10 nm
- Redundant: width(A NOT A) >= 20 nm
- TooSmall: width(B) >= 5 nm
- OK2: spacing(A AND B) >= 25 nm
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text(source, encoding="utf-8")

            summary = compile_batch(work, out)
            self.assertEqual(summary["status"], "PARTIAL")
            self.assertEqual((summary["total"], summary["compiled"], summary["review"]), (6, 2, 4))
            self.assertEqual(
                [(r["id"], r["error"]) for r in summary["reviews"]],
                [
                    ("BadUnit", "NEED_LIMIT"),
                    ("BadMetric", "UNSUPPORTED"),
                    ("Redundant", "REDUNDANT_MASK"),
                    ("TooSmall", "NO_POSITIVE_BAD"),
                ],
            )

            job_dir = out / summary["job"]
            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            self.manifest_validator.validate(manifest)
            self.assertEqual(verify_batch(job_dir)["batchStatus"], "PARTIAL")

    def test_all_rules_needing_review_publishes_manifest_without_gds(self):
        source = """Grid: 5 nm
- R1: width(A NOT A) >= 20 nm
- R2: width(B) >= 5 nm
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text(source, encoding="utf-8")

            summary = compile_batch(work, out)
            self.assertEqual(summary["status"], "NEEDS_REVIEW")
            self.assertEqual((summary["total"], summary["compiled"], summary["review"], summary["cases"]), (2, 0, 2, 0))
            job_dir = out / summary["job"]
            self.assertFalse((job_dir / "pattern.gds").exists())
            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            self.manifest_validator.validate(manifest)
            self.assertEqual(verify_batch(job_dir)["batchStatus"], "NEEDS_REVIEW")

    def test_reviews_summary_caps_at_limit_while_manifest_keeps_all(self):
        lines = ["Grid: 5 nm"] + [f"- R{i}: width(A) >= 5 nm" for i in range(MAX_SUMMARY_REVIEWS + 12)]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

            summary = compile_batch(work, out)
            self.assertEqual(len(summary["reviews"]), MAX_SUMMARY_REVIEWS)
            self.assertTrue(summary["reviewsTruncated"])
            manifest = json.loads((out / summary["job"] / "manifest.json").read_text("utf-8"))
            self.assertEqual(len(manifest["rules"]), MAX_SUMMARY_REVIEWS + 12)

    def test_global_errors_and_symlink_publish_nothing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            secret = root / "secret.md"
            secret.write_text("- R1: width(A) >= 10 nm\n", encoding="utf-8")
            (work / "rules.md").symlink_to(secret)
            with self.assertRaisesRegex(DocumentError, "BAD_FILE"):
                compile_batch(work, out)
            self.assertFalse(out.exists())

            (work / "rules.md").unlink()
            (work / "rules.md").write_text("Layer A = B\nLayer B = A\n- R1: width(A) >= 10 nm\n", encoding="utf-8")
            with self.assertRaisesRegex(DocumentError, "LAYER_CYCLE"):
                compile_batch(work, out)
            self.assertFalse(out.exists())

    def test_verify_batch_detects_tampered_combined_gds_and_summary(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text("Grid: 5 nm\n- R1: width(A) >= 15 nm\n", encoding="utf-8")
            summary = compile_batch(work, out)
            job_dir = out / summary["job"]

            # Tamper combined GDS
            gds_path = job_dir / "pattern.gds"
            original_gds = gds_path.read_bytes()
            layout = db.Layout()
            layout.read(str(gds_path))
            layout.top_cell().shapes(layout.layer(1, 0)).insert(db.Box(0, 0, 5, 5))
            layout.write(str(gds_path))
            with self.assertRaisesRegex(VerificationError, "VERIFY_TOP"):
                verify_batch(job_dir)
            gds_path.write_bytes(original_gds)

            # Tamper manifest summary count
            manifest_path = job_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text("utf-8"))
            manifest["summary"]["good"] += 1
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(VerificationError, "VERIFY_SUMMARY"):
                verify_batch(job_dir)

    def test_cli_isolated_mode_compile_and_verify(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_bytes((ROOT / "examples/batch/rules.md").read_bytes())

            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "engine/batch.py")],
                cwd=work,
                env={"QA_OUTPUT_DIR": str(out)},
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "GENERATED")
            self.assertNotIn("ACTIVE_WIRE", proc.stdout)
            self.assertNotIn(str(work), proc.stdout)

            check = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "engine/batch.py"), "--verify", str(out / payload["job"])],
                cwd=work,
                env={},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(check.stdout)["status"], "VERIFIED")

            for flag, expected_key in (("--capabilities", "dialect"), ("--sdk", "sdkVersion"), ("--analyze", "summary")):
                res = subprocess.run(
                    [sys.executable, "-I", "-B", str(ROOT / "engine/batch.py"), flag],
                    cwd=work,
                    env={},
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertIn(expected_key, json.loads(res.stdout))

            (work / "rules.md").write_text(
                "Grid: 5 nm\n- Bad: spacing(A OR (A AND B)) >= 20 nm\n  except both inside M\n",
                encoding="utf-8",
            )
            diag = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "engine/batch.py"), "--diagnose"],
                cwd=work,
                env={},
                capture_output=True,
                text=True,
                check=True,
            )
            diag_payload = json.loads(diag.stdout)
            self.assertEqual(diag_payload["status"], "DIAGNOSED")
            self.assertEqual(diag_payload["failures"][0]["error"], "REDUNDANT_MASK")
            self.assertIsNone(diag_payload["failures"][0]["minimizedRule"]["exceptInside"])

    def test_custom_source_filename_and_traversal_rejection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "asap7.md").write_bytes((ROOT / "examples/open-pdk/asap7-m1-m3.md").read_bytes())

            summary = compile_batch(work, out, source_name="asap7.md")
            self.assertEqual(summary["status"], "GENERATED")
            manifest = json.loads((out / summary["job"] / "manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["source"], "asap7.md")
            self.manifest_validator.validate(manifest)
            self.assertEqual(verify_batch(out / summary["job"])["status"], "VERIFIED")

            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "engine/batch.py"), "--source", "asap7.md"],
                cwd=work,
                env={"QA_OUTPUT_DIR": str(out)},
                capture_output=True,
                text=True,
                check=True,
            )
            cli_payload = json.loads(proc.stdout)
            self.assertEqual(cli_payload["status"], "GENERATED")
            cli_manifest = json.loads((out / cli_payload["job"] / "manifest.json").read_text("utf-8"))
            self.assertEqual(cli_manifest["source"], "asap7.md")

            for bad_name in ("../evil.md", "sub/a.md", "rules.txt", "a..b.md"):
                with self.subTest(bad_name=bad_name), self.assertRaisesRegex(DocumentError, "BAD_FILE"):
                    compile_batch(work, out, source_name=bad_name)

    def test_off_grid_multi_tier_and_2d_grid_batch(self):
        lines = [
            "# Stress batch",
            "Grid: 7 nm",
            "Layer D1 = (A AND B) NOT C",
            "Layer D2 = (D1 OR F) XOR G",
            "- Tiered: spacing(D2) > 23 nm",
            "  when width >= 50 nm and prl > 100 nm",
            "  tier width >= 120 nm : 44 nm",
            "  tier width >= 200 nm : 30 nm",
            "  except both inside WAIVE",
        ]
        for i in range(1, 25):
            if i % 3 == 0:
                lines.append(f"- E{i}: enclosure(M{i}, V{i}) >= {10 + i} nm")
            elif i % 3 == 1:
                lines.append(f"- W{i}: width(D1) >= {14 + i} nm")
            else:
                lines.append(f"- S{i}: spacing(A OR B) > {14 + i} nm")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            work, out = root / "work", root / "out"
            work.mkdir()
            (work / "rules.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

            summary = compile_batch(work, out)
            self.assertEqual(summary["status"], "GENERATED")
            self.assertEqual((summary["total"], summary["compiled"], summary["review"]), (25, 25, 0))
            job_dir = out / summary["job"]
            manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
            self.manifest_validator.validate(manifest)
            # 25 rules tile onto a 5x5 2D grid with multiple distinct X and Y coordinates.
            xs = {p["x"] for p in manifest["placements"]}
            ys = {p["y"] for p in manifest["placements"]}
            self.assertGreater(len(xs), 1)
            self.assertGreater(len(ys), 1)
            verified = verify_batch(job_dir)
            self.assertEqual(verified["status"], "VERIFIED")
            self.assertEqual(verified["cases"], summary["cases"])


if __name__ == "__main__":
    unittest.main()
