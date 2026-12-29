import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import klayout.db as db
from engine.patterns import generate, parse, plan, RuleError


class PatternTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.out = self.work / "out"
        self.md = self.work / "rules.md"
        self.md.write_bytes((Path(__file__).resolve().parents[1] / "examples/rules.md").read_bytes())

    def test_batch_roundtrip(self):
        result = generate(self.work, self.out)
        self.assertEqual((result["rules"],result["good"],result["bad"]),(5,20,10))
        root = self.out / result["job"]
        self.assertEqual({f.name for f in root.iterdir()}, {"rule.json","pattern.json","pattern.gds"})
        doc = json.loads((root/"rule.json").read_text())
        patterns = json.loads((root/"pattern.json").read_text())
        self.assertEqual(patterns,plan(doc))
        self.assertEqual([r["sourceLine"] for r in doc["rules"]],list(range(6,11)))
        self.assertEqual([r["firstGoodNm"] for r in doc["rules"]],[12,11,10,14,5])
        layout = db.Layout()
        layout.read(str(root/"pattern.gds"))
        self.assertAlmostEqual(layout.dbu,0.001)
        self.assertEqual(layout.cells(),31)
        self.assertEqual(layout.top_cell().name,"QA_TOP")
        self.assertEqual({i.cell.name for i in layout.top_cell().each_inst()},
                         {c["cell"] for c in patterns["cases"]})
        for c in patterns["cases"]:
            cell = layout.cell(c["cell"])
            actual = []
            for alias, layer in patterns["layerMap"].items():
                for shape in cell.shapes(layout.layer(*layer)).each():
                    b = shape.bbox()
                    actual.append([alias,b.left,b.bottom,b.right,b.top])
            self.assertEqual(sorted(actual),sorted(c["boxes"]),c["cell"])
            target = c["targetNm"]
            self.assertEqual(c["intent"],"GOOD" if target >= [12,11,10,14,5][int(c["ruleId"][1:])-1] else "BAD")

    def test_derived_dimensions_on_both_axes(self):
        # Evaluate the constructed region only. No rule deck or check commands.
        data = parse("X1: The minimum spacing between regions of (A AND B) NOT C shall be 10 nm.\nX2: width((A ∩ B) − C) >= 12 nm")
        for case in plan(data)["cases"]:
            regions = {name:db.Region() for name in "ABC"}
            for name,*coords in case["boxes"]:
                regions[name].insert(db.Box(*coords))
            boxes = [p.bbox() for p in ((regions["A"] & regions["B"]) - regions["C"]).each()]
            spans = sorted((b.left,b.right) if case["axis"]=="X" else (b.bottom,b.top) for b in boxes)
            self.assertEqual(len(spans),2 if case["ruleId"]=="X1" else 1)
            measured = spans[1][0]-spans[0][1] if len(spans)==2 else spans[0][1]-spans[0][0]
            self.assertEqual(measured,case["targetNm"])

    def test_grid_and_strict_boundary(self):
        doc = parse("Grid: 4 nm\n- W1: width(A) > 12 nm\n- S1: B 最小间距 ≥ 0.010 um")
        self.assertEqual([r["firstGoodNm"] for r in doc["rules"]],[16,12])
        for c in plan(doc)["cases"]:
            self.assertTrue(all(n%4==0 for _,*box in c["boxes"] for n in box))

    def test_stop_without_partial_batch(self):
        for row in ("### A 最小间距为 12 nm", "A"*1025, "A 最小宽度 ≥ 10 nm when connected", "A 最小间距 ≥ 10",
                    "X: A 最小宽度 ≥ 4 nm", "A 最小间距 ≥ 1 nm", "A 最小间距 >= 1.2 nm",
                    "A 最小间距 <= 7 nm", "A 宽度 = 12 nm", "A 对 A 的最小包围距离 ≥ 5 nm"):
            self.md.write_text("X: A 最小宽度 ≥ 10 nm\n"+row)
            with self.assertRaises(RuleError) as caught:
                generate(self.work,self.out)
            self.assertEqual(caught.exception.line,2)
            self.assertFalse(self.out.exists())

    def test_clean_up_on_writer_failure(self):
        with patch("engine.patterns.write_gds",side_effect=OSError):
            with self.assertRaises(OSError):
                generate(self.work,self.out)
        self.assertEqual(list(self.out.iterdir()),[])

    def test_no_symlink(self):
        self.md.rename(self.work/"other")
        self.md.symlink_to(self.work/"other")
        with self.assertRaises(RuleError):
            generate(self.work,self.out)

    def test_max_batch(self):
        self.md.write_text("\n".join(f"R{i}: (A AND B) NOT C 最小间距 ≥ 10000 nm" for i in range(200)))
        first = generate(self.work,self.out)
        self.assertEqual(first["good"]+first["bad"],1200)
        self.assertLess((self.out/first["job"]/"pattern.json").stat().st_size,3_000_000)
        self.md.write_text(self.md.read_text()+"\nR201: A 最小宽度 ≥ 2 nm")
        with self.assertRaises(RuleError):
            generate(self.work,self.out)
