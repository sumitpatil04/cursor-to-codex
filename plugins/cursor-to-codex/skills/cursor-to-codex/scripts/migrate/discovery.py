"""Discover Cursor-configured repositories beneath a root directory.

Powers ``--scan-root``: a single invocation can migrate every repo under a
folder (e.g. ``~/code``). A directory is treated as a project root when it
contains a ``.cursor/`` directory or a ``.cursorrules`` file. Discovery is
bounded (``max_depth``) and skips dependency/build/VCS noise so it stays fast
and deterministic.
"""

from __future__ import annotations

import os
from pathlib import Path

# Directories that never contain a migratable repo root worth descending into.
_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "vendor", "__pycache__",
    ".venv", "venv", "env", "dist", "build", ".next", ".nuxt", ".cache",
    ".idea", ".vscode", ".gradle", "target", ".tox", ".mypy_cache",
    ".ruff_cache", ".pytest_cache", "coverage", ".terraform",
})

# Extra heavy, non-code dirs to skip when scanning a whole home directory.
MACHINE_SKIP_DIRS = frozenset({
    "Library", "Applications", "Music", "Movies", "Pictures", "Public",
    ".Trash", ".cursor", ".codex", ".npm", ".cargo", ".rustup", ".gem",
    ".m2", ".cocoapods", "go",
})


def is_project_root(directory: Path) -> bool:
    """True when a directory holds Cursor configuration worth migrating."""
    return (directory / ".cursor").is_dir() or (directory / ".cursorrules").is_file()


def find_project_roots(
    root: Path,
    max_depth: int = 4,
    extra_skip: frozenset[str] = frozenset(),
) -> list[Path]:
    """Return every Cursor-configured directory under ``root`` (deduped, sorted).

    Descends up to ``max_depth`` levels below ``root`` (``root`` itself is
    depth 0). Hidden directories, known build/VCS folders, and any name in
    ``extra_skip`` are not traversed. A found root is still traversed so
    monorepo subpackages with their own ``.cursorrules`` are also discovered.
    """
    root = root.resolve()
    skip = _SKIP_DIRS | extra_skip
    found: set[Path] = set()

    def walk(path_str: str, depth: int) -> None:
        # One scandir pass per directory detects Cursor config AND collects
        # traversable subdirs, avoiding the extra stat() calls that make a
        # machine-wide scan slow on cloud-synced home directories.
        has_cursor = False
        subdirs: list[str] = []
        try:
            with os.scandir(path_str) as entries:
                for entry in entries:
                    name = entry.name
                    if name == ".cursorrules":
                        has_cursor = True
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if not is_dir:
                        continue
                    if name == ".cursor":
                        has_cursor = True
                        continue
                    if name in skip or name.startswith("."):
                        continue
                    subdirs.append(entry.path)
        except OSError:
            return
        if has_cursor:
            found.add(Path(path_str))
        if depth >= max_depth:
            return
        for sub in subdirs:
            walk(sub, depth + 1)

    if root.is_dir():
        walk(str(root), 0)
    return sorted(found)
