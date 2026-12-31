"""Exercise the four published JSON contracts using the compiler and real GDS readback."""
import hashlib
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator

from engine.batch import compile_batch
from engine.compiler import coverage, frontend, symbolic
from engine.compiler.compare import compare_job, expected_for_intent
from engine.compiler.verify import verify
from engine.patterns import write_gds


ROOT = Path(__file__).resolve().parents[1]


class SchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validators = {}
        for name in ("rule", "coverage", "ssp", "pattern", "manifest", "report"):
            schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())
            Draft202012Validator.check_schema(schema)
            cls.validators[name] = Draft202012Validator(schema)

        raw = (ROOT / "examples/batch/rules.md").read_bytes()
        doc = frontend.parse_document(raw.decode())
        cls.artifacts = []
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pattern.gds"
            for ordinal, entry in enumerate(doc["entries"], 1):
                rule = entry["rule"]
                frozen = dict(version=1, sourceSha256=hashlib.sha256(raw).hexdigest(),
                              gridNm=doc["gridNm"], entry=entry)
                goals = coverage.plan(rule, doc["gridNm"])
                ssp = symbolic.synthesize(rule)
                layers = {k: [i, 0] for i, k in enumerate(symbolic.aliases(rule), 1)}
                pattern = symbolic.realize(ssp, goals, layers, ordinal)
                write_gds(pattern, path)
                pattern["evidence"] = verify(rule, pattern, path)
                cls.artifacts.append(dict(rule=frozen, coverage=goals, ssp=ssp, pattern=pattern))
            work, out = Path(tmp) / "work", Path(tmp) / "out"
            work.mkdir()
            (work / "rules.md").write_bytes(raw)
            summary = compile_batch(work, out)
            job_dir = out / summary["job"]
            cls.manifest = json.loads((job_dir / "manifest.json").read_text())
            verdicts = {}
            for item in cls.manifest["rules"]:
                pat = json.loads((job_dir / item["dir"] / "pattern.json").read_text())
                for c in pat["cases"]:
                    verdicts[c["cell"]] = expected_for_intent(c["intent"])
            cls.report = compare_job(job_dir, verdicts)

    def test_all_artifacts(self):
        self.assertEqual({a["ssp"]["measure"] for a in self.artifacts}, {"spacing", "width", "enclosure"})
        for artifacts in self.artifacts:
            for name, artifact in artifacts.items():
                with self.subTest(rule=artifacts["rule"]["entry"]["id"], name=name):
                    self.validators[name].validate(json.loads(json.dumps(artifact)))
        self.validators["manifest"].validate(self.manifest)
        self.validators["report"].validate(self.report)

    def test_reject_malformed_contracts(self):
        spacing = next(a for a in self.artifacts if a["ssp"]["measure"] == "spacing")
        for name, path, value in [
            ("rule", ["sourceSha256"], "UNKNOWN"),
            ("rule", ["entry", "rule", "expr", "op"], "NAND"),
            ("rule", ["entry", "rule", "when", 1, "metric"], "width"),
            ("rule", ["entry", "rule", "inner"], "UNEXPECTED"),
            ("rule", ["entry", "rule", "op"], "<="),
            ("coverage", ["goals", 0, "targetNm"], 0),
            ("coverage", ["goals", 0, "intent"], "GOOD"),
            ("coverage", ["controls", 0, "kind"], "not-a-control"),
            ("ssp", ["families", 0, "xSteps", 0], 15),
            ("ssp", ["families", 0, "boxes", 0, 1], 100),
            ("ssp", ["measure"], "width"),
            ("pattern", ["layerMap", "BAD"], [1, 1]),
            ("pattern", ["cases", 0, "boxes", 0, 2], 1.5),
            ("pattern", ["cases", 0, "goals"], []),
            ("pattern", ["evidence", 0, "intent"], "SKIPPED"),
            ("pattern", ["evidence", 0, "marginsNm"], [1, 1, 1, 1]),
        ]:
            with self.subTest(name=name, path=path):
                artifact = deepcopy(spacing[name])
                field = artifact
                for part in path[:-1]:
                    field = field[part]
                field[path[-1]] = value
                self.assertFalse(self.validators[name].is_valid(artifact))

    def test_reject_missing_or_extra_fields(self):
        for name, artifact in self.artifacts[0].items():
            with self.subTest(name=name):
                self.assertFalse(self.validators[name].is_valid(dict(artifact, unexpected=1)))
                for key in artifact:
                    partial = artifact.copy()
                    del partial[key]
                    self.assertFalse(self.validators[name].is_valid(partial), key)

        self.assertFalse(self.validators["manifest"].is_valid(dict(self.manifest, unexpected=1)))
        bad_manifest = deepcopy(self.manifest)
        bad_manifest["status"] = "NEEDS_REVIEW"
        self.assertFalse(self.validators["manifest"].is_valid(bad_manifest))
        bad_manifest = deepcopy(self.manifest)
        bad_manifest["rules"][0]["dir"] = "../escape"
        self.assertFalse(self.validators["manifest"].is_valid(bad_manifest))
