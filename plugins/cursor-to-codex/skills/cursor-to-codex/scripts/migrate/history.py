"""Index Cursor chat transcripts so an agent can distill them into Codex context.

Cursor stores per-workspace agent transcripts under
``~/.cursor/projects/<encoded-path>/agent-transcripts/<uuid>/<uuid>.jsonl``,
where ``<encoded-path>`` is the workspace's absolute path with the leading
slash dropped and every ``/`` replaced by ``-``.

This module is deterministic and LLM-free: it only *locates and indexes* the
transcripts (newest first, with a best-effort first-prompt snippet) into a
managed markdown file. The actual summarization is left to the agent running
the skill (see the "How to distill" block in the generated index) so the CLI
stays dependency-free and reproducible.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

from utils.report import ADDED

from migrate import MigrationContext

INDEX_NAME = "cursor-history-index.md"
_SNIPPET_MAX = 100


def encode_project_dir(repo_root: Path) -> str:
    """Encode an absolute repo path the way Cursor names its project folder."""
    return str(repo_root.resolve()).lstrip("/").replace("/", "-")


def transcripts_root(repo_root: Path, cursor_home: Path) -> Path:
    return cursor_home / "projects" / encode_project_dir(repo_root) / "agent-transcripts"


def locate_transcripts(repo_root: Path, cursor_home: Path) -> list[Path]:
    """Return transcript ``*.jsonl`` files for a repo, newest first."""
    root = transcripts_root(repo_root, cursor_home)
    if not root.is_dir():
        return []
    files = [p for p in root.glob("*/*.jsonl") if p.is_file()]
    return sorted(files, key=lambda p: (-p.stat().st_mtime, p.name))


def run(ctx: MigrationContext) -> None:
    if not ctx.with_history or ctx.scope.name == "global":
        return
    transcripts = locate_transcripts(ctx.scope.base_dir, ctx.cursor_home)
    if not transcripts:
        return
    index_path = ctx.scope.codex_dir / INDEX_NAME
    ctx.write_text(index_path, _render_index(transcripts))
    ctx.report.add(ctx.scope.name, ADDED, "History", f"{len(transcripts)} transcript(s)",
                   f"Indexed to .codex/{INDEX_NAME} for distillation.")
    ctx.report.manual(
        f"Cursor chat history indexed at .codex/{INDEX_NAME}. Open the listed "
        "transcripts, distill durable project knowledge into AGENTS.md (or Codex "
        "memory), then delete the index. The raw transcripts are never modified."
    )


def _render_index(transcripts: list[Path]) -> str:
    lines = [
        "# Cursor chat history index",
        "",
        "Deterministic index of this repo's Cursor agent transcripts, newest "
        "first. The migrator does **not** summarize them (it has no LLM); this "
        "file is the hand-off for the agent running the migration skill.",
        "",
        "## How to distill",
        "",
        "1. Skim the newest / largest transcripts below (they hold the most "
        "accumulated context).",
        "2. Extract durable facts only: architecture decisions, conventions, "
        "gotchas, environment quirks, recurring tasks — not one-off chatter.",
        "3. Write them into `AGENTS.md` (or Codex memory) as concise bullets.",
        "4. Delete this index once distilled; transcripts stay untouched at the "
        "paths below.",
        "",
        "## Transcripts",
        "",
        "| # | Last active | Size | Transcript | First prompt |",
        "| --- | --- | --- | --- | --- |",
    ]
    for i, path in enumerate(transcripts, start=1):
        stat = path.stat()
        date = _dt.datetime.fromtimestamp(stat.st_mtime, tz=_dt.UTC).strftime("%Y-%m-%d")
        size = _human_size(stat.st_size)
        snippet = _first_user_snippet(path) or "_(no preview)_"
        lines.append(f"| {i} | {date} | {size} | `{path}` | {snippet} |")
    lines.append("")
    return "\n".join(lines)


def _human_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _first_user_snippet(path: Path) -> str:
    """Best-effort first real user prompt, single-lined and truncated."""
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("role") != "user":
                    continue
                text = _extract_text(obj.get("message"))
                if text:
                    return _clean(text)
    except OSError:
        pass
    return ""


def _extract_text(message: object) -> str:
    if isinstance(message, str):
        return message
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = str(block.get("text", "")).strip()
                    # Skip system/attachment wrappers (XML-ish prefixes).
                    if text and not text.startswith("<"):
                        return text
    return ""


def _clean(text: str) -> str:
    flat = " ".join(text.split())
    flat = flat.replace("|", "\\|")
    if len(flat) > _SNIPPET_MAX:
        flat = flat[:_SNIPPET_MAX].rstrip() + "…"
    return flat
