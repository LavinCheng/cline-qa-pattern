"""Independent witnesses, including layouts that lie about their labels."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import klayout.db as db

from engine.compiler.verify import VerificationError, verify
from engine.patterns import write_gds


def make_rule(measure="spacing", **overrides):
    rule = dict(measure=measure, expr="A", inner=None, when=[], tiers=[],
                limitNm=10, op=">=", exceptInside=None)
    rule.update(overrides)
    return rule


def wire_pair(name, intent, gap=10, width=20, run=10, limit=10, marker="none", axis="X"):
    left = [0, 0, width, run]
    right = [width + gap, 0, 2 * width + gap, run]
    boxes = [["A", *left], ["A", *right]]
    if marker in ("left", "both"):
        boxes.append(["M", *left])
    if marker in ("right", "both"):
        boxes.append(["M", *right])
    if axis == "Y":
        boxes = [[layer, y, x, t, r] for layer, x, y, r, t in boxes]
    return dict(cell=name, boxes=boxes, axis=axis, marker=marker, targetNm=gap,
                intent=intent, widthNm=width, prlNm=run, limitNm=limit)


def pattern(*cases):
    return dict(gridNm=2, dbuNm=1, cases=list(cases),
                layerMap={name: [n, 0] for n, name in enumerate("ABCM", 1)})


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "pattern.gds"

    def check(self, rule, data):
        write_gds(data, self.path)
        return verify(rule, data, self.path)

    def test_conditions_tiers_and_exception(self):
        rule = make_rule(
            when=[dict(metric="width", op=">=", valueNm=20), dict(metric="prl", op=">", valueNm=8)],
            tiers=[dict(widthNm=26, limitNm=12), dict(widthNm=30, limitNm=16)],
            exceptInside="M",
        )
        data = pattern(
            wire_pair("width", "INACTIVE", gap=8, width=18),
            wire_pair("prl", "INACTIVE", gap=8, run=8),
            wire_pair("good", "GOOD"),
            wire_pair("left", "BAD", gap=8, marker="left"),
            wire_pair("right", "BAD", gap=8, marker="right", axis="Y"),
            wire_pair("both", "EXEMPT", gap=8, marker="both"),
            wire_pair("tier", "BAD", width=26, limit=12),
            wire_pair("tier2", "GOOD", gap=16, width=30, limit=16, axis="Y"),
        )
        result = self.check(rule, data)
        self.assertEqual([obs["intent"] for obs in result],
                         ["INACTIVE", "INACTIVE", "GOOD", "BAD", "BAD", "EXEMPT", "BAD", "GOOD"])
        self.assertEqual(result[-1], dict(cell="tier2", intent="GOOD", targetNm=16,
                                         limitNm=16, widthNm=30, prlNm=10, marker="none"))

    def test_derived_geometry_controls_spacing(self):
        # A and B individually have no gap. Subtracting C splits their
        # intersection into two wires, from which the gap must be measured.
        expr = dict(op="NOT", left=dict(op="AND", left="A", right="B"), right="C")
        rule = make_rule(expr=expr, op=">")
        case = wire_pair("cut", "BAD")
        case["boxes"] = [["A", 0, -4, 50, 12], ["B", -4, 0, 52, 10], ["C", 20, -2, 30, 10]]
        data = pattern(case)
        self.assertEqual(self.check(rule, data)[0]["targetNm"], 10)
        case["boxes"][-1][-1] = 8  # A notched polygon, not two rectangles.
        with self.assertRaisesRegex(VerificationError, "VERIFY_TOPOLOGY"):
            self.check(rule, data)

    def test_xor_union_and_empty_operand(self):
        expr = dict(op="XOR", left=dict(op="OR", left="A", right="B"), right="C")
        rule = make_rule("width", expr=expr)
        case = dict(cell="width", axis="Y", intent="GOOD", limitNm=10, targetNm=10,
                    boxes=[["A", 0, 0, 12, 6], ["B", 0, 4, 12, 14], ["C", 0, 10, 12, 14]])
        self.assertEqual(self.check(rule, pattern(case))[0]["targetNm"], 10)
        case["boxes"].pop()
        case["targetNm"] = 14
        self.assertEqual(self.check(rule, pattern(case))[0]["targetNm"], 14)

    def test_enclosure_uses_all_four_margins(self):
        rule = make_rule("enclosure", inner="B")
        case = dict(cell="enclosure", axis="X", intent="BAD", targetNm=6, limitNm=10,
                    boxes=[["A", 0, 0, 40, 40], ["B", 10, 12, 26, 34]])
        self.assertEqual(self.check(rule, pattern(case))[0]["marginsNm"], [10, 12, 14, 6])
        case["boxes"][1][-1] = 42
        with self.assertRaisesRegex(VerificationError, "VERIFY_TOPOLOGY"):
            self.check(rule, pattern(case))

    def test_invalid_metadata_cannot_override_measurements(self):
        for key, value in (("intent", "BAD"), ("widthNm", 22), ("prlNm", 8), ("limitNm", 9),
                           ("marker", "both"), ("targetNm", 12), ("axis", "Z")):
            with self.subTest(key=key), self.assertRaises(VerificationError):
                data = pattern(wire_pair("test", "GOOD"))
                data["cases"][0][key] = value
                self.check(make_rule(), data)

    def test_partial_marker_unequal_wires_and_off_grid(self):
        for box, error in ((["M", 0, 0, 8, 10], "VERIFY_PARTIAL_MARKER"),
                           (["A", 50, 0, 52, 10], "VERIFY_TOPOLOGY"),
                           (["A", 1, 0, 3, 4], "VERIFY_GRID")):
            case = wire_pair("bad", "GOOD")
            case["boxes"].append(box)
            with self.subTest(error=error), self.assertRaisesRegex(VerificationError, error):
                self.check(make_rule(exceptInside="M"), pattern(case))

    def test_corrupt_stream_or_unexpected_content(self):
        data = pattern(wire_pair("w", "GOOD"))
        for mutation in ("dbu", "cell", "layer", "top", "duplicate", "rotation", "missing"):
            with self.subTest(mutation=mutation), self.assertRaises(VerificationError):
                write_gds(data, self.path)
                layout = db.Layout()
                layout.read(str(self.path))
                top, cell = layout.top_cell(), layout.cell("w")
                idx = layout.layer(1, 0)
                if mutation == "dbu":
                    layout.dbu = 0.002
                elif mutation == "cell":
                    cell.name = "unexpected"
                elif mutation == "layer":
                    cell.shapes(layout.layer(20, 0)).insert(db.Box(0, 0, 2, 2))
                elif mutation == "top":
                    top.shapes(idx).insert(db.Box(0, 0, 2, 2))
                elif mutation == "duplicate":
                    cell.shapes(idx).insert(db.Box(0, 0, 20, 10))
                elif mutation == "rotation":
                    next(top.each_inst()).trans = db.Trans(1, False, 0, 0)
                elif mutation == "missing":
                    cell.shapes(idx).clear()
                layout.write(str(self.path))
                verify(make_rule(), data, self.path)
        self.path.write_bytes(b"invalid")
        with self.assertRaisesRegex(VerificationError, "VERIFY_FILE"):
            verify(make_rule(), data, self.path)
