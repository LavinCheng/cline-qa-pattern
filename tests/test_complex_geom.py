"""Tests for complex geometry, whole-shape selection, tri-logic, R02, 9-layer and industrial primitives."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import klayout.db as db

from engine.compiler.complex_geom import (
    TRI_FALSE,
    TRI_TRUE,
    TRI_UNKNOWN,
    build_and_verify_asymmetric_enclosure,
    build_and_verify_eol_spacing,
    build_and_verify_min_area,
    build_boolean_r02_suite,
    build_nine_layer_suite,
    classify_tri,
    eval_region,
    tri_and,
    tri_not,
    tri_or,
    verify_boolean_r02_suite,
    verify_nine_layer_suite,
)
from engine.compiler.verify import VerificationError


class ComplexGeomTests(unittest.TestCase):
    def test_clipping_differs_from_whole_shape_selection(self):
        # A has a 100x20 bar; B overlaps only [20, 40].
        a = db.Region(db.Box(0, 0, 100, 20))
        b = db.Region(db.Box(20, 0, 40, 20))
        clipped = eval_region({"op": "AND", "left": "A", "right": "B"}, {"A": a, "B": b})
        selected = eval_region({"op": "SELECT_INTERACTING", "left": "A", "right": "B"}, {"A": a, "B": b})
        self.assertEqual(clipped.bbox().width(), 20)
        self.assertEqual(selected.bbox().width(), 100)

        inside_empty = eval_region({"op": "SELECT_INSIDE", "left": "A", "right": "B"}, {"A": a, "B": b})
        self.assertTrue(inside_empty.is_empty())

    def test_three_valued_logic_never_coerces_unknown_to_good(self):
        self.assertEqual(tri_and(TRI_TRUE, TRI_UNKNOWN), TRI_UNKNOWN)
        self.assertEqual(tri_and(TRI_FALSE, TRI_UNKNOWN), TRI_FALSE)
        self.assertEqual(tri_or(TRI_TRUE, TRI_UNKNOWN), TRI_TRUE)
        self.assertEqual(tri_or(TRI_FALSE, TRI_UNKNOWN), TRI_UNKNOWN)
        self.assertEqual(tri_not(TRI_UNKNOWN), TRI_UNKNOWN)
        self.assertEqual(classify_tri(TRI_UNKNOWN, TRI_FALSE, True), "INCONCLUSIVE")
        self.assertEqual(classify_tri(TRI_TRUE, TRI_UNKNOWN, False), "INCONCLUSIVE")
        self.assertEqual(classify_tri(TRI_TRUE, TRI_TRUE, False), "EXEMPT")
        self.assertEqual(classify_tri(TRI_FALSE, TRI_FALSE, False), "INACTIVE")

    def test_boolean_r02_suite_split_hole_masked_and_touch(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "r02.gds"
            plan = build_boolean_r02_suite(path)
            self.assertEqual(len(plan["cases"]), 13)
            evidence = verify_boolean_r02_suite(plan, path)
            by_cell = {e["cell"]: e for e in evidence}
            self.assertEqual(by_cell["R02_MASKED"]["components"], 0)
            self.assertEqual(by_cell["R02_SPLIT"]["components"], 2)
            self.assertEqual(by_cell["R02_SPLIT"]["intent"], "BAD")
            self.assertEqual(by_cell["R02_HOLE_BAD"]["holes"], 1)
            self.assertEqual(by_cell["R02_HOLE_BAD"]["intent"], "BAD")
            self.assertEqual(by_cell["R02_HOLE_GOOD"]["holes"], 1)
            self.assertEqual(by_cell["R02_HOLE_GOOD"]["intent"], "GOOD")
            self.assertEqual(by_cell["R02_P_EDGE_TOUCH"]["intent"], "INACTIVE")
            self.assertEqual(by_cell["R02_P_POINT_TOUCH"]["intent"], "INACTIVE")
            self.assertEqual(by_cell["R02_PARTIAL"]["intent"], "BAD")
            self.assertEqual(by_cell["R02_EXEMPT"]["intent"], "EXEMPT")

            # Tampered intent must be rejected by independent readback.
            plan["cases"][0]["intent"] = "GOOD"
            with self.assertRaisesRegex(VerificationError, "VERIFY_INTENT"):
                verify_boolean_r02_suite(plan, path)

    def test_nine_layer_multi_assertion_scoped_exception_suite(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "nine.gds"
            plan = build_nine_layer_suite(path)
            self.assertEqual(len(plan["cases"]), 18)
            evidence = verify_nine_layer_suite(plan, path)
            by_cell = {e["cell"]: e for e in evidence}
            # Critical exception-scope check: stub=145 exempts spacing, NOT L9 gap_keepout.
            self.assertEqual(by_cell["N9_SCOPE_LEAK"]["spacing"], "EXEMPT")
            self.assertEqual(by_cell["N9_SCOPE_LEAK"]["gap_keepout"], "BAD")
            self.assertEqual(by_cell["N9_SCOPE_LEAK"]["overall"], "BAD")
            # same_net also exempts spacing ONLY.
            self.assertEqual(by_cell["N9_SAME_NET_L9"]["spacing"], "EXEMPT")
            self.assertEqual(by_cell["N9_SAME_NET_L9"]["gap_keepout"], "BAD")
            # Unknown net stays INCONCLUSIVE.
            self.assertEqual(by_cell["N9_UNKNOWN_NET"]["overall"], "INCONCLUSIVE")
            # Tier switch flips GOOD -> BAD at W=195 -> 200 with common gap 90.
            self.assertEqual(by_cell["N9_TIER_LOW"]["overall"], "GOOD")
            self.assertEqual(by_cell["N9_TIER_HIGH"]["overall"], "BAD")

    def test_industrial_primitives_min_area_eol_and_asymmetric_enclosure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            area = build_and_verify_min_area("M1", 504, ">=", 1, root / "area.gds")
            self.assertEqual([c["intent"] for c in area["cases"]], ["BAD", "GOOD", "GOOD"])

            t2t = build_and_verify_eol_spacing("M1", 20, 27, ">=", 1, "tip_to_tip", root / "t2t.gds")
            self.assertEqual([c["gapNm"] for c in t2t["cases"]], [26, 27, 28])

            t2s = build_and_verify_eol_spacing("M1", 20, 25, ">=", 1, "tip_to_side", root / "t2s.gds")
            self.assertEqual([c["gapNm"] for c in t2s["cases"]], [24, 25, 26])

            enc = build_and_verify_asymmetric_enclosure("MET1", "VIA1", 150, 55, 85, 5, root / "enc.gds")
            self.assertEqual([c["intent"] for c in enc["cases"]], ["GOOD", "BAD", "BAD", "BAD"])


if __name__ == "__main__":
    unittest.main()
