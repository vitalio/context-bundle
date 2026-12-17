#!/usr/bin/env python3
"""Compiled AGENTS.md block format, spec discovery, and package overlay tests for context-bundle."""
import contextlib
import importlib
import io
import unittest

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestAgentsMd(AgentsBundleTestCase):
    SPEC = "bundle vitalio/agents-rules:core\nif role=work\n    rule vitalio/agents-rules:role/execute\n"
    FILES = {
        ("vitalio/agents-rules", "agents/core/core.bundle"): "rule core/start",
        ("vitalio/agents-rules", "agents/core/start.md"): "# Description: Start\n- Start <!-- note --> rule",
    }

    def _block(self, mod, files=None, spec=None):
        return mod.CompiledBlock(
            {"source": ".context.bundle", "sha256": "abc"},
            self.SPEC if spec is None else spec,
            dict(self.FILES) if files is None else files,
        )

    def test_compiled_block_round_trip(self):
        mod = self._load_bundle_module()
        text = mod.render_compiled_block(self._block(mod))
        parsed = mod.parse_compiled_block(text)
        self.assertEqual(parsed.attrs, {"source": ".context.bundle", "sha256": "abc"})
        self.assertEqual(parsed.spec_text, self.SPEC.strip("\n"))
        self.assertEqual(parsed.files, self.FILES)
        self.assertEqual(mod.render_compiled_block(parsed), text)
        self.assertIsNone(mod.parse_compiled_block("# Plain AGENTS.md\n"))

    def test_replace_preserves_user_sections_across_recompiles(self):
        mod = self._load_bundle_module()
        block1 = mod.render_compiled_block(self._block(mod))
        block2 = mod.render_compiled_block(self._block(mod, files={}))
        doc = "# Project\n\nUser rules.\n"
        once = mod.replace_compiled_block(doc, block1)
        self.assertEqual(once, doc + "\n" + block1 + "\n")
        twice = mod.replace_compiled_block(once + "\n## Tail\nMore.\n", block2)
        self.assertEqual(twice.count("<!-- context:compiled v1"), 1)
        self.assertEqual(mod.parse_compiled_block(twice).files, {})
        self.assertEqual(mod.strip_compiled_block(twice), "# Project\n\nUser rules.\n\n## Tail\nMore.\n")
        self.assertEqual(mod.replace_compiled_block("", block1), block1 + "\n")
        self.assertEqual(mod.strip_compiled_block(block1 + "\n"), "")
        self.assertEqual(mod.strip_compiled_block(doc), doc)

    def test_compiled_block_digest_ignores_user_sections(self):
        mod = self._load_bundle_module()
        block = mod.render_compiled_block(self._block(mod))
        d1 = mod.compiled_block_digest("# A\n\n" + block + "\n")
        self.assertEqual(d1, mod.compiled_block_digest("# B\n\n" + block + "\nmore\n"))
        self.assertNotEqual(d1, mod.compiled_block_digest(mod.render_compiled_block(self._block(mod, files={}))))
        self.assertIsNone(mod.compiled_block_digest("# A\n"))

    def test_malformed_blocks_fail_explicitly(self):
        mod = self._load_bundle_module()
        block = mod.render_compiled_block(self._block(mod))
        open_line = block.splitlines()[0]
        close = mod.COMPILED_CLOSE
        cases = {
            "unterminated block": (open_line + "\n<!-- context:spec\nx\n-->\n", "malformed compiled block"),
            "duplicate block": (block + "\n" + block, "malformed compiled block"),
            "stray close": ("text\n" + close + "\n", "malformed compiled block"),
            "stray line": (open_line + "\nstray\n" + close, "unexpected line"),
            "missing spec": (open_line + "\n" + close, "has no spec section"),
            "unsupported version": ("<!-- context:compiled v9 -->\n<!-- context:spec\nx\n-->\n" + close, "unsupported compiled block format v9"),
            "unterminated section": (open_line + "\n<!-- context:rule a/b agents/x.md -->\nbody\n" + close, "unterminated section"),
            "kind mismatch": (open_line + "\n<!-- context:spec\nx\n-->\n<!-- context:rule a/b agents/x.bundle -->\nb\n<!-- /context:rule -->\n" + close, "section kind does not match"),
        }
        for name, (text, needle) in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(SystemExit) as cm:
                    mod.parse_compiled_block(text)
                self.assertIn(needle, str(cm.exception))

    def test_reserved_markers_and_escaping_paths_rejected(self):
        mod = self._load_bundle_module()
        cases = {
            "rule with reserved marker": ({("a/b", "agents/x.md"): "x\n<!-- /context:rule -->"}, None, "reserved marker"),
            "rule with block close line": ({("a/b", "agents/x.md"): "x\n<!-- /context:compiled -->"}, None, "reserved marker"),
            "bundle with comment close": ({("a/b", "agents/x.bundle"): "rule y -->"}, None, "'-->'"),
            "spec with comment close": ({}, "cmd echo -->", "'-->'"),
            "parent segment": ({("a/b", "agents/../x.md"): "x"}, None, "invalid embedded file path"),
            "parent slug": ({("../b", "agents/x.md"): "x"}, None, "invalid embedded file path"),
            "outside agents": ({("a/b", "src/x.md"): "x"}, None, "invalid embedded file path"),
        }
        for name, (files, spec, needle) in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(SystemExit) as cm:
                    mod.render_compiled_block(self._block(mod, files=files, spec=spec))
                self.assertIn(needle, str(cm.exception))
        with self.subTest(case="inline marker mentions round-trip"):
            inline = {("a/b", "agents/x.md"): "Use `<!-- context:compiled v1 -->` blocks.\n<!-- /context:compiled --> inline"}
            text = mod.render_compiled_block(self._block(mod, files=inline))
            self.assertEqual(mod.parse_compiled_block(text).files, inline)

    def test_materialize_packages_writes_overlay_tree(self):
        mod = self._load_bundle_module()
        root = self.tmp / "overlay"
        mod.materialize_packages(self._block(mod), root)
        start = root / "vitalio/agents-rules/agents/core/start.md"
        self.assertEqual(start.read_text(encoding="utf-8"), self.FILES[("vitalio/agents-rules", "agents/core/start.md")] + "\n")
        self.assertTrue((root / "vitalio/agents-rules/agents/core/core.bundle").is_file())


class TestCompiledSource(AgentsBundleTestCase):
    SPEC = "bundle vitalio/agents-rules\nfile AGENTS.md\n"

    def test_compiled_agents_md_matches_spec_bundle_offline(self):
        mod = self._load_bundle_module()
        spec = self.tmp / ".context.bundle"
        spec.write_text(self.SPEC, encoding="utf-8")
        self._write_compiled(mod, self.SPEC, source_sha=mod.file_sha256(spec))
        online = self._run([str(SCRIPT), "--plain", "-f", ".context.bundle", "role=execute"], cwd=str(self.tmp))
        self._assert_ok(online)
        for role, needle in (("execute", "Role (Executor)"), ("audit", "Role (Auditor)")):
            with self.subTest(role=role):
                r = self._run([str(SCRIPT), "--plain", f"role={role}"], cwd=str(self.tmp), env=self._offline_env())
                self._assert_ok(r)
                self.assertEqual(r.stdout.count(needle), 1)
                self.assertEqual(r.stdout.count("<!-- context:"), 0)
                self.assertEqual(r.stdout.count("===== $ cat AGENTS.md =====\n# Project\n\nUser rules.\n"), 1)
                self.assertEqual(r.stderr.count("stale"), 0)
                if role == "execute":
                    self.assertEqual(r.stdout, online.stdout)

    def test_file_option_selects_bundle_source(self):
        mod = self._load_bundle_module()
        (self.tmp / ".context.bundle").write_text("prompt from-spec\n", encoding="utf-8")
        (self.tmp / "custom.bundle").write_text("prompt from-custom\n", encoding="utf-8")
        self._write_compiled(mod, "prompt from-compiled\n", source_sha="0" * 64)
        cases = {
            (): ("from-compiled", 1),
            ("-f", "AGENTS.md"): ("from-compiled", 1),
            ("--file", ".context.bundle"): ("from-spec", 0),
            ("-f", "custom.bundle"): ("from-custom", 0),
        }
        for args, (needle, n_stale) in cases.items():
            with self.subTest(args=args):
                r = self._run([str(SCRIPT), "--plain", *args], cwd=str(self.tmp))
                self._assert_ok(r)
                self.assertEqual(r.stdout.count(needle), 1)
                self.assertEqual(r.stderr.count("block is stale relative to .context.bundle"), n_stale)
        with self.subTest(case="missing file"):
            r = self._run([str(SCRIPT), "-f", "missing.bundle"], cwd=str(self.tmp))
            self.assertEqual(r.returncode, 2)
            self.assertIn("bundle source not found: missing.bundle", r.stderr)
        with self.subTest(case="-f combined with repeatable -b/--bundle overlays onto selected source"):
            extra_b = self.tmp / "overlay_extra.bundle"
            extra_b.write_text("prompt from-overlay-extra\n", encoding="utf-8")
            r_comp = self._run(
                [str(SCRIPT), "-f", "AGENTS.md", "-b", str(extra_b)],
                cwd=str(self.tmp),
            )
            self._assert_ok(r_comp)
            _n1, frags_comp = self._extract_fragments(r_comp.stdout)
            prompt_frags = [f for f in frags_comp if f[0].get("kind") == "prompt"]
            self.assertEqual(len(prompt_frags), 1)
            self.assertIn("from-compiled\n\nfrom-overlay-extra", prompt_frags[0][1])

            r_spec = self._run(
                [str(SCRIPT), "-f", ".context.bundle", "--bundle", str(extra_b)],
                cwd=str(self.tmp),
            )
            self._assert_ok(r_spec)
            self.assertIn("from-spec\n\nfrom-overlay-extra", r_spec.stdout)
        with self.subTest(case="no source"):
            (self.tmp / ".context.bundle").unlink()
            (self.tmp / "AGENTS.md").write_text("# Only user\n", encoding="utf-8")
            r = self._run([str(SCRIPT)], cwd=str(self.tmp))
            self.assertEqual(r.returncode, 2)
            self.assertIn(".context.bundle not found", r.stderr)

    def test_standalone_agents_md_spec_discovery_and_overlay(self):
        am_mod = importlib.import_module("src.agents_md")
        pkg_mod = importlib.import_module("src.packages")
        self.assertIsNone(am_mod.find_spec_file(self.tmp))
        self.assertIsNone(am_mod._default_spec_file(self.tmp))
        spec = self.tmp / ".context.bundle"
        spec.write_text("prompt hi\n", encoding="utf-8")
        self.assertEqual(am_mod.find_spec_file(self.tmp), spec.resolve())
        self.assertEqual(am_mod._default_spec_file(self.tmp), (spec.resolve(), None))
        mod = self._load_bundle_module()
        agents = self._write_compiled(mod, self.SPEC, source_sha=am_mod.file_sha256(spec))
        found = am_mod._default_spec_file(self.tmp)
        self.assertIsNotNone(found)
        self.assertEqual(found[0], agents.resolve())
        self.assertIsNotNone(found[1])
        overlay = am_mod._open_compiled_overlay(found[1])
        try:
            resolved_pkg = pkg_mod._resolve_package_dir("vitalio/agents-rules")
            self.assertTrue((resolved_pkg / "agents" / "default.bundle").is_file())
        finally:
            am_mod._close_compiled_overlay(overlay)
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
            am_mod._resolve_spec_path(self.tmp, self.tmp / "nope.bundle", "context")
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
