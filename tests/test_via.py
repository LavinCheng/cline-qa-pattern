"""Single-rule regression corpus, independent of model subscription."""
import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import klayout.db as db

from engine import via, patterns

SOURCE = (Path(__file__).resolve().parents[1] / "examples/vn3/rules.md").read_text()
BINDINGS = dict(base1="E6", baseN="E3", end="E1", adjacent="E4", exception="E5", advice="E2")


class ViaTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.out = self.work/"out"
        self.source = self.work/"rules.md"
        self.source.write_text(SOURCE)

    def test_all_but_one_role_permutation_rejected(self):
        accepted = []
        for values in itertools.permutations(BINDINGS.values()):
            binding = dict(zip(BINDINGS,values))
            try:
                patterns.parse(SOURCE,binding)
            except patterns.RuleError as error:
                self.assertEqual(error.code,"VIA_ROLE_CONFLICT")
            else:
                accepted.append(binding)
        self.assertEqual(accepted,[BINDINGS])

    def test_evidence_not_position(self):
        swap = SOURCE.replace("E1.","TEMP.").replace("E2.","E1.").replace("TEMP.","E2.")
        lines=swap.splitlines()
        doc=patterns.parse("\n".join(lines[:3]+lines[3:][::-1]),dict(BINDINGS,end="E2",advice="E1"))
        self.assertEqual(doc["rules"][0]["clauses"]["end"]["sourceLine"],9)
        with self.assertRaises(patterns.RuleError):
            patterns.parse(swap,BINDINGS)

    def test_missing_qualifier_and_extra_condition_block_whole_job(self):
        for text in (SOURCE.replace("小于 340","不大于 340"), SOURCE.replace("仅作推荐","强制"),
                     SOURCE.replace("至少 60","至少 65"),SOURCE+"- E7. New exception",
                     SOURCE.replace("E6.", "E1."),SOURCE.replace("Grid: 5","Grid: 10"),
                     "\n".join(t for t in SOURCE.splitlines() if not t.startswith("- E5."))):
            self.source.write_text(text)
            with self.assertRaises(patterns.RuleError):
                patterns.generate(self.work,self.out)
            self.assertFalse(self.out.exists())

    def test_actual_gds_and_boundaries(self):
        result=patterns.generate(self.work,self.out,BINDINGS)
        job=self.out/result["job"]
        data=json.loads((job/"pattern.json").read_text())
        layout=db.Layout()
        layout.read(str(job/"pattern.gds"))
        self.assertEqual(layout.cells(),281)
        self.assertEqual(result["good"],140)
        self.assertEqual(result["bad"],140)
        self.assertEqual(data["coverage"]["verifiedCells"],280)
        self.assertFalse(data["coverage"]["isolatedEnd"])
        cells={c["cell"]:c for c in data["cases"]}
        self.assertEqual(len(cells),280)
        for level,axis in itertools.product(range(1,6),"XY"):
            def case(group,intent="BAD"):
                return cells[f"V{level}_{group}_{axis}_{intent}"]
            self.assertEqual(case("BASE")["targetNm"],-5 if level==1 else 5)
            self.assertEqual(case("BASE","GOOD")["targetNm"],0 if level==1 else 10)
            self.assertEqual(case("T275")["observed"]["causes"],["adjacent"])
            for k in ("T280","T285","WIDTH"):
                self.assertEqual(case(k)["observed"]["causes"],["adjacent","end"])
            self.assertEqual(case("WIDTH","GOOD")["observed"]["widthNm"],340)
            self.assertEqual(case("TRIGGER","GOOD")["observed"]["triggerSides"],[])
            self.assertEqual(case("TRIGGER")["observed"]["requiredSides"],[0,2])
            self.assertEqual(case("CORNER")["observed"]["requiredSides"],[1,3])
            self.assertFalse(case("ADVICE","GOOD")["observed"]["meetsAdvice"])

    def test_bad_writer_cannot_publish(self):
        original=patterns.write_gds
        def buggy(plan,path):
            plan["cases"][1]["boxes"][0][1]+=5
            original(plan,path)
        with patch.object(patterns,"write_gds",buggy), self.assertRaisesRegex(patterns.RuleError,"VIA_GEOMETRY"):
            patterns.generate(self.work,self.out)
        self.assertEqual(list(self.out.iterdir()),[])

    def test_mutated_exception_cannot_publish(self):
        classify=via.classify
        def buggy(*args):
            result=classify(*args)
            if result["shortBranch"]:
                result["causes"]=[]
            return result
        with patch.object(via,"classify",buggy), self.assertRaisesRegex(patterns.RuleError,"VIA_GEOMETRY"):
            patterns.generate(self.work,self.out)
        self.assertEqual(list(self.out.iterdir()),[])
