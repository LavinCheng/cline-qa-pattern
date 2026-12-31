"""Install or verify the QA Pattern plugin (including batch compiler and skill) in a workspace."""
import argparse
import json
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


def install_to_dir(
    plugin_dir: Path,
    *,
    force: bool = False,
    check: bool = False,
    source_root: Path = REPO_ROOT,
) -> list[str]:
    """Install managed plugin files into an explicit plugin directory."""
    if plugin_dir.is_symlink():
        raise SystemExit(f"Refusing to traverse or overwrite symlink: {plugin_dir}")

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

    return [rel for _, _, rel in planned]


def write_runtime_config(config_path: Path, python_path: Path, output_dir: Path) -> None:
    """Write a local qa-pattern.json config for GUI/double-click Cline Desktop launches."""
    if not python_path.is_absolute() or not output_dir.is_absolute():
        raise SystemExit("Config paths (--python and --output-dir) must be absolute.")
    if config_path.is_symlink():
        raise SystemExit(f"Refusing to overwrite symlink: {config_path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "python": str(python_path),
        "outputDir": str(output_dir),
    }
    config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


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

    changed = install_to_dir(plugin_dir, force=force, check=check, source_root=source_root)
    if check:
        return changed

    if copy_example:
        rules_dst = workspace / "rules.md"
        if rules_dst.is_symlink():
            raise SystemExit(f"Refusing to touch symlink: {rules_dst}")
        if not rules_dst.exists():
            rules_dst.write_bytes((source_root / "examples/batch/rules.md").read_bytes())

    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install the QA Pattern Cline plugin and batch compiler into a workspace or ~/Documents/Cline/Plugins."
    )
    parser.add_argument("workspace", type=Path, nargs="?", help="Target Cline workspace directory (omit with --global)")
    parser.add_argument("--global", dest="global_install", action="store_true", help="Install globally to ~/Documents/Cline/Plugins/qa-pattern")
    parser.add_argument("--force", action="store_true", help="Overwrite locally modified plugin files")
    parser.add_argument("--check", action="store_true", help="Verify installed files match this repository")
    parser.add_argument(
        "--copy-example",
        action="store_true",
        help="Copy examples/batch/rules.md into the workspace if rules.md does not exist",
    )
    parser.add_argument("--write-config", action="store_true", help="Write qa-pattern.json for zero-env GUI launches")
    parser.add_argument("--python", type=Path, default=Path(sys.executable), help="Absolute Python interpreter path for qa-pattern.json")
    parser.add_argument("--output-dir", type=Path, help="Absolute output directory for qa-pattern.json")
    args = parser.parse_args(argv)

    if args.global_install:
        docs_root = Path.home() / "Documents" / "Cline"
        plugin_dir = docs_root / "Plugins" / "qa-pattern"
        _ensure_no_symlink(Path.home(), Path("Documents/Cline/Plugins/qa-pattern"))
        changed = install_to_dir(plugin_dir, force=args.force, check=args.check)
        if args.check:
            if changed:
                print("Plugin drift detected:", ", ".join(changed), file=sys.stderr)
                return 1
            print("Global plugin installation matches repository.")
            return 0
        if args.write_config:
            out_dir = (args.output_dir or (docs_root / "QA-Pattern-Output")).resolve()
            write_runtime_config(docs_root / "qa-pattern.json", args.python, out_dir)
            print(f"Wrote runtime config to {docs_root / 'qa-pattern.json'}")
        print(f"Installed QA Pattern plugin globally into {plugin_dir} ({len(changed)} files updated).")
        return 0

    if args.workspace is None:
        parser.error("workspace is required unless --global is specified")

    resolved_ws = args.workspace.resolve()
    changed = install_plugin(
        resolved_ws,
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

    if args.write_config:
        out_dir = (args.output_dir or (resolved_ws / "qa-pattern-out")).resolve()
        write_runtime_config(resolved_ws / ".cline" / "qa-pattern.json", args.python, out_dir)
        print(f"Wrote runtime config to {resolved_ws / '.cline' / 'qa-pattern.json'}")

    print(f"Installed QA Pattern plugin into {resolved_ws / '.cline/plugins/qa-pattern'} ({len(changed)} files updated).")
    print("Set QA_PYTHON / QA_OUTPUT_DIR or use --write-config before starting Cline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
