#!/usr/bin/env python3
"""Compiled AGENTS.md block format tests for context-bundle."""
import unittest

from tests.helpers import AgentsBundleTestCase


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


if __name__ == "__main__":
    unittest.main()
