"""Append-only merge of placeholder keys into a ``.env`` file.

Used to relocate secret *names* (never values) discovered in Cursor config
into ``~/.codex/.env``. Existing lines are preserved verbatim so a real value
the user already pasted is never overwritten.
"""

from __future__ import annotations


def _existing_keys(text: str) -> set[str]:
    keys: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        keys.add(stripped.split("=", 1)[0].strip())
    return keys


def merge_env(existing_text: str, keys: list[str]) -> tuple[str, list[str]]:
    """Append ``KEY=__SET_ME__`` for each KEY not already defined.

    Returns ``(merged_text, newly_added_keys)``. Idempotent: re-running with
    keys that already exist yields the original text and an empty added list.
    """
    present = _existing_keys(existing_text)
    added: list[str] = []
    additions: list[str] = []
    for key in keys:
        if key in present or key in added:
            continue
        added.append(key)
        additions.append(f"{key}=__SET_ME__")
    if not additions:
        return existing_text, []
    text = existing_text
    if text and not text.endswith("\n"):
        text += "\n"
    text += "\n".join(additions) + "\n"
    return text, added
