"""cursor-to-codex CLI: orchestrate Cursor -> Codex migration.

Pure stdlib, Python >= 3.11. One-time migration per repository; writes are
idempotent (managed-region markers + content comparison) so the in-session
``scan -> dry-run -> write -> fix -> re-run -> validate`` loop is safe.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from migrate import (
    McpRegistry,
    MigrationContext,
    commands,
    discovery,
    history,
    hooks,
    instructions,
    mcp,
    notices,
    rules,
    skills,
    trust,
)
from utils import paths
from utils.report import Report
from utils.validate import validate_scope


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cursor-to-codex",
        description="Migrate Cursor configuration into Codex artifacts.",
    )
    p.add_argument("--source", help="Path to a .cursor directory (advanced; pair with --target).")
    p.add_argument("--target", help="Path to a .codex directory (advanced; pair with --source).")
    p.add_argument("--scope", choices=["project", "global", "both"], default="both",
                   help="Which scope(s) to migrate when --source/--target are not given (default: both).")
    p.add_argument("--root", default=".", help="Project root for project scope (default: current dir).")
    p.add_argument("--scan-root", default=None,
                   help="Discover and migrate every Cursor-configured repo under this directory.")
    p.add_argument("--scan-machine", action="store_true",
                   help="Discover and migrate EVERY Cursor-configured repo under your home "
                        "directory (machine-wide). Preview first with --scan-only / --dry-run.")
    p.add_argument("--max-depth", type=int, default=None,
                   help="Max directory depth to search (default: 4 for --scan-root, "
                        "6 for --scan-machine).")
    p.add_argument("--with-history", action="store_true",
                   help="Index Cursor chat transcripts to .codex/cursor-history-index.md for "
                        "the agent to distill (opt-in; project scope only).")
    p.add_argument("--cursor-home", default=None,
                   help="Advanced/testing: override the ~/.cursor dir used for transcript discovery.")
    p.add_argument("--scan-only", action="store_true", help="List migratable Cursor sources; write nothing.")
    p.add_argument("--dry-run", action="store_true", help="Show what would change; write nothing.")
    p.add_argument("--validate-target", action="store_true",
                   help="Validate migrated Codex artifacts after running.")
    p.add_argument("--user-codex-dir", default=None,
                   help="Advanced/testing: override the ~/.codex dir used for project "
                        "trust entries and relocated secrets.")
    return p


def resolve_scopes(args: argparse.Namespace) -> list[paths.Scope]:
    if args.source or args.target:
        if not (args.source and args.target):
            raise SystemExit("error: --source and --target must be provided together.")
        return [paths.custom_scope(Path(args.source), Path(args.target))]
    chosen: list[paths.Scope] = []
    if args.scan_machine or args.scan_root:
        if args.scan_machine:
            scan_dir = Path.home()
            extra_skip = discovery.MACHINE_SKIP_DIRS
            depth = args.max_depth if args.max_depth is not None else 5
        else:
            scan_dir = Path(args.scan_root)
            extra_skip = frozenset()
            depth = args.max_depth if args.max_depth is not None else 4
        home = Path.home().resolve()
        for repo in discovery.find_project_roots(scan_dir, depth, extra_skip=extra_skip):
            if repo == home:
                continue  # the ~ Cursor config is the global scope, handled below
            chosen.append(paths.project_scope(repo))
        if args.scope in ("global", "both"):
            chosen.append(paths.global_scope(Path.home()))
        return [s for s in chosen if s.has_source()]
    if args.scope in ("project", "both"):
        chosen.append(paths.project_scope(Path(args.root)))
    if args.scope in ("global", "both"):
        chosen.append(paths.global_scope(Path.home()))
    return [s for s in chosen if s.has_source()]


def migrate_scope(ctx: MigrationContext) -> None:
    rs = rules.collect(ctx)
    instructions.run(ctx, rs)
    rules.write_skill_rules(ctx, rs)
    skills.run(ctx)
    commands.run(ctx)
    mcp.run(ctx)
    hooks.run(ctx)
    notices.run(ctx)
    trust.run(ctx)
    history.run(ctx)


def scan(scope: paths.Scope, cursor_home: Path) -> None:
    ctx = MigrationContext(scope, Report(), dry_run=True, cursor_home=cursor_home)
    rs = rules.collect(ctx)
    cd = scope.cursor_dir
    print(f"\n[{scope.name}] source: {cd}")
    print(f"  .cursorrules:      {'yes' if scope.cursorrules.is_file() else 'no'}")
    print(f"  rules (always):    {len(rs.always)}")
    print(f"  rules (glob):      {len(rs.glob)}")
    print(f"  rules (agent):     {len(rs.agent)}")
    print(f"  rules (manual):    {len(rs.manual)}")
    print(f"  rules (router):    {len(rs.router)} (skipped)")
    print(f"  skills:            {_count_dirs(cd / 'skills', 'SKILL.md')}")
    print(f"  commands:          {_count_files(cd / 'commands', '*.md')}")
    print(f"  mcp.json:          {'yes' if (cd / 'mcp.json').is_file() else 'no'}")
    print(f"  hooks.json:        {'yes' if (cd / 'hooks.json').is_file() else 'no'}")
    print(f"  .cursorignore:     {'yes (report-only)' if scope.cursorignore.is_file() else 'no'}")
    print(f"  .cursorindexingignore: {'yes (report-only)' if scope.cursorindexingignore.is_file() else 'no'}")
    print(f"  environment.json:  {'yes (report-only)' if scope.environment_json.is_file() else 'no'}")
    if scope.name in ("project", "custom"):
        n_hist = len(history.locate_transcripts(scope.base_dir, cursor_home))
        print(f"  chat transcripts:  {n_hist} (use --with-history to index)")
    if scope.name == "project":
        print(f"  trust (project):   {scope.base_dir.resolve()}")


def _count_files(directory: Path, pattern: str) -> int:
    return len(list(directory.rglob(pattern))) if directory.is_dir() else 0


def _count_dirs(directory: Path, marker: str) -> int:
    return len(list(directory.glob(f"*/{marker}"))) if directory.is_dir() else 0


def _report_mcp_dedup(report: Report, registry: McpRegistry) -> None:
    for name, count in registry.identical_duplicates():
        report.manual(
            f"MCP server '{name}' is defined identically across {count} repos - "
            "consider moving it to ~/.codex/config.toml (global scope) and removing "
            "the per-repo copies."
        )
    for name, count in registry.divergent():
        report.manual(
            f"MCP server '{name}' is defined {count} different ways across repos - "
            "review which definition is correct before relying on it."
        )


def print_summary(report: Report, scopes: list[paths.Scope], args: argparse.Namespace) -> None:
    names = [s.name for s in scopes]
    mode = "DRY RUN (no files written)" if args.dry_run else "MIGRATION COMPLETE"
    print(f"\n=== cursor-to-codex: {mode} ===\n")
    print(report.render_markdown(names))
    if report.manual_fixes:
        print("\n## MANUAL MIGRATION REQUIRED")
        for note in report.manual_fixes:
            print(f"- {note}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scopes = resolve_scopes(args)
    if not scopes:
        print("No Cursor configuration found for the selected scope(s). Nothing to do.")
        return 0

    cursor_home = Path(args.cursor_home) if args.cursor_home else Path.home() / ".cursor"

    if args.scan_only:
        if args.scan_machine or args.scan_root:
            where = "your home directory" if args.scan_machine else str(Path(args.scan_root).resolve())
            print(f"Discovered {sum(1 for s in scopes if s.name == 'project')} "
                  f"Cursor-configured repo(s) under {where}.")
        for scope in scopes:
            scan(scope, cursor_home)
        return 0

    user_codex_dir = Path(args.user_codex_dir) if args.user_codex_dir else Path.home() / ".codex"
    # Track MCP servers across repos only when migrating many at once.
    registry = McpRegistry() if (args.scan_machine or args.scan_root) else None
    report = Report()
    for scope in scopes:
        ctx = MigrationContext(
            scope, report, dry_run=args.dry_run, user_codex_dir=user_codex_dir,
            cursor_home=cursor_home, with_history=args.with_history, mcp_registry=registry,
        )
        migrate_scope(ctx)
        if not args.dry_run and report.scope_rows(scope.name):
            ctx.write_text(scope.report_path, report.render_report_text([scope.name]))

    if registry is not None:
        _report_mcp_dedup(report, registry)

    print_summary(report, scopes, args)

    if args.validate_target:
        problems: list[str] = []
        for scope in scopes:
            problems.extend(validate_scope(scope))
        print("\n=== validate-target ===")
        if problems:
            for prob in problems:
                print(f"  PROBLEM: {prob}")
            return 1
        print("  OK: migrated artifacts are well-formed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
