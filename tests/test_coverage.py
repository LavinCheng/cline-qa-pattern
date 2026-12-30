import unittest

from engine.compiler import CompileError
from engine.compiler.coverage import first_on_grid, plan


def spacing():
    return dict(measure="spacing", expr="W", inner=None, op=">=", limitNm=80,
                when=[dict(metric="width", op=">=", valueNm=100),
                      dict(metric="prl", op=">", valueNm=200)],
                tiers=[dict(widthNm=300, limitNm=120)], exceptInside="MARK")


class CoverageTests(unittest.TestCase):
    def test_rounding_is_exact(self):
        for grid in (1, 2, 5, 7, 13):
            for value in range(1, 350):
                for op in (">", ">="):
                    first = first_on_grid(value, op, grid)
                    self.assertEqual(first % grid, 0)
                    self.assertLess(first - grid, value + (op == ">"))
                    self.assertGreaterEqual(first, value + (op == ">"))

    def test_all_controls_flip_one_variable(self):
        coverage = plan(spacing(), 5)
        by_id = {g["key"]: g for g in coverage["goals"]}
        self.assertEqual(len(by_id), 17)
        self.assertEqual(len(coverage["controls"]), 10)
        keys = ["widthNm", "prlNm", "targetNm", "marker"]
        for control in coverage["controls"]:
            a, b = [by_id[control[k]] for k in ("a", "b")]
            self.assertNotEqual(a["intent"], b["intent"])
            self.assertEqual(sum(a[k] != b[k] for k in keys), 1)
            if control["kind"] == "tier":
                self.assertEqual([a["widthNm"], b["widthNm"], a["targetNm"]], [295, 300, 80])
            if control["kind"] == "prl":
                self.assertEqual((a["prlNm"], b["prlNm"]), (200, 205))

    def test_falling_tier(self):
        rule = spacing()
        rule["tiers"][0]["limitNm"] = 25
        a, b = plan(rule, 5)["goals"][-2:]
        self.assertEqual((a["intent"], b["intent"], b["targetNm"]), ("BAD", "GOOD", 25))

    def test_never_relax_or_silently_skip(self):
        for change, code in [
            (dict(limitNm=3), "NO_POSITIVE_BAD"),
            (dict(tiers=[dict(widthNm=97, limitNm=100)]), "UNREACHABLE_BAND"),
            (dict(tiers=[dict(widthNm=300, limitNm=78)]), "INDISTINGUISHABLE_TIER"),
        ]:
            with self.assertRaisesRegex(CompileError, code):
                plan({**spacing(), **change}, 5)


if __name__ == "__main__":
    unittest.main()
