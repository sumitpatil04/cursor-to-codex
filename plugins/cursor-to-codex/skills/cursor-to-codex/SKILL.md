---
name: cursor-to-codex
description: Use when migrating a repository or a user's global configuration from Cursor to Codex. Converts .cursor/rules/*.mdc, .cursorrules, .cursor/skills, .cursor/commands, .cursor/mcp.json, and .cursor/hooks.json into Codex artifacts (AGENTS.md, .agents/skills, .codex/config.toml, .codex/hooks.json). Trigger on "migrate Cursor to Codex", "move my Cursor config", "convert .cursor to Codex".
---

# Cursor to Codex migration

Migrate a repo's (and optionally the user's global) Cursor configuration into the
equivalent Codex artifacts. This is a **one-time** migration per repository: once
you cut over, `.codex/` + `AGENTS.md` + `.agents/skills/` become the source of
truth and `.cursor/` can be retired.

Deep mapping details, edge cases, and the docs-checked date live in
[references/differences.md](references/differences.md). Read it before resolving
any `Check before using` item.

## Autonomy

- Run the migration **without** asking for confirmation on each file; it never
  deletes `.cursor/` and only appends/replaces clearly marked managed regions.
- Never overwrite user content outside the managed markers in `AGENTS.md` or
  `.codex/config.toml`. Never delete the original Cursor files.
- Do the work, then report what landed and what needs human review.

## Migration order

Run the bundled CLI; it performs these conversions in order, for the project
scope (`./`) and the global scope (`~/`) when each has Cursor config:

1. **Instructions** — `.cursorrules` + `alwaysApply` rules -> root `AGENTS.md`
   managed region. Directory-scoped `globs` rules -> nested `AGENTS.md`.
2. **Rules** — agent-requested / manual rules -> Codex skills under
   `.agents/skills/<name>/`.
3. **Skills** — `.cursor/skills/<name>/` -> `.agents/skills/<name>/` (support
   files copied; `disable-model-invocation` -> `allow_implicit_invocation: false`).
4. **Commands** — `.cursor/commands/*.md` -> one-file skills (`$name`).
5. **MCP** — `.cursor/mcp.json` -> `.codex/config.toml` `[mcp_servers.*]`.
   Inline secrets (a literal `Authorization: Bearer <token>` header, or an env
   value whose key looks secret like `*_TOKEN` / `API_KEY`) are **relocated**:
   the value is dropped from `config.toml`, a `bearer_token_env_var` / `env_vars`
   reference is written instead, and a `KEY=__SET_ME__` placeholder (never the
   real value) is appended to `~/.codex/.env`.
6. **Hooks** — `.cursor/hooks.json` -> `.codex/hooks.json` (scripts copied).
7. **Notices** — detect surfaces Codex cannot consume (`.cursorignore`,
   `.cursorindexingignore`, `.cursor/environment.json`) and report them as
   `Not Added` with a manual note. No Codex file is written for these, and no
   `.codexignore` is fabricated. Cursor editor/app settings are intentionally
   not migrated (Codex is an agent, not an editor).
8. **Trust** (project scope only) — add the repo to a managed `projects` region
   in `~/.codex/config.toml` (`trust_level = "trusted"`). Codex ignores a repo's
   `.codex/config.toml`, hooks, and rules until it is trusted. Entries accumulate
   across repos; manual trust entries outside the managed region are preserved.
9. **History** (opt-in, `--with-history`, project scope only) — locate this
   repo's Cursor chat transcripts under
   `~/.cursor/projects/<encoded-path>/agent-transcripts/` and write a
   deterministic index to `.codex/cursor-history-index.md` (newest first, with a
   first-prompt snippet). The CLI does **not** summarize (it has no LLM) — after
   the run, open the listed transcripts, distill durable project knowledge into
   `AGENTS.md` (or Codex memory) per the "How to distill" block, then delete the
   index. Raw transcripts are never modified.

### Multiple repositories

Two ways to migrate more than the current repo:

- `--scan-root <dir>` — discover and migrate **every** Cursor-configured repo
  beneath a directory (bounded by `--max-depth`, default 4).
- `--scan-machine` — discover and migrate **every** Cursor repo anywhere under
  the user's home directory (machine-wide; default depth 5, heavy non-code dirs
  like `Library`/`Applications` skipped). The home dir's own `~/.cursor` is left
  to the global scope, not migrated as a project.

Both modes are filesystem scans (a directory qualifies when it contains
`.cursor/` or `.cursorrules`); they do **not** rely on Cursor's
`~/.cursor/projects/` registry, whose folder names cannot be reliably decoded
back to real paths. Because machine-wide migration **writes** into every repo it
finds, always **preview first**: run `--scan-machine --scan-only` (just lists
repos), then `--scan-machine --dry-run`, then the real run.

During any multi-repo run, MCP servers defined in more than one repo are
flagged: identical definitions are reported as candidates to hoist into the
global `~/.codex/config.toml`; divergent definitions are flagged for review.
This dedup is **report-only** — it never mutates the global config automatically.

Slash-command **router** rules (those that only do "when the user's message
starts with `/x`, read the skill file …") are skipped — Codex skills self-route
by description, so the router adds nothing. Copied skill `SKILL.md` frontmatter
is trimmed to `name` + `description` (Codex ignores the rest). If the root
`AGENTS.md` exceeds Codex's `project_doc_max_bytes` (32 KiB) it is flagged
`Check before using`.

## Commands

Resolve the bundled script path (relative to this SKILL.md):

```bash
SCRIPT="$(dirname "$0")/scripts/cursor-to-codex.py"   # or pass the full path
```

In-session fix loop (run from the repo root):

```bash
# 1. Inventory what exists (writes nothing)
python3 scripts/cursor-to-codex.py --scan-only

# 2. Preview the conversion (writes nothing)
python3 scripts/cursor-to-codex.py --dry-run

# 3. Migrate for real (project + global where present)
python3 scripts/cursor-to-codex.py

# 4. Fix any "## MANUAL MIGRATION REQUIRED" notes, then re-run safely
python3 scripts/cursor-to-codex.py        # idempotent: no-op if nothing changed

# 5. Confirm the output is well-formed
python3 scripts/cursor-to-codex.py --validate-target
```

Migrate every repo under a directory, and optionally index chat history:

```bash
# Discover + migrate all Cursor-configured repos under ~/code
python3 scripts/cursor-to-codex.py --scan-root ~/code

# Machine-wide: preview every Cursor repo on the machine, then migrate
python3 scripts/cursor-to-codex.py --scan-machine --scan-only
python3 scripts/cursor-to-codex.py --scan-machine --dry-run
python3 scripts/cursor-to-codex.py --scan-machine

# Also index Cursor chat transcripts for distillation (project scope)
python3 scripts/cursor-to-codex.py --with-history
```

Useful flags: `--scope project|global|both` (default `both`), `--root <dir>`
(project root), `--scan-root <dir>` / `--scan-machine` (+ `--max-depth N`) for
multi-repo, `--with-history` to index chat transcripts, and the advanced
`--source <.cursor> --target <.codex>` pair.

## Report contract

After a run, present the per-scope status table exactly as the CLI prints it:

| Status | Item | Notes |
| --- | --- | --- |
| `Added` | `<Type>` name | What landed |
| `Check before using` | `<Type>` name | Lossy mapping to review |
| `Not Added` | `<Type>` name | No Codex equivalent |

- `Added` — migrated cleanly; usable as-is.
- `Check before using` — migrated but semantics differ (globs, hooks, HTTP MCP,
  disabled implicit invocation); a human must verify.
- `Not Added` — no Codex equivalent (SSE MCP, `beforeReadFile` hooks, ignore
  files, `environment.json`, Cursor editor/app settings, slash-command router
  rules); re-create manually if needed.
- Relocated secrets appear as `Check before using` `Secret` rows; paste the real
  value into `~/.codex/.env` and ensure it is exported into Codex's environment.
- With `--with-history`, a `History` row reports the indexed transcript count;
  cross-repo MCP dedup candidates (from `--scan-root`) appear as manual notes.

The same content is written to `.codex/cursor-to-codex-report.txt`.

## After migrating

1. Resolve every `Check before using` row using `references/differences.md`.
2. Review and trust hooks with `/hooks` (hooks are enabled by default in Codex).
3. If you ran `--with-history`, distill `.codex/cursor-history-index.md` into
   `AGENTS.md` / memory, then delete the index.
4. Restart Codex so it picks up new skills, config, and hooks.
5. Once verified, you may retire `.cursor/` (this tool never deletes it).
