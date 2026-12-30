from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.compiler import CompileError, coverage, frontend, symbolic
from engine.compiler.verify import verify
from engine.patterns import write_gds


def compile_single(text):
    doc = frontend.parse_document(text)
    rule = doc["entries"][0]["rule"]
    targets = coverage.plan(rule, doc["gridNm"])
    ssp = symbolic.synthesize(rule)
    layers = {k: [i, 0] for i, k in enumerate(symbolic.aliases(rule), 1)}
    pattern = symbolic.realize(ssp, targets, layers, 1)
    return rule, targets, ssp, pattern


class SymbolicTests(unittest.TestCase):
    def test_nested_masks_roundtrip(self):
        source = (Path(__file__).parents[1] / "examples/batch/rules.md").read_text()
        rule, plan, ssp, pattern = compile_single(source)
        self.assertEqual(len(ssp["families"]), 5)
        self.assertEqual(len(pattern["cases"]), 170)  # 17 goals × five mask pivots × two axes
        with TemporaryDirectory() as root:
            path = Path(root) / "pattern.gds"
            write_gds(pattern, path)
            evidence = verify(rule, pattern, path)
        self.assertEqual({e["intent"] for e in evidence}, {"BAD", "GOOD", "EXEMPT", "INACTIVE"})
        for f in ssp["families"]:
            for axis in ("X", "Y"):
                hits = [g for c in pattern["cases"] if c["pivot"] == f["pivot"] and
                        c["axis"] == axis for g in c["goals"]]
                self.assertCountEqual(hits, [g["key"] for g in plan["goals"]])

    def test_subtraction_can_create_a_gap_in_continuous_material(self):
        rule, plan, ssp, pattern = compile_single("R: spacing((A AND B) NOT C) >= 80 nm")
        case = next(c for c in pattern["cases"] if c["pivot"] == "C" and c["intent"] == "BAD")
        a, b, cut = case["boxes"]
        self.assertEqual(a[1:], b[1:])
        self.assertEqual(cut[3] - cut[1], 79)
        self.assertEqual(cut[2::2], a[2::2])

    def test_redundant_masks_and_budget_surface_for_review(self):
        for expr, code in [("A NOT A", "REDUNDANT_MASK"), ("A OR (A AND B)", "REDUNDANT_MASK"),
                           (" OR ".join("ABCDEFGHI"), "MASK_BUDGET")]:
            with self.assertRaisesRegex(CompileError, code):
                compile_single(f"R: width({expr}) >= 20 nm")

    def test_each_operator_reconstructs_from_physical_layers(self):
        with TemporaryDirectory() as root:
            for op in ["AND", "OR", "NOT", "XOR"]:
                for metric in ["width", "spacing"]:
                    with self.subTest(op=op, metric=metric):
                        rule, _, _, pattern = compile_single(f"R: {metric}(A {op} B) > 12 nm")
                        path = Path(root) / "pattern.gds"
                        write_gds(pattern, path)
                        self.assertEqual(len(verify(rule, pattern, path)), 12)
