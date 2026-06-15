"""Discover Cursor-configured repositories beneath a root directory.

Powers ``--scan-root``: a single invocation can migrate every repo under a
folder (e.g. ``~/code``). A directory is treated as a project root when it
contains a ``.cursor/`` directory or a ``.cursorrules`` file. Discovery is
bounded (``max_depth``) and skips dependency/build/VCS noise so it stays fast
and deterministic.
"""

from __future__ import annotations

from pathlib import Path

# Directories that never contain a migratable repo root worth descending into.
_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "vendor", "__pycache__",
    ".venv", "venv", "env", "dist", "build", ".next", ".nuxt", ".cache",
    ".idea", ".vscode", ".gradle", "target", ".tox", ".mypy_cache",
    ".ruff_cache", ".pytest_cache", "coverage", ".terraform",
})


def is_project_root(directory: Path) -> bool:
    """True when a directory holds Cursor configuration worth migrating."""
    return (directory / ".cursor").is_dir() or (directory / ".cursorrules").is_file()


def find_project_roots(root: Path, max_depth: int = 4) -> list[Path]:
    """Return every Cursor-configured directory under ``root`` (deduped, sorted).

    Descends up to ``max_depth`` levels below ``root`` (``root`` itself is
    depth 0). Hidden directories and known build/VCS folders are not traversed.
    A found root is still traversed so monorepo subpackages with their own
    ``.cursorrules`` are also discovered.
    """
    root = root.resolve()
    found: set[Path] = set()

    def walk(directory: Path, depth: int) -> None:
        if is_project_root(directory):
            found.add(directory)
        if depth >= max_depth:
            return
        try:
            children = sorted(directory.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            if child.name in _SKIP_DIRS or child.name.startswith("."):
                continue
            walk(child, depth + 1)

    if root.is_dir():
        walk(root, 0)
    return sorted(found)
