"""Tests for batch GDS combining, layer remapping and independent combined readback."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import klayout.db as db

from engine.compiler import frontend
from engine.compiler.combine import combine_batch, verify_combined
from engine.compiler.pipeline import compile_rule
from engine.compiler.verify import VerificationError

ROOT = Path(__file__).resolve().parents[1]


class CombineTests(unittest.TestCase):
    def _compile_source(self, source: str, root: Path) -> list[Path]:
        raw = source.encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        doc = frontend.parse_document(source)
        dirs = []
        for ordinal, entry in enumerate(doc["entries"], 1):
            rule_dir = root / f"{ordinal:04}_{entry['id']}"
            compile_rule(entry, sha, doc["gridNm"], ordinal, rule_dir)
            dirs.append(rule_dir)
        return dirs

    def test_combine_and_verify_batch_example(self):
        source = (ROOT / "examples/batch/rules.md").read_text("utf-8")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rule_dirs = self._compile_source(source, root / "rules")
            combined_gds = root / "pattern.gds"
            result = combine_batch(rule_dirs, combined_gds)

            # All physical layers from the 3 rules are unified cleanly without collision.
            self.assertEqual(
                sorted(result["layerMap"].keys()),
                ["AUX", "BLOCK", "CUT", "DRAW", "METAL", "SELECT", "VIA", "WAIVER"],
            )
            self.assertEqual(len(result["placements"]), 3)
            self.assertEqual(result["totalCases"], 170 + 18 + 6)

            verified = verify_combined(rule_dirs, result["layerMap"], combined_gds)
            self.assertEqual(verified, {"rules": 3, "cases": 194})

    def test_remaps_conflicting_local_layer_numbers(self):
        source = """Grid: 5 nm
- R1: width(A) >= 15 nm
- R2: width(B) >= 20 nm
- R3: spacing(A AND B) >= 25 nm
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Each rule compiled independently puts its first layer on [1, 0].
            rule_dirs = self._compile_source(source, root / "rules")
            combined_gds = root / "pattern.gds"
            result = combine_batch(rule_dirs, combined_gds)
            self.assertEqual(result["layerMap"], {"A": [1, 0], "B": [2, 0]})
            verified = verify_combined(rule_dirs, result["layerMap"], combined_gds)
            self.assertEqual(verified["rules"], 3)

    def test_mutations_in_combined_gds_are_rejected(self):
        source = """Grid: 5 nm
- R1: width(A) >= 15 nm
- R2: spacing(B) >= 20 nm
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rule_dirs = self._compile_source(source, root / "rules")
            combined_gds = root / "pattern.gds"
            result = combine_batch(rule_dirs, combined_gds)
            layer_map = result["layerMap"]

            for mutation, code in [
                ("overlap", "VERIFY_OVERLAP"),
                ("rotate_wrapper", "VERIFY_INSTANCE"),
                ("duplicate_wrapper", "VERIFY_INSTANCE"),
                ("stray_shape_on_top", "VERIFY_TOP"),
                ("stray_layer", "VERIFY_LAYER"),
                ("corrupt_box", "VERIFY_BOX"),
                ("drop_wrapper", "VERIFY_TOP"),
            ]:
                with self.subTest(mutation=mutation):
                    mutated = root / f"{mutation}.gds"
                    layout = db.Layout()
                    layout.read(str(combined_gds))
                    top = layout.top_cell()
                    if mutation == "overlap":
                        insts = list(top.each_inst())
                        insts[1].trans = insts[0].trans
                    elif mutation == "rotate_wrapper":
                        inst = next(top.each_inst())
                        inst.trans = db.Trans(1, False, inst.trans.disp.x, inst.trans.disp.y)
                    elif mutation == "duplicate_wrapper":
                        inst = next(top.each_inst())
                        top.insert(db.CellInstArray(inst.cell_index, db.Trans(50000, 0)))
                    elif mutation == "stray_shape_on_top":
                        top.shapes(layout.layer(1, 0)).insert(db.Box(0, 0, 5, 5))
                    elif mutation == "stray_layer":
                        cell = layout.cell("Q0001_0001_X_BAD")
                        cell.shapes(layout.layer(99, 0)).insert(db.Box(0, 0, 5, 5))
                    elif mutation == "corrupt_box":
                        cell = layout.cell("Q0001_0001_X_BAD")
                        idx = layout.layer(1, 0)
                        cell.shapes(idx).clear()
                        cell.shapes(idx).insert(db.Box(0, 0, 15, 30))
                    elif mutation == "drop_wrapper":
                        next(top.each_inst()).delete()
                    layout.write(str(mutated))
                    with self.assertRaisesRegex(VerificationError, code):
                        verify_combined(rule_dirs, layer_map, mutated)


if __name__ == "__main__":
    unittest.main()
