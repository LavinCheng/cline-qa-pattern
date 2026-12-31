"""Tests compiling public open-source industrial PDK rulebooks (ASAP7, SKY130, GF180MCU)."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator

from engine.batch import compile_batch, verify_batch
from engine.compiler.complex_geom import (
    build_and_verify_asymmetric_enclosure,
    build_and_verify_eol_spacing,
    build_and_verify_min_area,
)

ROOT = Path(__file__).resolve().parents[1]


class OpenPdkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((ROOT / "schemas/manifest.schema.json").read_text("utf-8"))
        cls.manifest_validator = Draft202012Validator(schema)

    def test_compile_all_open_pdk_suites(self):
        expected = {
            "asap7-m1-m3.md": 9,
            "sky130-metal-via.md": 13,
            "gf180mcu-metal-via.md": 8,
        }
        for filename, rule_count in expected.items():
            with self.subTest(pdk=filename), TemporaryDirectory() as tmp:
                root = Path(tmp)
                work, out = root / "work", root / "out"
                work.mkdir()
                (work / "rules.md").write_bytes((ROOT / "examples/open-pdk" / filename).read_bytes())

                summary = compile_batch(work, out)
                self.assertEqual(summary["status"], "GENERATED")
                self.assertEqual((summary["total"], summary["compiled"], summary["review"]), (rule_count, rule_count, 0))
                job_dir = out / summary["job"]
                manifest = json.loads((job_dir / "manifest.json").read_text("utf-8"))
                self.manifest_validator.validate(manifest)
                verified = verify_batch(job_dir)
                self.assertEqual(verified["status"], "VERIFIED")
                self.assertEqual(verified["cases"], summary["cases"])

    def test_open_pdk_advanced_primitives(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # ASAP7 7nm: M1.A.1 min area 504 nm^2, tip-to-side 25 nm, tip-to-tip 27 nm & 31 nm
            build_and_verify_min_area("M1", 504, ">=", 1, root / "asap7_area.gds")
            build_and_verify_eol_spacing("M1", 20, 25, ">=", 1, "tip_to_side", root / "asap7_t2s.gds")
            build_and_verify_eol_spacing("M1", 24, 27, ">=", 1, "tip_to_tip", root / "asap7_t2t_27.gds")
            build_and_verify_eol_spacing("M1", 18, 31, ">=", 1, "tip_to_tip", root / "asap7_t2t_31.gds")
            # SKY130 130nm: via.4a 55 nm all sides + via.5a 85 nm two adjacent sides
            build_and_verify_asymmetric_enclosure("MET1", "VIA1", 150, 55, 85, 5, root / "sky130_via_enc.gds")
            # GF180MCU 180nm: M1.3 min area 0.1444 um^2 = 144400 nm^2
            build_and_verify_min_area("M1", 144400, ">=", 5, root / "gf180_area.gds")


if __name__ == "__main__":
    unittest.main()
