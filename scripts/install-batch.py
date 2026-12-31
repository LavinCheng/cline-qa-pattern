"""Install or verify the QA Pattern plugin (including batch compiler and skill) in a workspace."""
import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]

MANAGED_FILES = (
    "package.json",
    "index.ts",
    "engine/patterns.py",
    "engine/via.py",
    "engine/batch.py",
    "engine/compiler/__init__.py",
    "engine/compiler/frontend.py",
    "engine/compiler/coverage.py",
    "engine/compiler/symbolic.py",
    "engine/compiler/verify.py",
    "engine/compiler/pipeline.py",
    "engine/compiler/combine.py",
    "engine/compiler/capabilities.py",
    "engine/compiler/benchmark.py",
    "engine/compiler/diagnostics.py",
    "engine/compiler/compare.py",
    "engine/compiler/sdk.py",
    "engine/compiler/complex_geom.py",
    "engine/ingest/__init__.py",
    "engine/ingest/docx_extract.py",
    "engine/ingest/ir_store.py",
    "engine/feedback/__init__.py",
    "engine/feedback/store.py",
    "schemas/rule.schema.json",
    "schemas/coverage.schema.json",
    "schemas/ssp.schema.json",
    "schemas/pattern.schema.json",
    "schemas/manifest.schema.json",
    "schemas/report.schema.json",
    "skills/qa-pattern/SKILL.md",
)


def _ensure_no_symlink(root: Path, rel: Path) -> None:
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise SystemExit(f"Refusing to traverse or overwrite symlink: {current}")


def install_plugin(
    workspace: Path,
    *,
    force: bool = False,
    check: bool = False,
    copy_example: bool = False,
    source_root: Path = REPO_ROOT,
) -> list[str]:
    """Install managed plugin files into <workspace>/.cline/plugins/qa-pattern."""
    if workspace.is_symlink() or not workspace.is_dir():
        raise SystemExit(f"Target workspace must be an existing directory: {workspace}")

    plugin_dir = workspace / ".cline" / "plugins" / "qa-pattern"
    _ensure_no_symlink(workspace, Path(".cline/plugins/qa-pattern"))

    drifted: list[str] = []
    planned: list[tuple[Path, bytes, str]] = []
    for rel_str in MANAGED_FILES:
        src = source_root / rel_str
        if not src.is_file():
            raise SystemExit(f"Missing repository source file: {src}")
        data = src.read_bytes()
        rel = Path(rel_str)
        _ensure_no_symlink(plugin_dir, rel)
        dst = plugin_dir / rel
        if dst.exists():
            if not dst.is_file():
                raise SystemExit(f"Expected regular file at destination: {dst}")
            if dst.read_bytes() != data:
                drifted.append(rel_str)
                planned.append((dst, data, rel_str))
        else:
            drifted.append(rel_str)
            planned.append((dst, data, rel_str))

    if check:
        return drifted

    existing_conflicts = [rel for dst, _, rel in planned if dst.exists()]
    if existing_conflicts and not force:
        joined = ", ".join(existing_conflicts)
        raise SystemExit(f"Preserve local changes before installing (pass --force to overwrite): {joined}")

    for dst, data, _ in planned:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)

    if copy_example:
        rules_dst = workspace / "rules.md"
        if rules_dst.is_symlink():
            raise SystemExit(f"Refusing to touch symlink: {rules_dst}")
        if not rules_dst.exists():
            rules_dst.write_bytes((source_root / "examples/batch/rules.md").read_bytes())

    return [rel for _, _, rel in planned]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install the QA Pattern Cline plugin and batch compiler into a workspace."
    )
    parser.add_argument("workspace", type=Path, help="Target Cline workspace directory")
    parser.add_argument("--force", action="store_true", help="Overwrite locally modified plugin files")
    parser.add_argument("--check", action="store_true", help="Verify installed files match this repository")
    parser.add_argument(
        "--copy-example",
        action="store_true",
        help="Copy examples/batch/rules.md into the workspace if rules.md does not exist",
    )
    args = parser.parse_args(argv)

    changed = install_plugin(
        args.workspace.resolve(),
        force=args.force,
        check=args.check,
        copy_example=args.copy_example,
    )
    if args.check:
        if changed:
            print("Plugin drift detected:", ", ".join(changed), file=sys.stderr)
            return 1
        print("Plugin installation matches repository.")
        return 0

    print(f"Installed QA Pattern plugin into {args.workspace.resolve() / '.cline/plugins/qa-pattern'} ({len(changed)} files updated).")
    print("Set QA_PYTHON (with klayout and z3-solver) and QA_OUTPUT_DIR before starting Cline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
