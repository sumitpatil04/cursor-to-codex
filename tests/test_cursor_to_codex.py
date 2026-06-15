"""Tests for the cursor-to-codex migrator (stdlib unittest; pytest-compatible)."""

from __future__ import annotations

import json
import sys
import tomllib
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / (
    "plugins/cursor-to-codex/skills/cursor-to-codex/scripts"
)
sys.path.insert(0, str(SCRIPTS))

import cli  # noqa: E402
from migrate import (  # noqa: E402
    MigrationContext,
    hooks,
    instructions,
    mcp,
    notices,
    rules,
    skills,
    trust,
)
from migrate.rules import dir_prefix, is_slash_router  # noqa: E402
from utils import envfile, frontmatter, paths  # noqa: E402
from utils.report import Report  # noqa: E402
from utils.toml_writer import render_mcp_server  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project_ctx(root: Path, dry_run: bool = False) -> MigrationContext:
    return MigrationContext(paths.project_scope(root), Report(), dry_run=dry_run)


class FrontmatterClassification(unittest.TestCase):
    def test_classify(self) -> None:
        self.assertEqual(frontmatter.classify_rule({"alwaysApply": True}), "always")
        self.assertEqual(frontmatter.classify_rule({"globs": "src/**"}), "glob")
        self.assertEqual(frontmatter.classify_rule({"description": "x"}), "agent")
        self.assertEqual(frontmatter.classify_rule({}), "manual")

    def test_globs_list_forms(self) -> None:
        meta, _ = frontmatter.split_frontmatter('---\nglobs: a.ts, b.ts\n---\nbody\n')
        self.assertEqual(frontmatter.as_list(meta["globs"]), ["a.ts", "b.ts"])
        meta2, _ = frontmatter.split_frontmatter('---\nglobs:\n  - a.ts\n  - b.ts\n---\n')
        self.assertEqual(frontmatter.as_list(meta2["globs"]), ["a.ts", "b.ts"])

    def test_dir_prefix(self) -> None:
        self.assertEqual(dir_prefix("src/**/*.ts"), "src")
        self.assertEqual(dir_prefix("src/api/**"), "src/api")
        self.assertIsNone(dir_prefix("*.ts"))
        self.assertIsNone(dir_prefix("**/*.ts"))


class TomlWriter(unittest.TestCase):
    def test_render_roundtrips(self) -> None:
        block = render_mcp_server("fs", {
            "command": "npx", "args": ["-y", "s"],
            "env": {"A": "1"}, "env_vars": ["TOK"],
        })
        parsed = tomllib.loads(block)
        self.assertEqual(parsed["mcp_servers"]["fs"]["command"], "npx")
        self.assertEqual(parsed["mcp_servers"]["fs"]["env_vars"], ["TOK"])
        self.assertEqual(parsed["mcp_servers"]["fs"]["env"]["A"], "1")


class McpConversion(unittest.TestCase):
    def test_stdio_http_sse(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".cursor" / "mcp.json", json.dumps({"mcpServers": {
            "fs": {"command": "npx", "args": ["-y", "s"],
                   "env": {"TOK": "${TOK}", "LIT": "x"}, "timeout": 4500},
            "remote": {"type": "http", "url": "https://x/mcp",
                       "headers": {"Authorization": "Bearer ${KEY}", "H": "${R}", "S": "v"}},
            "old": {"type": "sse", "url": "https://x/sse"},
        }}))
        ctx = _project_ctx(root)
        mcp.run(ctx)
        cfg = tomllib.loads(ctx.scope.config_toml.read_text())
        servers = cfg["mcp_servers"]
        self.assertEqual(servers["fs"]["env_vars"], ["TOK"])
        self.assertEqual(servers["fs"]["env"], {"LIT": "x"})
        self.assertEqual(servers["fs"]["startup_timeout_sec"], 5)
        self.assertEqual(servers["remote"]["bearer_token_env_var"], "KEY")
        self.assertEqual(servers["remote"]["env_http_headers"], {"H": "R"})
        self.assertEqual(servers["remote"]["http_headers"], {"S": "v"})
        self.assertNotIn("old", servers)
        statuses = {r.item_name: r.status for r in ctx.report.rows}
        self.assertEqual(statuses["old"], "Not Added")

    def test_preserves_unrelated_config(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".codex" / "config.toml", "notify = [\"x\"]\n[projects.a]\ntrust = true\n")
        _write(root / ".cursor" / "mcp.json",
               json.dumps({"mcpServers": {"fs": {"command": "npx"}}}))
        ctx = _project_ctx(root)
        mcp.run(ctx)
        cfg = tomllib.loads(ctx.scope.config_toml.read_text())
        self.assertEqual(cfg["notify"], ["x"])
        self.assertTrue(cfg["projects"]["a"]["trust"])
        self.assertIn("fs", cfg["mcp_servers"])

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()


class HooksConversion(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_event_mapping(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".cursor" / "hooks.json", json.dumps({"version": 1, "hooks": {
            "afterShellExecution": [{"command": ".cursor/hooks/t.sh", "matcher": "x", "timeout": 5}],
            "beforeReadFile": [{"command": ".cursor/hooks/t.sh"}],
        }}))
        _write(root / ".cursor" / "hooks" / "t.sh", "echo hi\n")
        ctx = _project_ctx(root)
        hooks.run(ctx)
        data = json.loads(ctx.scope.hooks_json.read_text())
        self.assertTrue(data["_cursor_to_codex"])
        self.assertIn("PostToolUse", data["hooks"])
        self.assertEqual(data["hooks"]["PostToolUse"][0]["matcher"], "Bash")
        self.assertEqual(
            data["hooks"]["PostToolUse"][0]["hooks"][0]["command"], ".codex/hooks/t.sh")
        self.assertTrue((ctx.scope.hooks_dir / "t.sh").is_file())
        statuses = {r.item_name: r.status for r in ctx.report.rows}
        self.assertEqual(statuses["beforeReadFile"], "Not Added")

    def test_existing_user_hooks_not_clobbered(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".codex" / "hooks.json", json.dumps({"hooks": {"Stop": []}}))
        _write(root / ".cursor" / "hooks.json", json.dumps({"version": 1, "hooks": {
            "stop": [{"command": "echo done"}]}}))
        ctx = _project_ctx(root)
        hooks.run(ctx)
        # User file preserved; ours written alongside.
        self.assertEqual(json.loads(ctx.scope.hooks_json.read_text())["hooks"], {"Stop": []})
        alt = ctx.scope.hooks_json.with_name("hooks.cursor-to-codex.json")
        self.assertTrue(alt.is_file())


class Notices(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reports_ignore_and_environment(self) -> None:
        _write(self.root / ".cursorignore", "node_modules/\n.env\n")
        _write(self.root / ".cursorindexingignore", "dist/\n")
        _write(self.root / ".cursor" / "environment.json", '{"install": "npm i"}\n')
        ctx = _project_ctx(self.root)
        notices.run(ctx)
        rows = {r.item_name: r.status for r in ctx.report.rows}
        self.assertEqual(rows[".cursorignore"], "Not Added")
        self.assertEqual(rows[".cursorindexingignore"], "Not Added")
        self.assertEqual(rows[".cursor/environment.json"], "Not Added")
        self.assertEqual(len(ctx.report.manual_fixes), 3)
        # Never fabricates an unsupported .codexignore.
        self.assertFalse((self.root / ".codexignore").exists())

    def test_absent_emits_nothing(self) -> None:
        ctx = _project_ctx(self.root)
        notices.run(ctx)
        self.assertEqual(ctx.report.rows, [])
        self.assertEqual(ctx.report.manual_fixes, [])

    def test_idempotent_no_files_written(self) -> None:
        _write(self.root / ".cursorignore", "node_modules/\n")
        before = sorted(p for p in self.root.rglob("*") if p.is_file())
        ctx = _project_ctx(self.root)
        notices.run(ctx)
        notices.run(ctx)
        after = sorted(p for p in self.root.rglob("*") if p.is_file())
        self.assertEqual(before, after)


class EnvFileMerge(unittest.TestCase):
    def test_appends_missing_only(self) -> None:
        merged, added = envfile.merge_env("EXISTING=value\n", ["EXISTING", "NEW_TOKEN"])
        self.assertEqual(added, ["NEW_TOKEN"])
        self.assertIn("EXISTING=value", merged)
        self.assertIn("NEW_TOKEN=__SET_ME__", merged)
        self.assertEqual(merged.count("EXISTING="), 1)

    def test_idempotent(self) -> None:
        first, _ = envfile.merge_env("", ["API_KEY"])
        second, added = envfile.merge_env(first, ["API_KEY"])
        self.assertEqual(second, first)
        self.assertEqual(added, [])


class TrustEntries(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.home = tempfile.TemporaryDirectory()
        self.user_codex = Path(self.home.name) / ".codex"

    def tearDown(self) -> None:
        self.tmp.cleanup()
        self.home.cleanup()

    def _ctx(self, root: Path) -> MigrationContext:
        ctx = MigrationContext(paths.project_scope(root), Report())
        ctx.user_codex_dir = self.user_codex
        return ctx

    def test_writes_trust_entry(self) -> None:
        root = Path(self.tmp.name)
        trust.run(self._ctx(root))
        cfg = tomllib.loads((self.user_codex / "config.toml").read_text())
        self.assertEqual(cfg["projects"][str(root.resolve())]["trust_level"], "trusted")

    def test_unions_multiple_repos(self) -> None:
        import tempfile
        root1 = Path(self.tmp.name)
        tmp2 = tempfile.TemporaryDirectory()
        self.addCleanup(tmp2.cleanup)
        root2 = Path(tmp2.name)
        trust.run(self._ctx(root1))
        trust.run(self._ctx(root2))
        cfg = tomllib.loads((self.user_codex / "config.toml").read_text())
        self.assertIn(str(root1.resolve()), cfg["projects"])
        self.assertIn(str(root2.resolve()), cfg["projects"])

    def test_idempotent_rerun(self) -> None:
        root = Path(self.tmp.name)
        trust.run(self._ctx(root))
        before = (self.user_codex / "config.toml").read_bytes()
        trust.run(self._ctx(root))
        after = (self.user_codex / "config.toml").read_bytes()
        self.assertEqual(before, after)

    def test_preserves_manual_trust_outside_region(self) -> None:
        root = Path(self.tmp.name)
        self.user_codex.mkdir(parents=True)
        (self.user_codex / "config.toml").write_text(
            '[projects."/foo/bar"]\ntrust_level = "trusted"\n', encoding="utf-8")
        trust.run(self._ctx(root))
        cfg = tomllib.loads((self.user_codex / "config.toml").read_text())
        self.assertIn("/foo/bar", cfg["projects"])
        self.assertIn(str(root.resolve()), cfg["projects"])

    def test_global_scope_is_noop(self) -> None:
        ctx = MigrationContext(paths.global_scope(Path(self.home.name)), Report())
        ctx.user_codex_dir = self.user_codex
        trust.run(ctx)
        self.assertFalse((self.user_codex / "config.toml").exists())


class SecretRelocation(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.home = tempfile.TemporaryDirectory()
        self.user_codex = Path(self.home.name) / ".codex"

    def tearDown(self) -> None:
        self.tmp.cleanup()
        self.home.cleanup()

    def _ctx(self, root: Path) -> MigrationContext:
        ctx = MigrationContext(paths.project_scope(root), Report())
        ctx.user_codex_dir = self.user_codex
        return ctx

    def test_relocates_secrets_to_env(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".cursor" / "mcp.json", json.dumps({"mcpServers": {
            "remote": {"type": "http", "url": "https://x/mcp",
                       "headers": {"Authorization": "Bearer BEARERSECRET"}},
            "fs": {"command": "npx",
                   "env": {"API_KEY": "ENVSECRET", "AWS_REGION": "us-east-1"}},
        }}))
        ctx = self._ctx(root)
        mcp.run(ctx)
        cfg = tomllib.loads(ctx.scope.config_toml.read_text())
        self.assertEqual(cfg["mcp_servers"]["remote"]["bearer_token_env_var"], "REMOTE_TOKEN")
        self.assertEqual(cfg["mcp_servers"]["fs"]["env_vars"], ["API_KEY"])
        self.assertEqual(cfg["mcp_servers"]["fs"]["env"], {"AWS_REGION": "us-east-1"})
        env_text = (self.user_codex / ".env").read_text()
        self.assertIn("REMOTE_TOKEN=__SET_ME__", env_text)
        self.assertIn("API_KEY=__SET_ME__", env_text)
        # Never relocate the literal secret value to another on-disk file.
        self.assertNotIn("BEARERSECRET", env_text)
        self.assertNotIn("ENVSECRET", env_text)
        raw = ctx.scope.config_toml.read_text()
        self.assertNotIn("BEARERSECRET", raw)
        self.assertNotIn("ENVSECRET", raw)

    def test_secret_relocation_idempotent(self) -> None:
        root = Path(self.tmp.name)
        _write(root / ".cursor" / "mcp.json", json.dumps({"mcpServers": {
            "fs": {"command": "npx", "env": {"API_KEY": "ENVSECRET"}},
        }}))
        mcp.run(self._ctx(root))
        before = (self.user_codex / ".env").read_bytes()
        mcp.run(self._ctx(root))
        after = (self.user_codex / ".env").read_bytes()
        self.assertEqual(before, after)


class FrontmatterTrim(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_trims_to_name_and_description(self) -> None:
        _write(self.root / ".cursor" / "skills" / "myskill" / "SKILL.md",
               "---\nname: My Skill\ndescription: Does things\n"
               "version: 2\ntags: [a, b]\n---\nBody text here.\n")
        ctx = _project_ctx(self.root)
        skills.run(ctx)
        dst = self.root / ".agents" / "skills" / "myskill" / "SKILL.md"
        meta, body = frontmatter.split_frontmatter(dst.read_text())
        self.assertEqual(meta.get("name"), "My Skill")
        self.assertEqual(meta.get("description"), "Does things")
        self.assertNotIn("version", meta)
        self.assertNotIn("tags", meta)
        self.assertIn("Body text here.", body)

    def test_trim_idempotent(self) -> None:
        _write(self.root / ".cursor" / "skills" / "myskill" / "SKILL.md",
               "---\nname: My Skill\ndescription: Does things\nversion: 2\n---\nBody.\n")
        skills.run(_project_ctx(self.root))
        dst = self.root / ".agents" / "skills" / "myskill" / "SKILL.md"
        before = dst.read_bytes()
        skills.run(_project_ctx(self.root))
        self.assertEqual(dst.read_bytes(), before)


class SlashRouter(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_detects_router(self) -> None:
        self.assertTrue(is_slash_router(
            "When the user's message starts with `/foo`:\n"
            "1. Read the skill file at `.cursor/skills/foo/SKILL.md`\n"))
        self.assertFalse(is_slash_router("Always prefer early returns and small functions."))

    def test_router_is_skipped(self) -> None:
        _write(self.root / ".cursor" / "rules" / "foo.mdc",
               "---\nalwaysApply: true\n---\n"
               "When the user's message starts with `/foo`:\n"
               "1. Read the skill file at `.cursor/skills/foo/SKILL.md`\n2. Follow it.\n")
        ctx = _project_ctx(self.root)
        rs = rules.collect(ctx)
        self.assertEqual(len(rs.router), 1)
        self.assertEqual(len(rs.always), 0)
        instructions.run(ctx, rs)
        rules.write_skill_rules(ctx, rs)
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertFalse((self.root / ".agents" / "skills" / "foo" / "SKILL.md").exists())
        statuses = [(r.item_name, r.status) for r in ctx.report.rows]
        self.assertIn(("foo", "Not Added"), statuses)


class SizeGuard(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_oversized_agents_md_warns(self) -> None:
        big = "x" * (paths.AGENTS_MD_MAX_BYTES + 1024)
        _write(self.root / ".cursor" / "rules" / "big.mdc",
               f"---\nalwaysApply: true\n---\n{big}\n")
        ctx = _project_ctx(self.root)
        instructions.run(ctx, rules.collect(ctx))
        self.assertIn("project_doc_max_bytes", " ".join(ctx.report.manual_fixes))
        statuses = [(r.item_type, r.item_name, r.status) for r in ctx.report.rows]
        self.assertIn(("Instructions", "AGENTS.md", "Check before using"), statuses)

    def test_small_agents_md_no_warning(self) -> None:
        _write(self.root / ".cursor" / "rules" / "a.mdc",
               "---\nalwaysApply: true\n---\nshort body\n")
        ctx = _project_ctx(self.root)
        instructions.run(ctx, rules.collect(ctx))
        self.assertNotIn("project_doc_max_bytes", " ".join(ctx.report.manual_fixes))


class EndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.home = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.user_codex = Path(self.home.name) / ".codex"
        _write(self.root / ".cursorrules", "legacy\n")
        _write(self.root / ".cursor" / "rules" / "a.mdc",
               "---\nalwaysApply: true\n---\nAlways body.\n")
        _write(self.root / ".cursor" / "rules" / "g.mdc",
               "---\nglobs: src/**/*.ts\n---\nGlob body.\n")
        _write(self.root / ".cursor" / "commands" / "review.md", "# Review\nDo it.\n")
        _write(self.root / ".cursor" / "mcp.json",
               json.dumps({"mcpServers": {"fs": {"command": "npx"}}}))

    def tearDown(self) -> None:
        self.tmp.cleanup()
        self.home.cleanup()

    def _run(self, *extra: str) -> int:
        return cli.main([
            "--scope", "project", "--root", str(self.root),
            "--user-codex-dir", str(self.user_codex), *extra,
        ])

    def test_command_becomes_skill(self) -> None:
        self._run()
        skill = self.root / ".agents" / "skills" / "review" / "SKILL.md"
        self.assertTrue(skill.is_file())
        meta, _ = frontmatter.split_frontmatter(skill.read_text())
        self.assertEqual(meta["name"], "review")
        self.assertEqual(meta["description"], "Review")

    def test_nested_agents_md(self) -> None:
        self._run()
        self.assertTrue((self.root / "src" / "AGENTS.md").is_file())
        self.assertIn("Always body.", (self.root / "AGENTS.md").read_text())

    def test_trust_written_to_user_codex(self) -> None:
        self._run()
        cfg = tomllib.loads((self.user_codex / "config.toml").read_text())
        self.assertEqual(cfg["projects"][str(self.root.resolve())]["trust_level"], "trusted")

    def test_validate_target_passes(self) -> None:
        rc = self._run("--validate-target")
        self.assertEqual(rc, 0)

    def test_idempotent_rerun(self) -> None:
        self._run()
        files = sorted(p for p in self.root.rglob("*") if p.is_file() and ".cursor" not in p.parts)
        before = {p: p.read_bytes() for p in files}
        self._run()
        after = {p: p.read_bytes() for p in files}
        self.assertEqual(before, after)

    def test_dry_run_writes_nothing(self) -> None:
        self._run("--dry-run")
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertFalse((self.root / ".codex").exists())
        self.assertFalse((self.root / ".agents").exists())
        self.assertFalse((self.user_codex / "config.toml").exists())


if __name__ == "__main__":
    unittest.main()
