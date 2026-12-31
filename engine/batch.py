"""Batch QA compiler entrypoint. Compiles workspace rules.md into verified contracts and GDS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
from tempfile import TemporaryDirectory
import uuid

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.compiler import CompileError, frontend
from engine.compiler.capabilities import analyze_document, inspect_capabilities
from engine.compiler.combine import combine_batch, verify_combined
from engine.compiler.diagnostics import minimize_compile_failure
from engine.compiler.frontend import DocumentError
from engine.compiler.pipeline import compile_rule, intent_counts, verify_rule_dir
from engine.compiler.sdk import default_registry
from engine.compiler.verify import VerificationError

MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
MAX_SUMMARY_REVIEWS = 50
_SAFE_REL_DIR = re.compile(r"^rules/[0-9]{4}_[A-Za-z][A-Za-z0-9_.-]{0,31}$")
_SAFE_SOURCE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.md$")


def _validate_source_name(source_name: str) -> str:
    if not isinstance(source_name, str) or ".." in source_name or not _SAFE_SOURCE_NAME.fullmatch(source_name):
        raise DocumentError("BAD_FILE")
    return source_name


def _read_source(work: Path, source_name: str = "rules.md") -> bytes:
    source_name = _validate_source_name(source_name)
    path = work / source_name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise DocumentError("BAD_FILE") from None
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise DocumentError("BAD_FILE")
            raw = handle.read(MAX_DOCUMENT_BYTES + 1)
    except OSError:
        raise DocumentError("BAD_FILE") from None
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise DocumentError("TOO_LARGE")
    return raw


def _safe_rule_dir(ordinal: int, rid: str) -> str:
    rel = f"rules/{ordinal:04}_{rid}"
    if ".." in rid or not _SAFE_REL_DIR.fullmatch(rel):
        raise CompileError("BAD_ID")
    return rel


def compile_batch(work: Path, out: Path, *, source_name: str = "rules.md") -> dict:
    """Compile rules.md in work into an atomically published batch job under out."""
    raw = _read_source(work, source_name)
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise DocumentError("BAD_FILE") from None

    doc = frontend.parse_document(text)
    source_sha256 = hashlib.sha256(raw).hexdigest()

    out.mkdir(parents=True, exist_ok=True)
    job = uuid.uuid4().hex
    temp = out / f".{job}"
    temp.mkdir(mode=0o700)

    try:
        manifest_rules: list[dict] = []
        compiled_dirs: list[Path] = []
        totals = {"cases": 0, "good": 0, "bad": 0, "exempt": 0, "inactive": 0}
        reviews: list[dict] = []

        for ordinal, entry in enumerate(doc["entries"], 1):
            base = {
                "ordinal": ordinal,
                "id": entry["id"],
                "sourceLine": entry["sourceLine"],
                "endLine": entry["endLine"],
            }
            if "error" in entry:
                item = {**base, "status": "NEEDS_REVIEW", "error": entry["error"]}
                manifest_rules.append(item)
                reviews.append({k: item[k] for k in ("id", "sourceLine", "endLine", "error")})
                continue

            try:
                rel_dir = _safe_rule_dir(ordinal, entry["id"])
                rule_dir = temp / rel_dir
                compiled = compile_rule(entry, source_sha256, doc["gridNm"], ordinal, rule_dir)
            except (CompileError, VerificationError) as err:
                shutil.rmtree(temp / f"rules/{ordinal:04}_{entry['id']}", ignore_errors=True)
                item = {**base, "status": "NEEDS_REVIEW", "error": err.code}
                manifest_rules.append(item)
                reviews.append({k: item[k] for k in ("id", "sourceLine", "endLine", "error")})
                continue

            manifest_rules.append({
                **base,
                "status": "COMPILED",
                "dir": rel_dir,
                "measure": compiled["measure"],
                "goals": compiled["goals"],
                "controls": compiled["controls"],
                "families": compiled["families"],
                "cases": compiled["cases"],
                "good": compiled["good"],
                "bad": compiled["bad"],
                "exempt": compiled["exempt"],
                "inactive": compiled["inactive"],
            })
            for key in totals:
                totals[key] += compiled[key]
            compiled_dirs.append(rule_dir)

        if compiled_dirs:
            combined = combine_batch(compiled_dirs, temp / "pattern.gds")
            verify_combined(compiled_dirs, combined["layerMap"], temp / "pattern.gds")
            combined_gds = "pattern.gds"
            layer_map = combined["layerMap"]
            placements = combined["placements"]
        else:
            combined_gds = None
            layer_map = {}
            placements = []

        compiled_count = len(compiled_dirs)
        review_count = len(manifest_rules) - compiled_count
        if compiled_count == 0:
            batch_status = "NEEDS_REVIEW"
        elif review_count > 0:
            batch_status = "PARTIAL"
        else:
            batch_status = "GENERATED"

        manifest = {
            "version": 1,
            "job": job,
            "status": batch_status,
            "source": source_name,
            "sourceSha256": source_sha256,
            "gridNm": doc["gridNm"],
            "combinedGds": combined_gds,
            "layerMap": layer_map,
            "placements": placements,
            "summary": {
                "total": len(manifest_rules),
                "compiled": compiled_count,
                "review": review_count,
                **totals,
            },
            "rules": manifest_rules,
        }
        (temp / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        # Independently verify the staged batch before publication.
        verify_batch(temp)
        temp.rename(out / job)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise

    return {
        "status": batch_status,
        "profile": "batch",
        "job": job,
        "total": len(manifest_rules),
        "compiled": compiled_count,
        "review": review_count,
        **totals,
        "reviews": reviews[:MAX_SUMMARY_REVIEWS],
        "reviewsTruncated": len(reviews) > MAX_SUMMARY_REVIEWS,
    }


def verify_batch(job_dir: Path) -> dict:
    """Independently re-verify a published batch job directory from disk."""
    if job_dir.is_symlink() or not job_dir.is_dir():
        raise VerificationError("VERIFY_FILE")
    manifest_path = job_dir / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise VerificationError("VERIFY_FILE")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise VerificationError("VERIFY_FILE") from None
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise VerificationError("VERIFY_SCHEMA")

    try:
        rules = manifest["rules"]
        summary = manifest["summary"]
        status = manifest["status"]
        job = manifest["job"]
    except KeyError:
        raise VerificationError("VERIFY_SCHEMA") from None

    if not isinstance(rules, list) or not rules or not isinstance(summary, dict):
        raise VerificationError("VERIFY_SCHEMA")

    compiled_dirs: list[Path] = []
    totals = {"cases": 0, "good": 0, "bad": 0, "exempt": 0, "inactive": 0}
    review_count = 0

    for item in rules:
        if not isinstance(item, dict) or item.get("status") not in ("COMPILED", "NEEDS_REVIEW"):
            raise VerificationError("VERIFY_SCHEMA")
        if item["status"] == "NEEDS_REVIEW":
            review_count += 1
            continue
        rel = item.get("dir", "")
        if not isinstance(rel, str) or ".." in rel or not _SAFE_REL_DIR.fullmatch(rel):
            raise VerificationError("VERIFY_SCHEMA")
        rule_dir = job_dir / rel
        verify_rule_dir(rule_dir)
        pattern_doc = json.loads((rule_dir / "pattern.json").read_text(encoding="utf-8"))
        counts = intent_counts(pattern_doc["cases"])
        for key, value in counts.items():
            if item.get(key) != value:
                raise VerificationError("VERIFY_SUMMARY")
            totals[key] += value
        compiled_dirs.append(rule_dir)

    compiled_count = len(compiled_dirs)
    expected_status = (
        "NEEDS_REVIEW" if compiled_count == 0
        else ("PARTIAL" if review_count > 0 else "GENERATED")
    )
    if (status != expected_status or summary.get("total") != len(rules)
            or summary.get("compiled") != compiled_count or summary.get("review") != review_count
            or any(summary.get(k) != v for k, v in totals.items())):
        raise VerificationError("VERIFY_SUMMARY")

    combined_path = job_dir / "pattern.gds"
    if compiled_count > 0:
        if manifest.get("combinedGds") != "pattern.gds":
            raise VerificationError("VERIFY_SCHEMA")
        verify_combined(compiled_dirs, manifest["layerMap"], combined_path)
    else:
        if manifest.get("combinedGds") is not None or combined_path.exists():
            raise VerificationError("VERIFY_SCHEMA")

    return {
        "status": "VERIFIED",
        "job": job,
        "batchStatus": status,
        "total": len(rules),
        "compiled": compiled_count,
        "review": review_count,
        **totals,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile workspace rules.md into verified QA GDS.")
    parser.add_argument("--source", default="rules.md", help="Single-segment .md filename in workspace root (default: rules.md).")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--verify", metavar="JOB_DIR", help="Independently re-verify a batch job directory.")
    group.add_argument("--analyze", action="store_true", help="Dry-run gap analysis of workspace rules.md without writing GDS.")
    group.add_argument("--diagnose", action="store_true", help="Minimize failing rules in workspace rules.md to pinpoint root CompileError causes.")
    group.add_argument("--capabilities", action="store_true", help="Print machine-readable compiler capabilities.")
    group.add_argument("--sdk", action="store_true", help="Print the versioned Operator & Recipe SDK manifest.")
    group.add_argument("--complex-check", action="store_true", help="Run and independently verify the R02 and 9-layer multi-assertion suites.")
    args = parser.parse_args(argv)

    if args.complex_check:
        from engine.compiler.complex_geom import (
            build_boolean_r02_suite,
            build_nine_layer_suite,
            verify_boolean_r02_suite,
            verify_nine_layer_suite,
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            r02_gds = root / "r02.gds"
            nine_gds = root / "nine.gds"
            r02_plan = build_boolean_r02_suite(r02_gds)
            r02_ev = verify_boolean_r02_suite(r02_plan, r02_gds)
            nine_plan = build_nine_layer_suite(nine_gds)
            nine_ev = verify_nine_layer_suite(nine_plan, nine_gds)
        print(json.dumps({
            "status": "VERIFIED",
            "r02Cases": len(r02_ev),
            "nineLayerCases": len(nine_ev),
        }))
        return 0

    if args.capabilities:
        print(json.dumps(inspect_capabilities()))
        return 0

    if args.sdk:
        print(json.dumps(default_registry().export_manifest()))
        return 0

    if args.diagnose:
        try:
            raw = _read_source(Path.cwd(), args.source)
            text = raw.decode("utf-8")
            doc = frontend.parse_document(text)
        except (DocumentError, UnicodeError) as err:
            code = err.code if isinstance(err, DocumentError) else "BAD_FILE"
            line = err.line if isinstance(err, DocumentError) else 0
            print(json.dumps({"status": "DOCUMENT_ERROR", "error": code, "line": line}))
            return 0
        items = []
        for entry in doc["entries"]:
            if "error" in entry:
                items.append({
                    "id": entry["id"],
                    "sourceLine": entry["sourceLine"],
                    "endLine": entry["endLine"],
                    "phase": "PARSE",
                    "error": entry["error"],
                })
                continue
            diag = minimize_compile_failure(entry["rule"], doc["gridNm"])
            if diag["status"] == "MINIMIZED":
                items.append({
                    "id": entry["id"],
                    "sourceLine": entry["sourceLine"],
                    "endLine": entry["endLine"],
                    "phase": "COMPILE",
                    "error": diag["error"],
                    "dropped": diag["dropped"],
                    "minimizedRule": diag["minimizedRule"],
                })
        print(json.dumps({"status": "OK" if not items else "DIAGNOSED", "gridNm": doc["gridNm"], "failures": items}))
        return 0

    if args.analyze:
        try:
            raw = _read_source(Path.cwd(), args.source)
            text = raw.decode("utf-8")
        except (DocumentError, UnicodeError) as err:
            code = err.code if isinstance(err, DocumentError) else "BAD_FILE"
            print(json.dumps({"version": 1, "status": "DOCUMENT_ERROR", "error": code, "line": 0, "route": "REVIEW_SEMANTICS"}))
            return 0
        report = analyze_document(text)
        if "items" in report:
            items = report["items"]
            report = {
                **report,
                "items": items[:MAX_SUMMARY_REVIEWS],
                "itemsTruncated": len(items) > MAX_SUMMARY_REVIEWS,
            }
        print(json.dumps(report))
        return 0

    if args.verify:
        try:
            print(json.dumps(verify_batch(Path(args.verify))))
            return 0
        except VerificationError as err:
            print(json.dumps({"status": "INVALID", "error": err.code}))
            return 1

    out_env = os.environ.get("QA_OUTPUT_DIR")
    if not out_env:
        print(json.dumps({"status": "UNAVAILABLE", "error": "CONFIG"}))
        return 1
    try:
        print(json.dumps(compile_batch(Path.cwd(), Path(out_env), source_name=args.source)))
        return 0
    except DocumentError as err:
        print(json.dumps({"status": "NEEDS_REVIEW", "error": err.code, "line": err.line}))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
