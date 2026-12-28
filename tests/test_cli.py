#!/usr/bin/env python3
"""CLI, build check, installer, and uninstaller tests for context-bundle."""
import contextlib
import importlib.util
import io
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from src import cli
from tests.helpers import AgentsBundleTestCase, BUILD_PY, INSTALL_SH, ROOT, SCRIPT


class TestCLI(AgentsBundleTestCase):
    _build_mod = None

    @classmethod
    def _get_build_mod(cls):
        if cls._build_mod is None:
            spec = importlib.util.spec_from_file_location("build_mod", BUILD_PY)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            cls._build_mod = mod
        return cls._build_mod

    def _run_build_main(self, argv):
        build = self._get_build_mod()
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = build.main(list(argv))
        return subprocess.CompletedProcess(
            args=["build.py", *argv],
            returncode=rc,
            stdout=out_buf.getvalue(),
            stderr=err_buf.getvalue(),
        )

    def _run_cli_main(self, argv, *, prog="context", env=None):
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        rc = 0
        env_ctx = mock.patch.dict(os.environ, env, clear=True) if env is not None else contextlib.nullcontext()
        with env_ctx, mock.patch.object(sys, "argv", [prog, *argv]), contextlib.redirect_stdout(
            out_buf
        ), contextlib.redirect_stderr(err_buf):
            try:
                res = cli.main(list(argv))
                rc = int(res) if isinstance(res, int) else 0
            except SystemExit as exc:
                if exc.code is None:
                    rc = 0
                elif isinstance(exc.code, int):
                    rc = exc.code
                else:
                    err_buf.write(f"{exc.code}\n")
                    rc = 1
        return subprocess.CompletedProcess(
            args=[prog, *argv],
            returncode=rc,
            stdout=out_buf.getvalue(),
            stderr=err_buf.getvalue(),
        )

    def test_build_check_help_and_version(self):
        rb = self._run_build_main(["--check"])
        self._assert_ok(rb)
        rb_help = self._run_build_main(["-h"])
        self._assert_ok(rb_help)
        self.assertIn("build.py --check", rb_help.stdout)
        rh = self._run_cli_main(["-h"])
        self._assert_ok(rh)
        self.assertIn("Usage:", rh.stdout)
        self.assertIn("Commands:", rh.stdout)
        self.assertIn("--plain", rh.stdout)
        self.assertIn("--update [--check | --force]", rh.stdout)
        self.assertIn("--uninstall", rh.stdout)
        self.assertIn("CONTEXT_BUNDLE_PLAIN", rh.stdout)
        self.assertIn("Bundle Output Protocol:", rh.stdout)
        self.assertIn("-x, --exclude DIR", rh.stdout)
        self.assertIn("context [k=v ...] [FILE ...]", rh.stdout)
        self.assertIn("-b, --bundle <target> [k=v]", rh.stdout)
        self.assertIn("-b, --bundle TARGET", rh.stdout)
        self.assertIn("--rule <pkg>[:<name...>] [k=v]", rh.stdout)
        for needle in (
            "--compile [-f SPEC] [-C DIR]",
            "-f, --file FILE",
            "Bundle Commands:",
            "Maintenance Commands:",
            "Bundle Directives:",
            "bundle <target> [k=v ...]",
            "rule <target...> [k=v ...]",
            "file[(scope)] <path...> | $(cmd)",
            "cmd[(opts)] <shell command>",
            "prompt[(scope)] <text>",
            "let <name>=<val> | $(<cmd>)",
            "export <name...>",
            "header <Key>[:] <Value>",
            "workdir <path>",
            "mount <path...>",
            "if <cond> / elif <cond> / else",
            "Bundle-Mount: <path, ...>",
        ):
            with self.subTest(needle=needle):
                self.assertEqual(rh.stdout.count(needle), 1)
        flat_help = " ".join(rh.stdout.split())
        self.assertIn("local agents/ and .context.bundle", flat_help)
        self.assertIn("Bundle-Workdir: <path>", flat_help)
        self.assertIn("root Bundle-* headers (via 'header')", flat_help)
        self.assertIn("max_tokens=16000, max_lines=0, nonempty=0|1", flat_help)
        self.assertIn("scope=system|user", flat_help)
        self.assertIn("system-scoped fragments ahead of user-scoped fragments", flat_help)
        self.assertIn("optional truncated", flat_help)
        self.assertNotIn("vitalio/agents-rules", rh.stdout)
        self.assertNotIn("--check-update", rh.stdout)
        self.assertNotIn("--self-update", rh.stdout)
        self.assertNotIn("--agents", rh.stdout)
        rv_src = self._run_cli_main(["--version"])
        self._assert_ok(rv_src)
        self.assertEqual(rv_src.stdout.strip(), f"context {cli.VERSION}")
        rv = self._run_in_process([str(SCRIPT), "--version"])
        self._assert_ok(rv)
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(rv.stdout.strip(), f"context {ver}")
        with self.subTest(case="standalone script process-boundary smoke test"):
            r_smoke = self._run_subprocess([str(SCRIPT), "--version"], capture_output=True, text=True, check=False)
            self._assert_ok(r_smoke)
            self.assertEqual(r_smoke.stdout.strip(), f"context {ver}")

    def _run_with_closed_stdout(self, argv, cwd):
        r_fd, w_fd = os.pipe()
        os.close(r_fd)
        try:
            with subprocess.Popen(
                [str(SCRIPT), *argv], cwd=cwd, stdout=w_fd, stderr=subprocess.PIPE, text=True
            ) as proc:
                os.close(w_fd)
                w_fd = -1
                _, err = proc.communicate(timeout=60)
        finally:
            if w_fd >= 0:
                os.close(w_fd)
        return proc.returncode, err

    def test_closed_stdout_exits_141_without_stderr(self):
        (self.tmp / "big.txt").write_text("line of text\n" * 8000, encoding="utf-8")
        (self.tmp / "big.bundle").write_text("file big.txt\n", encoding="utf-8")
        r_full = self._run_subprocess([SCRIPT, "-f", "big.bundle"], cwd=self.tmp)
        self._assert_ok(r_full)
        self.assertGreater(len(r_full.stdout.encode("utf-8")), 64 * 1024)
        cases = {
            "small output, flush path": ["--version"],
            "help output": ["-h"],
            "large output, write path": ["-f", "big.bundle"],
        }
        for case, argv in cases.items():
            with self.subTest(case=case):
                rc, err = self._run_with_closed_stdout(argv, self.tmp)
                self.assertEqual(err, "")
                self.assertEqual(rc, 141)

    @unittest.skipUnless(os.path.exists("/dev/full"), "requires /dev/full")
    def test_stdout_write_error_other_than_broken_pipe_fails(self):
        with open("/dev/full", "w", encoding="utf-8") as full, subprocess.Popen(
            [str(SCRIPT), "--version"], cwd=self.tmp, stdout=full, stderr=subprocess.PIPE, text=True
        ) as proc:
            _, err = proc.communicate(timeout=60)
        self.assertNotIn(proc.returncode, (0, 141), msg=err)
        self.assertIn("Errno 28", err)

    def test_help_width_and_column_alignment(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                r = self._run_cli_main([flag])
                self._assert_ok(r)
                self.assertNotIn("{", r.stdout)
                lines = r.stdout.splitlines()
                for line in lines:
                    self.assertLessEqual(len(line), 100, msg=line)
                sections = {}
                current_title = None
                current = None
                for line in lines:
                    if not line.strip():
                        current_title = None
                        current = None
                    elif not line.startswith(" "):
                        current_title = line
                        current = sections.setdefault(line, {"lines": [], "entries": set(), "conts": set()})
                    elif current is not None:
                        current["lines"].append(line)
                        if current_title == "Usage:":
                            continue
                        indent = len(line) - len(line.lstrip())
                        if indent == 2:
                            m = re.match(r"^ {2}\S.*?\S( {2,})\S", line)
                            self.assertIsNotNone(m, msg=line)
                            current["entries"].add(m.end() - 1)
                        else:
                            current["conts"].add(indent)
                self.assertIn("Usage:", sections)
                self.assertEqual(
                    sections["Usage:"]["lines"],
                    [
                        "  context [-f FILE] [-b TARGET ...] [k=v ...] [-p TEXT] [FILE ...]",
                        "  context <command|flag> [args] [opts]",
                    ],
                )
                shared_cols = set()
                for title in (
                    "Bundle Commands:",
                    "Maintenance Commands:",
                    "Options:",
                    "Bundle Directives:",
                    "Bundle Output Protocol:",
                    "Environment:",
                ):
                    with self.subTest(section=title):
                        self.assertIn(title, sections)
                        self.assertEqual(len(sections[title]["entries"]), 1)
                        self.assertLessEqual(sections[title]["conts"], sections[title]["entries"])
                        shared_cols.update(sections[title]["entries"])
                self.assertEqual(len(shared_cols), 1)
                self.assertLessEqual(next(iter(shared_cols)), 36)
                opts_lines = [ln for ln in sections["Options:"]["lines"] if ln.startswith("  -")]
                self.assertTrue(opts_lines[-2].startswith("  -V, --version "))
                self.assertTrue(opts_lines[-1].startswith("  -h, --help "))

    def test_build_strips_internal_imports(self):
        build = self._get_build_mod()
        hdr = build.header_import_set("import os\nfrom pathlib import Path\n")
        src = (
            "from __future__ import annotations\n\nimport os\nfrom pathlib import Path\n\n"
            "from src.header import (\n    A,\n    B,\n)\n\n\ndef f():\n    return os, Path, A, B\n"
        )
        order = ["header.py", "core.py", "tree.py"]
        self.assertEqual(
            build.strip_module_imports("core.py", src, hdr, order),
            "def f():\n    return os, Path, A, B",
        )
        with self.subTest(case="stdlib import missing in header"):
            with self.assertRaises(SystemExit):
                build.strip_module_imports("core.py", "import json\n", hdr, order)
        with self.subTest(case="sibling import from a later module"):
            with self.assertRaises(SystemExit):
                build.strip_module_imports("core.py", "from src.tree import x\n", hdr, order)
        self.assertNotIn("from src.", SCRIPT.read_text(encoding="utf-8"))

    def test_missing_spec_fails_with_hint(self):
        r = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 2, msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        self.assertEqual(r.stdout, "")
        self.assertIn(".context.bundle not found", r.stderr)
        self.assertIn("context --init", r.stderr)

    def test_bundle_subcommand_renders_bundle(self):
        target = "vitalio/context-bundle:context"
        with self.subTest(case="plain output without .context.bundle"):
            r = self._run(
                [str(SCRIPT), "--bundle", target, "role=design", "--plain"],
                cwd=str(self.tmp),
                capture_output=True,
                text=True,
                check=False,
            )
            self._assert_ok(r)
            self.assertNotIn("Bundle-Boundary", r.stdout)
            self.assertIn("Role: design", r.stdout)
            self.assertIn("Context bundler & rules engine", r.stdout)
            self.assertIn("===== $ context --list =====", r.stdout)
        with self.subTest(case="transport headers and fragment markers"):
            r = self._run(
                [str(SCRIPT), "--bundle", "vitalio/todo-md"],
                cwd=str(self.tmp),
                capture_output=True,
                text=True,
                check=False,
            )
            self._assert_ok(r)
            self.assertIn("Bundle-Command: context --bundle vitalio/todo-md", r.stdout)
            _nonce, fragments = self._extract_fragments(r.stdout)
            self.assertEqual(fragments[0][0]["kind"], "rule")
            self.assertEqual(fragments[0][0]["chain"], ["vitalio/todo-md"])
        with self.subTest(case="repeatable -b and --bundle in any argument position"):
            local_b = self.tmp / "cli_extra.bundle"
            local_b.write_text("prompt cli_extra_prompt={{role:none}}\n", encoding="utf-8")
            (self.tmp / ".context.bundle").write_text("prompt ignored_local_spec\n", encoding="utf-8")
            r = self._run(
                [
                    str(SCRIPT),
                    "role=design",
                    "-b",
                    "vitalio/todo-md",
                    "--plain",
                    "--bundle",
                    str(local_b),
                ],
                cwd=str(self.tmp),
            )
            self._assert_ok(r)
            self.assertIn("Task management (`todo`)", r.stdout)
            self.assertIn("cli_extra_prompt=design", r.stdout)
            self.assertNotIn("ignored_local_spec", r.stdout)
        with self.subTest(case="missing target for --bundle and -b in any position"):
            for argv_case in (["--bundle"], ["-b"], ["role=work", "-b"]):
                r = self._run([str(SCRIPT), *argv_case], cwd=str(self.tmp))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("usage: context --bundle", r.stderr)
        with self.subTest(case="flag as target rejected with usage for --bundle and -b"):
            for argv_case in (["--bundle", "--plain"], ["-b", "-v"], ["--plain", "--bundle", "-p"]):
                r = self._run([str(SCRIPT), *argv_case], cwd=str(self.tmp))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("usage: context --bundle", r.stderr)
        with self.subTest(case="unknown bundle"):
            r = self._run(
                [str(SCRIPT), "--bundle", "vitalio/context-bundle:nope"],
                cwd=str(self.tmp),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("unknown bundle 'nope'", r.stderr)
        with self.subTest(case="--list and -l accept -C and --dir before or after flag"):
            list_repo = self.tmp / "cli_list_dir_repo"
            (list_repo / "agents").mkdir(parents=True)
            (list_repo / "agents" / "dir_rule.md").write_text(
                "# Description: Dir scoped rule\n- Dir rule body.\n",
                encoding="utf-8",
            )
            (list_repo / ".context.bundle").write_text(
                "bundle vitalio/todo-md\n",
                encoding="utf-8",
            )
            for argv_case in (
                ["-C", str(list_repo), "--list"],
                ["--dir", str(list_repo), "-l"],
                ["--list", "-C", str(list_repo)],
                ["-l", "--dir", str(list_repo)],
                ["-C", str(list_repo), "--list", "vitalio/todo-md"],
                ["--list", "vitalio/todo-md", "-C", str(list_repo)],
            ):
                r_list = self._run([str(SCRIPT), *argv_case], cwd=str(self.tmp))
                self._assert_ok(r_list)
                self.assertIn(str(list_repo.resolve()), r_list.stdout)
                self.assertIn("vitalio/todo-md", r_list.stdout)
            for bad_argv, expected_err in (
                (["--list", "pkg1", "pkg2"], "usage: context --list [package]"),
                (["--list", "--bogus"], "usage: context --list [package]"),
                (["--list", "-C"], "-C requires a directory path"),
            ):
                r_bad_list = self._run([str(SCRIPT), *bad_argv], cwd=str(self.tmp))
                self.assertNotEqual(r_bad_list.returncode, 0)
                self.assertIn(expected_err, r_bad_list.stderr)

        with self.subTest(case="--rule accepts --plain, -v/--verbose, --refresh, and -C/--dir in any order"):
            rule_repo = self.tmp / "cli_rule_dir_repo"
            (rule_repo / "agents").mkdir(parents=True)
            (rule_repo / "agents" / "local_only.md").write_text(
                "# Description: Local only\n- Local only rule in {{.workdir}}.\n",
                encoding="utf-8",
            )
            for argv_case in (
                ["--plain", "--rule", "vitalio/agents-rules:core/ssot"],
                ["--rule", "vitalio/agents-rules:core/ssot", "--plain"],
                ["-v", "--plain", "--rule", "vitalio/agents-rules:core/ssot"],
                ["--rule", "--plain", "-v", "--refresh", "vitalio/agents-rules:core/ssot"],
                ["-C", str(rule_repo), "--plain", "--rule", "local_only"],
                ["--rule", "local_only", "-C", str(rule_repo), "--plain"],
                ["--dir", str(rule_repo), "--rule", "./agents/local_only.md", "--plain"],
            ):
                r_rule = self._run([str(SCRIPT), *argv_case], cwd=str(self.tmp))
                self._assert_ok(r_rule)
                self.assertNotIn("Bundle-Boundary", r_rule.stdout)
            for bad_argv, expected_err in (
                (["--rule", "vitalio/agents-rules:core/start", "-core/ssot"], "excludes are not supported: '-core/ssot'"),
                (["--rule", "vitalio/agents-rules:core/start", "--bogus"], "unknown option: --bogus"),
                (["--bogus", "--rule", "vitalio/agents-rules:core/start"], "unknown option: --bogus"),
                (["--rule", "vitalio/agents-rules:core/start", "-b", "vitalio/todo-md"], "unknown option: -b"),
                (["--rule", "vitalio/agents-rules:core/start", "-f", ".context.bundle"], "unknown option: -f"),
                (["--rule", "vitalio/agents-rules:core/start", "-p", "hi"], "unknown option: -p"),
                (["--rule", "-C"], "-C requires a directory path"),
            ):
                r_bad_rule = self._run([str(SCRIPT), *bad_argv], cwd=str(self.tmp))
                self.assertNotEqual(r_bad_rule.returncode, 0)
                self.assertIn(expected_err, r_bad_rule.stderr)

        with self.subTest(case="bare bundle and rule commands fail with exit code 2 and did-you-mean hint"):
            for bare in ("bundle", "rule"):
                r_bare = self._run(
                    [str(SCRIPT), bare, target],
                    cwd=str(self.tmp),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r_bare.returncode, 2, msg=r_bare.stderr)
                self.assertEqual(r_bare.stdout, "")
                self.assertIn(
                    f"context: unknown bare command '{bare}'; did you mean '--{bare}'?",
                    r_bare.stderr,
                )

    def test_install_sh_installs_and_uninstalls(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        xdg_cache = self.tmp / "xdg_cache"
        new_cache = xdg_cache / "context-bundle"
        (new_cache / "packages" / "vitalio" / "agents-rules").mkdir(parents=True)

        env = {k: v for k, v in os.environ.items() if k != "CONTEXT_BUNDLE_CACHE_DIR"}
        env["XDG_CACHE_HOME"] = str(xdg_cache)
        ri = self._run_subprocess(
            ["sh", str(INSTALL_SH), "--dir", str(bin_dir), "--yes"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(ri)
        installed_context = bin_dir / "context"
        self.assertTrue(installed_context.is_file())
        self.assertTrue(new_cache.is_dir())
        self.assertTrue((new_cache / "packages" / "vitalio" / "agents-rules").is_dir())

        with self.subTest(case="cli --uninstall removes binary and cache"):
            ru = self._run_cli_main(["--uninstall"], prog=str(installed_context), env=env)
            self._assert_ok(ru)
            self.assertFalse(installed_context.exists())
            self.assertFalse(new_cache.exists())

        with self.subTest(case="install.sh --uninstall removes binary and cache"):
            ri2 = self._run_subprocess(
                ["sh", str(INSTALL_SH), "--dir", str(bin_dir), "--yes"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self._assert_ok(ri2)
            new_cache.mkdir(parents=True, exist_ok=True)
            ru2 = self._run_subprocess(
                ["sh", str(INSTALL_SH), "--dir", str(bin_dir), "--uninstall"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self._assert_ok(ru2)
            self.assertFalse(installed_context.exists())
            self.assertFalse(new_cache.exists())

    def test_trust_cli_lifecycle_and_permissions(self):
        import hashlib
        import json
        import stat

        repo = self.tmp / "trust_repo"
        repo.mkdir()
        spec = repo / ".context.bundle"

        with self.subTest(case="missing spec fails with exit code 2"):
            r_miss = self._run([str(SCRIPT), "--trust", "-C", str(repo)])
            self.assertEqual(r_miss.returncode, 2, msg=r_miss.stderr)
            self.assertIn(".context.bundle not found", r_miss.stderr)

        with self.subTest(case="empty trust list before trusting"):
            r_empty = self._run([str(SCRIPT), "--trust", "--list"])
            self._assert_ok(r_empty)
            self.assertEqual(r_empty.stdout, "")
            self.assertIn("no trusted .context.bundle files", r_empty.stderr)

        spec.write_text("cmd echo trusted_hello\n", encoding="utf-8")
        expected_sha = hashlib.sha256(spec.read_bytes()).hexdigest()

        with self.subTest(case="--trust records (realpath, sha256) with 0600 permissions"):
            r_trust = self._run([str(SCRIPT), "--trust", "-C", str(repo)])
            self._assert_ok(r_trust)
            self.assertIn(str(spec.resolve()), r_trust.stdout)
            self.assertIn(expected_sha, r_trust.stdout)
            trust_json = self.tmp / "state" / "context-bundle" / "trusted.json"
            self.assertTrue(trust_json.is_file())
            self.assertEqual(stat.S_IMODE(trust_json.stat().st_mode), 0o600)
            data = json.loads(trust_json.read_text(encoding="utf-8"))
            self.assertEqual(data.get(str(spec.resolve())), expected_sha)

        with self.subTest(case="--trust --list prints digest and realpath"):
            r_list = self._run([str(SCRIPT), "--trust", "--list"])
            self._assert_ok(r_list)
            self.assertIn(expected_sha, r_list.stdout)
            self.assertIn(str(spec.resolve()), r_list.stdout)

        with self.subTest(case="--trust --revoke removes entry"):
            r_rev = self._run([str(SCRIPT), "--trust", "--revoke", "-C", str(repo)])
            self._assert_ok(r_rev)
            self.assertIn("revoked trust", r_rev.stdout)
            r_list2 = self._run([str(SCRIPT), "--trust", "--list"])
            self._assert_ok(r_list2)
            self.assertNotIn(expected_sha, r_list2.stdout)

        with self.subTest(case="--trust accepts optional positional [DIR] for trust and revoke"):
            r_pos = self._run([str(SCRIPT), "--trust", str(repo)])
            self._assert_ok(r_pos)
            self.assertIn(expected_sha, r_pos.stdout)
            r_pos_rev = self._run([str(SCRIPT), "--trust", "--revoke", str(repo)])
            self._assert_ok(r_pos_rev)
            self.assertIn("revoked trust", r_pos_rev.stdout)

        with self.subTest(case="conflicting flags fail with usage"):
            r_bad = self._run([str(SCRIPT), "--trust", "--revoke", "--list"])
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertIn("usage: context --trust", r_bad.stderr)

        with self.subTest(case="--trust inside prompt argument is not hijacked as subcommand"):
            spec.write_text("file AGENTS.md\n", encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Doc\n", encoding="utf-8")
            r_prompt = self._run([str(SCRIPT), "-p", "--trust", "--plain"], cwd=str(repo))
            self._assert_ok(r_prompt)
            self.assertIn("===== Prompt =====\n--trust", r_prompt.stdout)

    def test_update_check_force_and_flag_validation(self):
        remote_script = self.tmp / "remote_context"
        installed_bin = self.tmp / "bin_update" / "context"
        installed_bin.parent.mkdir(parents=True, exist_ok=True)
        installed_bin.write_text(
            "#!/usr/bin/env python3\n# context-bundle-repo: vitalio/context-bundle\nVERSION = '0.1.0'\n",
            encoding="utf-8",
        )
        installed_bin.chmod(0o755)
        remote_url = remote_script.resolve().as_uri()
        env = {**os.environ, "CONTEXT_BUNDLE_UPDATE_URL": remote_url}

        with self.subTest(case="rejects mutually exclusive --check and --force with exit code 2"):
            r_both = self._run_in_process([str(installed_bin), "--update", "--check", "--force"], env=env)
            self.assertEqual(r_both.returncode, 2)
            self.assertIn("usage: context --update [--check | --force]", r_both.stderr)

        with self.subTest(case="rejects unknown flag under --update with exit code 2"):
            r_unk = self._run_in_process([str(installed_bin), "--update", "--bogus"], env=env)
            self.assertEqual(r_unk.returncode, 2)
            self.assertIn("usage: context --update [--check | --force]", r_unk.stderr)

        with self.subTest(case="removed --check-update and --self-update flags are rejected"):
            for old_flag in ("--check-update", "--self-update"):
                r_old = self._run_in_process([str(installed_bin), old_flag], env=env)
                self.assertNotEqual(r_old.returncode, 0)
                self.assertIn(f"unknown option: {old_flag}", r_old.stderr)

        remote_script.write_text(
            "#!/usr/bin/env python3\n# context-bundle-repo: vitalio/context-bundle\nVERSION = '0.0.1'\n",
            encoding="utf-8",
        )
        with self.subTest(case="--update --check reports up to date without modifying binary"):
            r_chk_old = self._run_in_process([str(installed_bin), "--update", "--check"], env=env)
            self._assert_ok(r_chk_old)
            self.assertIn("is up to date (remote: 0.0.1)", r_chk_old.stdout)
            self.assertIn("VERSION = '0.1.0'", installed_bin.read_text(encoding="utf-8"))

        with self.subTest(case="--update skips reinstall when already up to date"):
            r_up_noop = self._run_in_process([str(installed_bin), "--update"], env=env)
            self._assert_ok(r_up_noop)
            self.assertIn("is already up to date", r_up_noop.stdout)
            self.assertIn("VERSION = '0.1.0'", installed_bin.read_text(encoding="utf-8"))

        with self.subTest(case="--update --force reinstalls even when remote is older"):
            r_up_force = self._run_in_process([str(installed_bin), "--update", "--force"], env=env)
            self._assert_ok(r_up_force)
            self.assertIn("updated", r_up_force.stdout)
            self.assertIn("VERSION = '0.0.1'", installed_bin.read_text(encoding="utf-8"))

        remote_script.write_text(
            "#!/usr/bin/env python3\n# context-bundle-repo: vitalio/context-bundle\nVERSION = '99.0.0'\n",
            encoding="utf-8",
        )
        with self.subTest(case="--update --check detects newer remote version without modifying binary"):
            r_chk_new = self._run_in_process([str(installed_bin), "--update", "--check"], env=env)
            self._assert_ok(r_chk_new)
            self.assertIn("update available:", r_chk_new.stdout)
            self.assertIn("-> 99.0.0", r_chk_new.stdout)
            self.assertIn("VERSION = '0.0.1'", installed_bin.read_text(encoding="utf-8"))

        with self.subTest(case="--update installs newer remote version atomically"):
            r_up_new = self._run_in_process([str(installed_bin), "--update"], env=env)
            self._assert_ok(r_up_new)
            self.assertIn("-> 99.0.0", r_up_new.stdout)
            self.assertIn("VERSION = '99.0.0'", installed_bin.read_text(encoding="utf-8"))


    def test_cmd_options_cli_errors_plain_truncation_and_gitattributes(self):
        gitattrs = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
        self.assertIn("context -diff", [ln.strip() for ln in gitattrs if ln.strip()])

        repo = self.tmp / "cli_cmd_opts"
        repo.mkdir()
        spec = repo / ".context.bundle"
        for bad_line, expected_err in (
            ("cmd(foo=1) printf ok\n", "unknown cmd(...) option 'foo'"),
            ("cmd(max_tokens=-5) printf ok\n", "invalid max_tokens value '-5'"),
            ("cmd(nonempty=yes) printf ok\n", "invalid nonempty value 'yes'"),
            ("cmd() printf ok\n", "empty options"),
            ("cmd(max_lines=2\n", "missing closing ')'"),
            ("cmd(scope=invalid) printf ok\n", "invalid scope value 'invalid'"),
            ("file(scope=invalid) AGENTS.md\n", "invalid scope value 'invalid'"),
            ("file(system) $(printf a.txt)\n", "cannot use 'system' scope on dynamic 'file $(...)'"),
            ("prompt(invalid) hello\n", "invalid prompt(...) scope option 'invalid'"),
        ):
            with self.subTest(bad_line=bad_line.strip()):
                spec.write_text(bad_line, encoding="utf-8")
                r_bad = self._run([str(SCRIPT)], cwd=str(repo))
                self.assertEqual(r_bad.returncode, 2, msg=r_bad.stderr)
                self.assertIn(expected_err, r_bad.stderr)

        spec.write_text(
            "cmd(max_lines={{lim:2}}) printf 'l1\\nl2\\nl3\\nl4\\n'\n"
            "cmd(nonempty=1) true\n",
            encoding="utf-8",
        )
        self._trust(repo)
        r_ok = self._run([str(SCRIPT), "--plain"], cwd=str(repo))
        self._assert_ok(r_ok)
        self.assertIn(
            "l1\nl2\n... [truncated 2 lines (~2 tokens) exceeding max_lines=2; "
            "run command in Workdir to inspect full output]",
            r_ok.stdout,
        )
        self.assertNotIn("===== $ true =====", r_ok.stdout)
        self.assertIn("warning: command output truncated (2 lines, ~2 tokens omitted, exceeding max_lines=2)", r_ok.stderr)

        r_bad_interp = self._run([str(SCRIPT), "lim=not_int"], cwd=str(repo))
        self.assertEqual(r_bad_interp.returncode, 2, msg=r_bad_interp.stderr)
        self.assertIn("invalid max_lines value 'not_int'", r_bad_interp.stderr)

    def test_cli_bundle_rule_and_list(self):
        rl_pkg = self._run(
            [str(SCRIPT), "--list", "vitalio/agents-rules"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rl_pkg)
        self.assertIn("Built-in variables", rl_pkg.stdout)
        self.assertIn(".piped", rl_pkg.stdout)
        self.assertNotIn(".os (os)", rl_pkg.stdout)
        self.assertIn("if .os=linux rule os/linux", rl_pkg.stdout)
        self.assertIn("Bundles in 'vitalio/agents-rules'", rl_pkg.stdout)
        self.assertNotIn("os/auto", rl_pkg.stdout)
        self.assertNotIn("vcs/auto", rl_pkg.stdout)

        with self.subTest(case="--list without pkg and without local agents/ or .context.bundle prints hint"):
            empty_dir = self.tmp / "empty_list_dir"
            empty_dir.mkdir()
            rl_empty = self._run([str(SCRIPT), "--list"], cwd=str(empty_dir))
            self._assert_ok(rl_empty)
            self.assertIn("Built-in variables", rl_empty.stdout)
            self.assertIn("No local agents/ catalog or .context.bundle packages found", rl_empty.stdout)
            self.assertIn("context --list <owner>/<repo>", rl_empty.stdout)
            self.assertNotIn("vitalio/agents-rules", rl_empty.stdout)

        with self.subTest(case="--list without pkg lists local agents/ and .context.bundle packages"):
            proj_dir = self.tmp / "proj_list_dir"
            (proj_dir / "agents").mkdir(parents=True)
            (proj_dir / "agents" / "local_rule.md").write_text(
                "# Description: Local repo rule\n- Local rule body.\n",
                encoding="utf-8",
            )
            (proj_dir / "agents" / "local_bundle.bundle").write_text(
                "# Description: Local repo bundle\nrule local_rule\n",
                encoding="utf-8",
            )
            (proj_dir / ".context.bundle").write_text(
                "bundle vitalio/agents-rules:core\n",
                encoding="utf-8",
            )
            rl_proj = self._run([str(SCRIPT), "--list"], cwd=str(proj_dir))
            self._assert_ok(rl_proj)
            self.assertIn("Bundles in 'agents/' (use as 'bundle <bundle>'):", rl_proj.stdout)
            self.assertIn("local_bundle", rl_proj.stdout)
            self.assertIn("Atomic rules in 'agents/' (use as 'rule <rule>'):", rl_proj.stdout)
            self.assertIn("local_rule", rl_proj.stdout)
            self.assertIn("Bundles in 'vitalio/agents-rules'", rl_proj.stdout)

        rr = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:release/single-file-build"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rr)
        self.assertIn("Single-file build from modular `src/`:", rr.stdout)

    def test_standalone_cli_list_rules_catalog(self):
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = cli.cmd_list_rules("vitalio/agents-rules", work_dir=self.tmp)
        self.assertEqual(rc, 0)
        rendered = out_buf.getvalue()
        self.assertEqual(rendered.count("Bundles in 'vitalio/agents-rules'"), 1)
        self.assertEqual(rendered.count("if .os=linux rule os/linux"), 1)


if __name__ == "__main__":
    unittest.main()
