"""Centralized source/target path resolution for each migration scope.

Codex target locations are intentionally defined in one place so that, if Codex
changes a path (e.g. skills under ``.agents/skills`` vs ``.codex/skills``), only
this module needs updating.

Docs last checked: 2026-06-12
- Skills:        $REPO_ROOT/.agents/skills (repo) / ~/.agents/skills (user)
- Instructions:  AGENTS.md (repo root, nested) / ~/.codex/AGENTS.md (user)
- MCP + config:  .codex/config.toml (repo, trusted) / ~/.codex/config.toml (user)
- Hooks:         .codex/hooks.json (repo) / ~/.codex/hooks.json (user)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

_BEGIN_PREFIX = "# >>> cursor-to-codex managed"
_END_PREFIX = "# <<< cursor-to-codex managed"
MANAGED_BEGIN = f"{_BEGIN_PREFIX} (do not edit inside) >>>"
MANAGED_END = f"{_END_PREFIX} <<<"
REPORT_NAME = "cursor-to-codex-report.txt"
HOOKS_SENTINEL = "_cursor_to_codex"
# Codex truncates AGENTS.md at project_doc_max_bytes (default 32 KiB).
AGENTS_MD_MAX_BYTES = 32 * 1024


def managed_markers(region: str = "") -> tuple[str, str]:
    """Return (begin, end) markers for a managed region.

    ``region=""`` yields the original unlabeled markers (so already-migrated
    files stay idempotent); a non-empty region embeds a label so multiple
    independent blocks can coexist in one file (e.g. MCP + projects trust).
    """
    label = f" {region}" if region else ""
    return f"{_BEGIN_PREFIX}{label} (do not edit inside) >>>", f"{_END_PREFIX}{label} <<<"


@dataclass(frozen=True)
class Scope:
    """Resolved source + target paths for a single migration scope."""

    name: str
    cursor_dir: Path
    cursorrules: Path
    cursorignore: Path
    cursorindexingignore: Path
    environment_json: Path
    agents_md: Path
    base_dir: Path
    skills_dir: Path
    codex_dir: Path
    config_toml: Path
    hooks_json: Path
    hooks_dir: Path

    @property
    def report_path(self) -> Path:
        return self.codex_dir / REPORT_NAME

    def has_source(self) -> bool:
        return self.cursor_dir.is_dir() or self.cursorrules.is_file()


def project_scope(root: Path) -> Scope:
    """Project scope rooted at a repository working directory."""
    root = root.resolve()
    return Scope(
        name="project",
        cursor_dir=root / ".cursor",
        cursorrules=root / ".cursorrules",
        cursorignore=root / ".cursorignore",
        cursorindexingignore=root / ".cursorindexingignore",
        environment_json=root / ".cursor" / "environment.json",
        agents_md=root / "AGENTS.md",
        base_dir=root,
        skills_dir=root / ".agents" / "skills",
        codex_dir=root / ".codex",
        config_toml=root / ".codex" / "config.toml",
        hooks_json=root / ".codex" / "hooks.json",
        hooks_dir=root / ".codex" / "hooks",
    )


def global_scope(home: Path) -> Scope:
    """Global (user) scope rooted at the user's home directory."""
    home = home.resolve()
    return Scope(
        name="global",
        cursor_dir=home / ".cursor",
        cursorrules=home / ".cursorrules",
        cursorignore=home / ".cursorignore",
        cursorindexingignore=home / ".cursorindexingignore",
        environment_json=home / ".cursor" / "environment.json",
        agents_md=home / ".codex" / "AGENTS.md",
        base_dir=home / ".codex",
        skills_dir=home / ".agents" / "skills",
        codex_dir=home / ".codex",
        config_toml=home / ".codex" / "config.toml",
        hooks_json=home / ".codex" / "hooks.json",
        hooks_dir=home / ".codex" / "hooks",
    )


def upsert_managed_region(existing: str, payload: str, region: str = "") -> str:
    """Insert or replace a cursor-to-codex managed region in a text file.

    Content outside the managed markers (including user comments and other
    cursor-to-codex regions) is preserved verbatim, making repeated runs
    idempotent. ``region`` selects which labeled block to update.
    """
    begin_marker, end_marker = managed_markers(region)
    block = f"{begin_marker}\n{payload.rstrip(chr(10))}\n{end_marker}\n"
    begin = existing.find(begin_marker)
    end = existing.find(end_marker)
    if begin != -1 and end != -1 and end > begin:
        end_full = end + len(end_marker)
        # Swallow a single trailing newline after the end marker.
        if end_full < len(existing) and existing[end_full] == "\n":
            end_full += 1
        return existing[:begin] + block + existing[end_full:]
    if existing and not existing.endswith("\n"):
        existing += "\n"
    if existing:
        existing += "\n"
    return existing + block


def outside_managed(text: str, region: str | None = None) -> str:
    """Return file text with cursor-to-codex managed region(s) removed.

    ``region=None`` strips ALL cursor-to-codex regions (labeled or not) so the
    existing-server scan never re-reads our own output; a specific ``region``
    strips only that block.
    """
    if region is not None:
        begin_marker, end_marker = managed_markers(region)
        begin = text.find(begin_marker)
        end = text.find(end_marker)
        if begin != -1 and end != -1 and end > begin:
            return text[:begin] + text[end + len(end_marker):]
        return text
    result = text
    while True:
        begin = result.find(_BEGIN_PREFIX)
        if begin == -1:
            break
        end = result.find(_END_PREFIX, begin)
        if end == -1:
            break
        end_line = result.find("\n", end)
        end_full = len(result) if end_line == -1 else end_line + 1
        result = result[:begin] + result[end_full:]
    return result


def managed_region_body(text: str, region: str = "") -> str:
    """Return the content between a region's markers (empty if absent)."""
    begin_marker, end_marker = managed_markers(region)
    begin = text.find(begin_marker)
    end = text.find(end_marker)
    if begin == -1 or end == -1 or end <= begin:
        return ""
    return text[begin + len(begin_marker):end]


def custom_scope(source: Path, target: Path) -> Scope:
    """Advanced scope from explicit --source (.cursor) and --target (.codex).

    AGENTS.md and .agents/skills are placed relative to the target's parent so
    that ``--target ./.codex`` yields ``./AGENTS.md`` and ``./.agents/skills``.
    """
    source = source.resolve()
    target = target.resolve()
    base = target.parent
    return Scope(
        name="custom",
        cursor_dir=source,
        cursorrules=base / ".cursorrules",
        cursorignore=base / ".cursorignore",
        cursorindexingignore=base / ".cursorindexingignore",
        environment_json=source / "environment.json",
        agents_md=base / "AGENTS.md",
        base_dir=base,
        skills_dir=base / ".agents" / "skills",
        codex_dir=target,
        config_toml=target / "config.toml",
        hooks_json=target / "hooks.json",
        hooks_dir=target / "hooks",
    )
