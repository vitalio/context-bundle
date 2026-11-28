#!/usr/bin/env python3
"""Range-aware include span merging and upstream fragment rebuilding tests for context-bundle."""
import unittest

from tests.helpers import AgentsBundleTestCase


class TestIncludes(AgentsBundleTestCase):
    def _span(self, mod, key, start, end, chain=()):
        lines = {n: f"l{n}" for n in range(start, end + 1)} if start is not None else {}
        whole = "whole" if start is None else None
        return mod.IncludeSpan(key, "f.txt", start, end, lines, list(chain), whole_text=whole)

    def test_slice_merge_and_whole_file_absorption(self):
        mod = self._load_bundle_module()
        with self.subTest(case="overlapping and contained slices merge"):
            merged = mod.merge_spans(
                [self._span(mod, "a", 2, 4), self._span(mod, "a", 3, 6), self._span(mod, "a", 3, 4)]
            )
            self.assertEqual(len(merged), 1)
            meta, text = mod.render_span(merged[0])
            self.assertEqual(meta["name"], "f.txt:2-6")
            self.assertEqual(text, "===== $ sed -n '2,6p' f.txt =====\nl2\nl3\nl4\nl5\nl6")
        with self.subTest(case="disjoint slices and other files stay separate"):
            merged = mod.merge_spans(
                [self._span(mod, "a", 1, 2), self._span(mod, "a", 5, 6), self._span(mod, "b", 1, 2)]
            )
            self.assertEqual([(s.key, s.start, s.end) for s in merged], [("a", 1, 2), ("a", 5, 6), ("b", 1, 2)])
        with self.subTest(case="bridging slice joins two slices"):
            merged = mod.merge_spans(
                [self._span(mod, "a", 1, 2), self._span(mod, "a", 5, 6), self._span(mod, "a", 2, 5)]
            )
            self.assertEqual([(s.start, s.end) for s in merged], [(1, 6)])
            self.assertEqual(sorted(merged[0].lines), [1, 2, 3, 4, 5, 6])
        with self.subTest(case="whole file absorbs slices in either order"):
            for order in ([(2, 3), None], [None, (2, 3)]):
                spans = [self._span(mod, "a", *(rng or (None, None))) for rng in order]
                merged = mod.merge_spans(spans)
                self.assertEqual(len(merged), 1)
                self.assertIsNotNone(merged[0].whole_text)
                self.assertEqual(mod.render_span(merged[0])[0]["name"], "f.txt")

    def test_span_from_upstream_fragment(self):
        mod = self._load_bundle_module()
        key = str((self.tmp / "big.txt").resolve())
        sliced = mod.span_from_fragment(
            {"kind": "file", "name": "big.txt:2-3", "chain": ["vitalio/todo-md"]},
            "===== $ sed -n '2,3p' big.txt =====\nline2\nline3",
            self.tmp,
        )
        self.assertEqual((sliced.key, sliced.start, sliced.end), (key, 2, 3))
        self.assertEqual(sliced.lines, {2: "line2", 3: "line3"})
        self.assertEqual(sliced.chain, ["vitalio/todo-md"])
        whole = mod.span_from_fragment(
            {"kind": "file", "name": "big.txt", "chain": []},
            "===== $ cat big.txt =====\nline1\nline2",
            self.tmp,
        )
        self.assertEqual((whole.key, whole.start, whole.whole_text), (key, None, "line1\nline2"))
        explicit = mod.span_from_fragment(
            {"kind": "file", "name": "x", "resolved_path": "/abs/x.txt"},
            "===== $ cat x =====\nbody",
            self.tmp,
        )
        self.assertEqual(explicit.key, "/abs/x.txt")

    def test_expand_include_enforces_root_dir_boundary_and_allows_cli_outside(self):
        mod = self._load_bundle_module()
        repo = self.tmp / "repo"
        repo.mkdir()
        inside = repo / "inside.txt"
        inside.write_text("ok\n", encoding="utf-8")
        outside = self.tmp / "secrets.env"
        outside.write_text("SECRET=1\n", encoding="utf-8")

        with self.subTest(case="inside root_dir succeeds"):
            res = mod._expand_include(repo, "inside.txt", root_dir=repo)
            self.assertEqual(res, [(inside.resolve(), None, None)])

        for label, bad_spec in [
            ("parent_relative", "../secrets.env"),
            ("parent_slice", "../secrets.env:1-1"),
            ("parent_glob", "../*.env"),
            ("tilde_path", "~/.ssh/id_rsa"),
            ("tilde_glob", "~/.ssh/*"),
            ("absolute_outside", outside.as_posix()),
        ]:
            with self.subTest(blocked=label):
                with self.assertRaises(SystemExit) as ctx:
                    mod._expand_include(repo, bad_spec, root_dir=repo)
                self.assertIn("resolves outside repository root", str(ctx.exception))

        with self.subTest(case="unrestricted when root_dir is None (CLI arguments)"):
            res_cli = mod._expand_include(repo, outside.as_posix(), root_dir=None)
            self.assertEqual(res_cli, [(outside.resolve(), None, None)])


class TestCompiledAgentsMdSpans(AgentsBundleTestCase):
    def test_read_span_strips_compiled_block_from_agents_md(self):
        mod = self._load_bundle_module()
        block = mod.render_compiled_block(mod.CompiledBlock({}, "file AGENTS.md", {}))
        n_block = len(block.splitlines())
        agents = self.tmp / "AGENTS.md"
        agents.write_text("# User\n\nKeep me.\n\n" + block + "\n\nTail.\n", encoding="utf-8")
        with self.subTest(case="whole file keeps only user sections"):
            span = mod.read_span(agents, "AGENTS.md", None, None, [])
            self.assertEqual(span.whole_text, "# User\n\nKeep me.\n\nTail.\n")
        with self.subTest(case="slice drops block lines"):
            span = mod.read_span(agents, "AGENTS.md", 1, n_block + 6, [])
            self.assertEqual(sorted(span.lines), [1, 2, 3, 4, n_block + 5, n_block + 6])
        with self.subTest(case="slice inside block is omitted"):
            self.assertIsNone(mod.read_span(agents, "AGENTS.md", 5, 4 + n_block, []))
        with self.subTest(case="block-only AGENTS.md is omitted"):
            agents.write_text(block + "\n", encoding="utf-8")
            self.assertIsNone(mod.read_span(agents, "AGENTS.md", None, None, []))
        with self.subTest(case="other files keep marker text verbatim"):
            other = self.tmp / "notes.md"
            other.write_text(block + "\n", encoding="utf-8")
            self.assertEqual(mod.read_span(other, "notes.md", None, None, []).whole_text, block + "\n")


if __name__ == "__main__":
    unittest.main()
