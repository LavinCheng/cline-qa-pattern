"""Regression cases for document segmentation, expansion and rejection."""
import json
from pathlib import Path
import unittest

from engine.compiler.frontend import DocumentError, parse_document


class FrontendTests(unittest.TestCase):
    def test_legacy_table(self):
        source = (Path(__file__).resolve().parents[1] / "examples/rules.md").read_text()
        doc = parse_document(source)
        self.assertEqual(doc, json.loads(json.dumps(doc)))
        self.assertEqual(doc["gridNm"], 1)
        self.assertEqual([e["sourceLine"] for e in doc["entries"]], list(range(6, 11)))
        self.assertEqual([e["id"] for e in doc["entries"]], [f"R0{i}" for i in range(1, 6)])
        rules = [e["rule"] for e in doc["entries"]]
        self.assertEqual([r["measure"] for r in rules], ["width", "spacing", "spacing", "width", "enclosure"])
        self.assertEqual([r["limitNm"] for r in rules], [12, 10, 10, 14, 5])
        self.assertEqual(rules[1]["op"], ">")
        self.assertEqual(rules[2]["expr"], {
            "op": "NOT", "left": {"op": "AND", "left": "A", "right": "B"}, "right": "C"})
        self.assertEqual(rules[-1]["inner"], "B")

    def test_forward_references_and_clauses(self):
        doc = parse_document("""\ufeffGrid: 5 nm
Layer D = AB NOT (C OR F)
Layer AB = A XOR B
- R1: spacing(D) > 80 nm
  when width >= 0.1 um and prl > 200 nm
  tier width >= 300 nm : 120 nm
  tier width >= 500 nm : 180 nm
  except both inside E
- R2: width(D) >= 20 nm
""")
        self.assertEqual(doc["definitions"]["D"]["sourceLine"], 2)
        self.assertEqual(doc["gridNm"], 5)
        first, second = doc["entries"]
        self.assertEqual((first["sourceLine"], first["endLine"], second["sourceLine"]), (4, 8, 9))
        self.assertEqual(first["rule"], {
            "measure": "spacing", "inner": None,
            "expr": {"op": "NOT", "left": {"op": "XOR", "left": "A", "right": "B"},
                     "right": {"op": "OR", "left": "C", "right": "F"}},
            "op": ">", "limitNm": 80,
            "when": [{"metric": "width", "op": ">=", "valueNm": 100},
                     {"metric": "prl", "op": ">", "valueNm": 200}],
            "tiers": [{"widthNm": 300, "limitNm": 120}, {"widthNm": 500, "limitNm": 180}],
            "exceptInside": "E",
        })
        self.assertEqual(second["rule"]["expr"], first["rule"]["expr"])

    def test_local_error_cannot_drop_adjunct(self):
        for clause in (
            "when width > 10 nm and width > 20 nm", "when width > 0.1 nm",
            "when width > 10 nm or prl > 20 nm", "tier width > 10 nm : 12 nm",
            "tier width >= 10 nm : 12 nm\n  tier width >= 10 nm : 40 nm",
            "except both inside C", "except both inside D", "except inside E",
            "when width >= 10 nm\n  unless same net", "except both inside E\n  except both inside F",
        ):
            with self.subTest(clause=clause):
                doc = parse_document("Layer D = A NOT C\n- X: spacing(D) >= 20 nm\n  " + clause +
                                     "\n- OK: width(X) >= 10 nm")
                a, b = doc["entries"]
                self.assertNotIn("rule", a)
                self.assertIn("error", a)
                self.assertEqual(a["endLine"], 3 + clause.count("\n"))
                self.assertEqual(b["rule"]["limitNm"], 10)

    def test_ambiguous_unsupported_and_invalid_stay_local(self):
        for text in (
            "width(A) = 50 nm", "density(A) > 2%", "width(A) >= 10", "width(A) >= 1.5 nm",
            "width(minimum) = 12 nm", "spacing(P) <= 20 nm", "spacing(A AND B OR C) > 50 nm",
            "width(A) >= 20 nm\n  when prl > 100 nm", "spacing(X) >= 10 nm if connected",
            "enclosure(A,A) > 30 nm", "enclosure(D,V) > 30 nm", "width(A NOT) >= 10 nm",
        ):
            with self.subTest(text=text):
                result = parse_document("Layer D = A AND B\n- Bad: " + text + "\n- OK: width(A) > 10 nm")
                bad, good = result["entries"]
                self.assertNotIn("rule", bad)
                self.assertRegex(bad["error"], "^[A-Z_]+$")
                self.assertEqual(good["id"], "OK")
                self.assertIn("rule", good)

    def test_duplicate_and_unsafe_ids_do_not_collide(self):
        entries = parse_document("""- Same: width(A) >= 5 nm
- Same: width(B) >= 5 nm
| ../bad | width(B) >= 5 nm |
- Review1: width(B) >= 5 nm
""")["entries"]
        self.assertEqual(len({e["id"] for e in entries}), 4)
        self.assertTrue(all("/" not in e["id"] for e in entries))
        self.assertEqual([e.get("error") for e in entries],
                         ["DUPLICATE_ID", "DUPLICATE_ID", "BAD_ID", None])

    def test_global_errors(self):
        for source, line in (
            ("Grid: 0 nm", 1), ("Grid: 2 nm\nGrid: 1 nm", 2), ("Grid: 1 um", 1),
            ("Layer D = E\nLayer E = D", 1), ("Layer A = A NOT X", 1),
            ("Layer D = A\nLayer D = B", 2), ("Layer D = (X OR Y", 1),
            ("- X: width(A) >= 5 nm\nGrid: 2 nm", 2), ("Units: nm", 1),
            ("- Layer D = A NOT B", 1), ("- Grid: 50 nm", 1),
            ("## except region E", 1), ("# title\n   except both inside E", 2),
            ("| A | B | C |", 1), ("x" * 2049, 1), ("unknown global", 1),
        ):
            with self.subTest(source=source), self.assertRaises(DocumentError) as error:
                parse_document(source + "\n- Test: width(D) >= 50 nm")
            self.assertEqual(error.exception.line, line)
        with self.assertRaisesRegex(DocumentError, "EMPTY"):
            parse_document("# QA")

    def test_expansion_limits(self):
        layers = "\n".join(f"Layer D{i} = D{i-1} AND D{i-1}" for i in range(1, 10))
        with self.assertRaisesRegex(DocumentError, "LAYER_SIZE"):
            parse_document(layers + "\n- X: width(D9) > 30 nm")
        text = "spacing(" + "(" * 180 + "A" + ")" * 180 + ") > 2 nm"
        self.assertEqual(parse_document("- X: " + text)["entries"][0]["error"], "LAYER_DEPTH")

    def test_batch_and_bounds(self):
        doc = "\n".join(f"- R{i}: width(A) > 12 nm" for i in range(4096))
        self.assertEqual(len(parse_document(doc)["entries"]), 4096)
        with self.assertRaisesRegex(DocumentError, "TOO_MANY"):
            parse_document(doc + "\n- Last: width(A) > 12 nm")
