import tempfile
import unittest
from pathlib import Path

from engine.demo import check_gds, plan, run, write_gds


class DemoTests(unittest.TestCase):
    def test_gds_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            for suite, total in [("spacing", 6), ("boolean", 8)]:
                result = run(suite, Path(tmp))
                self.assertEqual((result["status"], result["violations"], result["total"]),
                                 ("MATCH", 2, total))
                self.assertTrue((Path(tmp) / result["job"] / "report.json").is_file())

    def test_boundary_mutation_and_missing_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            for suite in ("spacing", "boolean"):
                path = Path(tmp) / "test.gds"
                cases = plan(suite)
                write_gds(cases, path)
                for threshold, label in [(11, "AT"), (9, "LOW")]:
                    rows = check_gds(suite, cases, path, deck_limit=threshold)
                    failures = [r["id"] for r in rows if r["actual"] != r["expected"]]
                    self.assertEqual(failures, [c["id"] for c in cases if c["scenario"] == label])

    def test_corrupt_geometry_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edited.gds"
            changed = plan("boolean")
            changed[0]["boxes"][2][3] += 1
            write_gds(changed, path)
            with self.assertRaisesRegex(ValueError, "readback"):
                check_gds("boolean", plan("boolean"), path)


if __name__ == "__main__":
    unittest.main()
