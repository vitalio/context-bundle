#!/usr/bin/env python3
"""Core helper (src/core.py) and standalone module import tests."""
import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class TestCoreHelpers(unittest.TestCase):
    def setUp(self):
        self.core = importlib.import_module("src.core")

    def test_prog_name_strips_script_suffixes(self):
        for argv0, expected in (
            ("/x/context", "context"),
            ("context.py", "context"),
            (".py", ".py"),
            ("", "context"),
        ):
            with self.subTest(argv0=argv0):
                with mock.patch.object(sys, "argv", [argv0]):
                    self.assertEqual(self.core.prog_name(), expected)

    def test_embedded_rule_text_substitutes_prog_name(self):
        with mock.patch.object(sys, "argv", ["/usr/local/bin/ctx"]):
            text = self.core.embedded_rule_text()
            btext = self.core.embedded_bundle_rule_text()
        self.assertIn("{{cmd:ctx}} --tree [DIR]", text)
        self.assertIn("{{cmd:ctx}} --list [pkg]", text)
        self.assertNotIn("{{cmd:context}}", text)
        self.assertNotIn("Bundle assembly:", text)
        self.assertIn("{{cmd:ctx}} --trust", btext)
        self.assertNotIn("{{cmd:context}}", btext)
        self.assertIn("inherited_vars", btext)
        self.assertNotIn("\r", btext)
        self.assertNotIn("\x00", btext)
        self.assertIn("`\\r`/`\\n`/`\\0`", btext)

    def test_cache_dir_path_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"CONTEXT_BUNDLE_CACHE_DIR": d}):
                self.assertEqual(self.core.cache_dir_path(), Path(d))
            env = {k: v for k, v in os.environ.items() if k != "CONTEXT_BUNDLE_CACHE_DIR"}
            env["XDG_CACHE_HOME"] = d
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.core.cache_dir_path(), Path(d) / "context-bundle")

    def test_usage_text_renders_help_sections(self):
        header = importlib.import_module("src.header")
        with mock.patch.object(sys, "argv", ["context"]), mock.patch.dict(
            os.environ, {"CONTEXT_BUNDLE_CACHE_DIR": "/tmp/ctx-cache"}
        ):
            text = self.core.usage_text()
        self.assertIn("Usage:", text)
        for title, _rows in header.HELP_SECTIONS:
            self.assertIn(title, text)
        self.assertFalse(hasattr(header, "DEFAULT_RULES_PKG"))
        self.assertIn("local agents/ and .context.bundle", " ".join(text.split()))
        self.assertIn("  context [k=v ...] [FILE ...]", text)
        self.assertIn("  -b, --bundle <target> [k=v]", text)
        self.assertIn("  --rule <pkg>[:<name...>] [k=v]", text)
        self.assertNotIn("{prog}", text)
        self.assertNotIn("{default_pkg}", text)
        self.assertNotIn("{cache_dir}", text)
        self.assertNotIn("{trust_file}", text)
        fields = {
            "prog": "context",
            "cache_dir": "/tmp/ctx-cache",
            "trust_file": "/tmp/trusted.json",
        }
        expected_col = (
            header.HELP_INDENT
            + max(
                min(len(left.format(**fields)), header.HELP_MAX_LEFT)
                for _, rows in header.HELP_SECTIONS
                for left, _ in rows
            )
            + header.HELP_GAP
        )
        self.assertLessEqual(expected_col, 36)
        in_usage = False
        for line in text.splitlines():
            self.assertLessEqual(len(line), header.HELP_MAX_WIDTH, msg=line)
            if not line:
                in_usage = False
                continue
            if not line.startswith(" "):
                in_usage = line == "Usage:"
                continue
            if in_usage or not line.startswith(" " * header.HELP_INDENT):
                continue
            if line.startswith(" " * expected_col):
                self.assertNotEqual(line[expected_col], " ", msg=line)
            else:
                self.assertGreater(len(line), expected_col, msg=line)
                self.assertEqual(line[expected_col - 1], " ", msg=line)
                self.assertNotEqual(line[expected_col], " ", msg=line)

        with self.subTest(case="overlong left label caps left column via HELP_MAX_LEFT"):
            overlong_left = "custom-overlong-command-signature [k=v ...] [FILE ...]"
            custom_sections = (
                ("Commands:", ((overlong_left, "Build context bundle"),)),
                *header.HELP_SECTIONS,
            )
            with mock.patch.object(self.core, "HELP_SECTIONS", custom_sections), mock.patch.dict(
                os.environ, {"CONTEXT_BUNDLE_CACHE_DIR": "/tmp/ctx-cache"}
            ):
                long_text = self.core.usage_text()
            max_col = header.HELP_INDENT + header.HELP_MAX_LEFT + header.HELP_GAP
            for line in long_text.splitlines():
                self.assertLessEqual(len(line), header.HELP_MAX_WIDTH, msg=line)
            expected_wrapped = f"  {overlong_left}\n" + (" " * max_col) + "Build context bundle"
            self.assertEqual(long_text.count(expected_wrapped), 1)


class TestStandaloneModules(unittest.TestCase):
    def test_every_src_module_imports_standalone(self):
        from tests.helpers import BUILD_PY, ROOT

        spec = importlib.util.spec_from_file_location("build_mod", BUILD_PY)
        self.assertIsNotNone(spec)
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)

        src_files = {p.name for p in (ROOT / "src").glob("*.py")}
        self.assertEqual(set(build.MODULE_ORDER), src_files)

        non_header = [m for m in build.MODULE_ORDER if m != "header.py"]
        self.assertTrue(non_header)
        for filename in non_header:
            stem = filename[:-3]
            with self.subTest(module=stem):
                mod = importlib.import_module(f"src.{stem}")
                self.assertIsNotNone(mod)
                mirrored_test = ROOT / "tests" / f"test_{stem}.py"
                self.assertTrue(mirrored_test.is_file(), msg=f"missing mirrored test {mirrored_test}")

        self.assertLess(len(unittest.case.safe_repr("x" * 500)), 200)


if __name__ == "__main__":
    unittest.main()
