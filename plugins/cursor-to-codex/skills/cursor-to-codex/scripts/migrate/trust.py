"""Mark the migrated repository as trusted in ``~/.codex/config.toml``.

Codex ignores a repo's ``.codex/config.toml``, hooks, and rules until the repo
is trusted. We keep a labeled managed region (``projects``) that accumulates
trusted repo paths across runs and across repositories, so migrating a second
repo unions with the first instead of clobbering it. Manual trust entries the
user added outside our region are left untouched.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from utils import paths
from utils.report import ADDED

from migrate import MigrationContext

_REGION = "projects"
_MANUAL_NOTE = (
    "Trust entry written to ~/.codex/config.toml; a repo's .codex/config.toml, "
    "hooks, and rules are ignored by Codex until the repo is trusted."
)


def run(ctx: MigrationContext) -> None:
    # Trust targets a single repository path; only the project scope has one.
    if ctx.scope.name != "project":
        return
    repo = str(ctx.scope.base_dir.resolve())
    target = ctx.user_codex_dir / "config.toml"

    trusted = _existing_trusted(target)
    trusted.add(repo)
    ctx.write_managed(target, _render(sorted(trusted)), region=_REGION)

    ctx.report.add(ctx.scope.name, ADDED, "Trust", repo,
                   "Marked trusted in ~/.codex/config.toml.")
    ctx.report.manual(_MANUAL_NOTE)


def _existing_trusted(target: Path) -> set[str]:
    """Collect repo paths previously written into OUR projects region only."""
    if not target.is_file():
        return set()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return set()
    body = paths.managed_region_body(text, _REGION)
    if not body.strip():
        return set()
    try:
        parsed = tomllib.loads(body)
    except tomllib.TOMLDecodeError:
        return set()
    projects = parsed.get("projects")
    return set(projects) if isinstance(projects, dict) else set()


def _render(repos: list[str]) -> str:
    parts = []
    for repo in repos:
        key = repo.replace("\\", "\\\\").replace('"', '\\"')
        parts.append(f'[projects."{key}"]\ntrust_level = "trusted"')
    return "\n\n".join(parts)
