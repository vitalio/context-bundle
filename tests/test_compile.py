#!/usr/bin/env python3
"""--compile tests: compiled AGENTS.md embedding, offline role-filtered bundles, and trust."""
import os
import unittest

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestCompile(AgentsBundleTestCase):
    SPEC = "bundle vitalio/agents-rules\nfile AGENTS.md\n"
    USER = "# Project\n\nUser rules.\n"
    EXPECTED = {
        f"agents/{p}"
        for p in (
            "default.bundle",
            "core/core.bundle",
            "core/start.md",
            "core/ssot.md",
            "core/lang.md",
            "os/linux.md",
            "os/macos.md",
            "vcs/git.md",
            "vcs/cvs.md",
            "role/design.md",
            "role/plan.md",
            "role/execute.md",
            "role/audit.md",
        )
    }

    def _offline_env(self):
        return {k: v for k, v in os.environ.items() if k != "CONTEXT_BUNDLE_LOCAL_PKG_DIR"}

    def _compile(self, *args):
        return self._run([str(SCRIPT), "--compile", "-C", str(self.tmp), *args], cwd=str(self.tmp))

    def test_compile_embeds_all_branches_and_runs_offline(self):
        mod = self._load_bundle_module()
        spec = self.tmp / ".context.bundle"
        spec.write_text(self.SPEC, encoding="utf-8")
        agents = self.tmp / "AGENTS.md"
        agents.write_text(self.USER, encoding="utf-8")
        r = self._compile()
        self._assert_ok(r)
        self.assertEqual(r.stdout.count("compiled .context.bundle into"), 1)
        self.assertEqual(r.stderr.count(".context.bundle is not trusted"), 1)
        text = agents.read_text(encoding="utf-8")
        block = mod.parse_compiled_block(text)
        self.assertEqual({slug for slug, _ in block.files}, {"vitalio/agents-rules"})
        self.assertEqual({rel for _, rel in block.files}, self.EXPECTED)
        self.assertEqual(block.attrs, {"source": ".context.bundle", "sha256": mod.file_sha256(spec)})
        self.assertEqual(mod.strip_compiled_block(text), self.USER)
        online = self._run([str(SCRIPT), "--plain", "-f", ".context.bundle", "role=execute"], cwd=str(self.tmp))
        self._assert_ok(online)
        for role, needle in (("execute", "Role (Executor)"), ("audit", "Role (Auditor)"), ("design", "Role (Designer)")):
            with self.subTest(role=role):
                out = self._run([str(SCRIPT), "--plain", f"role={role}"], cwd=str(self.tmp), env=self._offline_env())
                self._assert_ok(out)
                self.assertEqual(out.stdout.count(needle), 1)
                self.assertEqual(out.stderr.count("stale"), 0)
                if role == "execute":
                    self.assertEqual(out.stdout, online.stdout)
        with self.subTest(case="recompile is idempotent"):
            self._assert_ok(self._compile())
            self.assertEqual(agents.read_text(encoding="utf-8"), text)
        with self.subTest(case="stale block warns until recompiled"):
            spec.write_text(self.SPEC + "prompt fresh-prompt\n", encoding="utf-8")
            out = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=self._offline_env())
            self._assert_ok(out)
            self.assertEqual(out.stderr.count("block is stale relative to .context.bundle"), 1)
            self.assertEqual(out.stdout.count("fresh-prompt"), 0)
            self._assert_ok(self._compile())
            out = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=self._offline_env())
            self._assert_ok(out)
            self.assertEqual(out.stderr.count("stale"), 0)
            self.assertEqual(out.stdout.count("fresh-prompt"), 1)
            self.assertEqual(mod.strip_compiled_block(agents.read_text(encoding="utf-8")), self.USER)

    def test_compile_carries_trust_only_from_trusted_source(self):
        (self.tmp / ".context.bundle").write_text("cmd echo compiled-hi\n", encoding="utf-8")
        r = self._compile()
        self._assert_ok(r)
        self.assertEqual(r.stderr.count("is not trusted"), 1)
        out = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=self._offline_env())
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("untrusted AGENTS.md", out.stderr)
        self._assert_ok(self._run([str(SCRIPT), "--trust", "-C", str(self.tmp), "-f", ".context.bundle"]))
        r = self._compile()
        self._assert_ok(r)
        self.assertEqual(r.stdout.count("AGENTS.md (sha256:"), 1)
        self.assertEqual(r.stderr.count("is not trusted"), 0)
        out = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=self._offline_env())
        self._assert_ok(out)
        self.assertEqual(out.stdout.count("===== $ echo compiled-hi =====\ncompiled-hi"), 1)

    def test_compile_rejects_invalid_sources(self):
        sub = self.tmp / "sub"
        sub.mkdir()
        (sub / "x.bundle").write_text("prompt x\n", encoding="utf-8")
        (self.tmp / "AGENTS.md").write_text(self.USER, encoding="utf-8")
        cases = {
            "missing spec": (None, (), ".context.bundle not found"),
            "compiled source": (None, ("-f", "AGENTS.md"), "cannot compile AGENTS.md"),
            "source outside dir": (None, ("-f", "sub/x.bundle"), "compile source must be in"),
            "unknown option": (None, ("--bogus",), "usage:"),
            "url rule": ("rule https://example.com/x.md\n", (), "URL rule"),
            "unknown rule": ("rule vitalio/agents-rules:nope\n", (), "unknown rule 'nope'"),
            "templated miss": ("rule vitalio/agents-rules:zzz/{{x:}}\n", (), "no rules match"),
        }
        spec = self.tmp / ".context.bundle"
        for name, (spec_text, args, needle) in cases.items():
            with self.subTest(case=name):
                if spec_text is None:
                    spec.unlink(missing_ok=True)
                else:
                    spec.write_text(spec_text, encoding="utf-8")
                r = self._compile(*args)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(needle, r.stderr)
                self.assertEqual((self.tmp / "AGENTS.md").read_text(encoding="utf-8"), self.USER)


if __name__ == "__main__":
    unittest.main()
