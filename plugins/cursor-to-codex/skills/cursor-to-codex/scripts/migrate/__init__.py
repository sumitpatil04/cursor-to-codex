"""Cursor -> Codex conversion modules and the shared migration context."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from utils import paths
from utils.report import Report


@dataclass
class McpRegistry:
    """Cross-repo MCP server tracker for ``--scan-root`` dedup reporting.

    Records every migrated server's source signature keyed by name so the CLI
    can, after all repos are processed, flag servers worth hoisting to the
    global ``~/.codex/config.toml`` (identical across repos) or reviewing
    (defined differently across repos). Report-only: it never mutates config.
    """

    # name -> { source-signature -> sorted list of repo labels }
    seen: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def record(self, name: str, signature: str, repo_label: str) -> None:
        by_sig = self.seen.setdefault(name, {})
        labels = by_sig.setdefault(signature, [])
        if repo_label not in labels:
            labels.append(repo_label)
            labels.sort()

    def identical_duplicates(self) -> list[tuple[str, int]]:
        """Servers with one signature shared by >=2 repos: (name, repo_count)."""
        out: list[tuple[str, int]] = []
        for name, by_sig in sorted(self.seen.items()):
            if len(by_sig) == 1:
                (labels,) = by_sig.values()
                if len(labels) >= 2:
                    out.append((name, len(labels)))
        return out

    def divergent(self) -> list[tuple[str, int]]:
        """Servers defined with >=2 distinct signatures: (name, variant_count)."""
        return [(name, len(by_sig)) for name, by_sig in sorted(self.seen.items())
                if len(by_sig) >= 2]


@dataclass
class MigrationContext:
    """Holds scope, report, and dry-run aware file IO with change tracking."""

    scope: paths.Scope
    report: Report
    dry_run: bool = False
    planned: list[Path] = field(default_factory=list)
    changed: list[Path] = field(default_factory=list)
    # User-global ~/.codex dir; overridable in tests so trust/secret writes
    # never touch the real home directory.
    user_codex_dir: Path = field(default_factory=lambda: Path.home() / ".codex")
    # Cursor home (~/.cursor); overridable in tests so transcript discovery
    # never reads the real home directory.
    cursor_home: Path = field(default_factory=lambda: Path.home() / ".cursor")
    # Opt-in: index Cursor chat transcripts for agent distillation.
    with_history: bool = False
    # Shared across scopes during a --scan-root run; None disables dedup tracking.
    mcp_registry: McpRegistry | None = None

    # --- file IO helpers -------------------------------------------------
    def write_text(self, path: Path, content: str) -> bool:
        """Write text unless unchanged. Returns True when content differs."""
        self.planned.append(path)
        if path.is_file():
            try:
                if path.read_text(encoding="utf-8") == content:
                    return False
            except OSError:
                pass
        self.changed.append(path)
        if not self.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return True

    def write_managed(self, path: Path, payload: str, region: str = "") -> bool:
        existing = ""
        if path.is_file():
            try:
                existing = path.read_text(encoding="utf-8")
            except OSError:
                existing = ""
        return self.write_text(path, paths.upsert_managed_region(existing, payload, region))

    def copy_file(self, src: Path, dst: Path) -> bool:
        """Copy a (possibly binary) file unless byte-identical."""
        self.planned.append(dst)
        try:
            data = src.read_bytes()
        except OSError:
            return False
        if dst.is_file():
            try:
                if dst.read_bytes() == data:
                    return False
            except OSError:
                pass
        self.changed.append(dst)
        if not self.dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        return True

    def copy_tree(self, src_dir: Path, dst_dir: Path, skip_names: set[str] | None = None) -> int:
        """Recursively copy a directory (following symlinks). Returns file count."""
        skip = skip_names or set()
        count = 0
        for src in sorted(src_dir.rglob("*")):
            if src.is_dir():
                continue
            rel = src.relative_to(src_dir)
            if rel.parts and rel.parts[0] in skip:
                continue
            if self.copy_file(src, dst_dir / rel):
                count += 1
            else:
                count += 1  # still counts as migrated even if identical
        return count
