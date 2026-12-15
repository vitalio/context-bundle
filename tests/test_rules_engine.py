#!/usr/bin/env python3
"""Rules engine, package cache, and circular dependency tests for context-bundle."""
import http.server
import os
import threading
import unittest
from pathlib import Path

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestRulesEngine(AgentsBundleTestCase):
    def test_builtin_vars_override_in_bundle(self):
        rp = self._run(
            [str(SCRIPT), "--bundle", "vitalio/agents-rules:default", ".os=macos", ".vcs=cvs", "-v", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rp)
        self.assertIn("if .os=macos rule vitalio/agents-rules:os/macos -> agents/os/macos.md", rp.stdout)
        self.assertIn("if .vcs=cvs rule vitalio/agents-rules:vcs/cvs -> agents/vcs/cvs.md", rp.stdout)
        self.assertNotIn("agents/os/linux.md", rp.stdout)
        self.assertNotIn("agents/vcs/git.md", rp.stdout)

        # Multi-target rule CLI (explicit, comma-separated, space-separated, multi-package) and exclude rejection
        for multi_args in (
            ["vitalio/agents-rules:core/start", "vitalio/agents-rules:core/ssot"],
            ["vitalio/agents-rules:core/start,core/ssot"],
            ["vitalio/agents-rules:core/start", "core/ssot"],
            ["vitalio/agents-rules:core/start,core/ssot", "stack/python-cli", "py_min=3.11"],
        ):
            with self.subTest(multi_args=multi_args):
                rm = self._run(
                    [str(SCRIPT), "--rule", *multi_args],
                    cwd=str(self.tmp),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self._assert_ok(rm)
                self.assertIn("Start priority", rm.stdout)
                self.assertIn("Single source of truth", rm.stdout)
                if "py_min=3.11" in multi_args:
                    self.assertIn("Python 3.11+ compatibility", rm.stdout)

        # Multi-package targets in a single --rule invocation and in .bundle rule directive
        pkg_root = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        other_pkg = pkg_root / "other_owner" / "repo2" / "agents"
        other_pkg.mkdir(parents=True, exist_ok=True)
        (other_pkg / "repo2.md").write_text(
            "# Description: Repo2 sole rule\n- OTHER_OWNER_REPO2_BODY\n",
            encoding="utf-8",
        )
        (other_pkg / "extra.md").write_text(
            "# Description: Repo2 extra rule\n- OTHER_OWNER_EXTRA_BODY\n",
            encoding="utf-8",
        )
        rm_pkgs = self._run(
            [
                str(SCRIPT),
                "--rule",
                "vitalio/agents-rules:core/start,core/ssot",
                "other_owner/repo2:extra",
                "vitalio/todo-md",
            ],
            cwd=str(self.tmp),
        )
        self._assert_ok(rm_pkgs)
        self.assertIn("Start priority", rm_pkgs.stdout)
        self.assertIn("Single source of truth", rm_pkgs.stdout)
        self.assertIn("OTHER_OWNER_EXTRA_BODY", rm_pkgs.stdout)
        self.assertIn("Task management (`todo`)", rm_pkgs.stdout)

        # Standalone repo2 shorthand after pkg1:a (when repo2 has sole rule)
        (other_pkg / "extra.md").unlink()
        rm_shorthand = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:core/start", "other_owner/repo2"],
            cwd=str(self.tmp),
        )
        self._assert_ok(rm_shorthand)
        self.assertIn("Start priority", rm_shorthand.stdout)
        self.assertIn("OTHER_OWNER_REPO2_BODY", rm_shorthand.stdout)

        # Space-separated unknown rule in active package fails in that package without git clone fallback
        r_missing_second = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:core/start", "core/testing"],
            cwd=str(self.tmp),
        )
        self.assertNotEqual(r_missing_second.returncode, 0)
        self.assertIn("unknown rule 'core/testing' in package 'vitalio/agents-rules'", r_missing_second.stderr)

        # Empty comma items fail fast
        for bad_target in (
            "vitalio/agents-rules:core/start,",
            "vitalio/agents-rules:,core/start",
            "vitalio/agents-rules:core/start,,core/ssot",
        ):
            with self.subTest(bad_target=bad_target):
                r_empty_comma = self._run([str(SCRIPT), "--rule", bad_target], cwd=str(self.tmp))
                self.assertNotEqual(r_empty_comma.returncode, 0)
                self.assertIn("expected <package>:<item>", r_empty_comma.stderr)

        # .bundle rule directive parity (comma-separated, space-separated inherited package, multi-package)
        bundle_spec = self.tmp / ".context.bundle"
        bundle_spec.write_text(
            "rule vitalio/agents-rules:core/start,core/ssot stack/python-cli other_owner/repo2 py_min=3.12\n",
            encoding="utf-8",
        )
        rb_parity = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp))
        self._assert_ok(rb_parity)
        self.assertIn("Start priority", rb_parity.stdout)
        self.assertIn("Single source of truth", rb_parity.stdout)
        self.assertIn("Python 3.12+ compatibility", rb_parity.stdout)
        self.assertIn("OTHER_OWNER_REPO2_BODY", rb_parity.stdout)

        rex = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:core/start", "-core/ssot"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(rex.returncode, 0)
        self.assertIn("excludes are not supported", rex.stderr)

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

    def test_update_cache_resets_git_packages_to_rewritten_remote(self):
        upstream = self.tmp / "upstream"
        upstream.mkdir()
        self._git(upstream, "init", "-q")
        self._git(upstream, "symbolic-ref", "HEAD", "refs/heads/main")
        (upstream / "f.txt").write_text("v1\n", encoding="utf-8")
        self._git(upstream, "add", "f.txt")
        self._git(upstream, "commit", "-q", "-m", "v1")
        clone = self.tmp / "cache" / "packages" / "owner" / "repo"
        clone.parent.mkdir(parents=True)
        self._git(self.tmp, "clone", "-q", "--depth", "1", upstream.as_uri(), str(clone))

        (upstream / "f.txt").write_text("v2\n", encoding="utf-8")
        self._git(upstream, "add", "f.txt")
        self._git(upstream, "commit", "-q", "--amend", "-m", "v2")
        new_head = self._git(upstream, "rev-parse", "--short", "HEAD")

        r1 = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r1)
        self.assertIn("package owner/repo: updated", r1.stdout)
        self.assertIn(new_head, r1.stdout)
        self.assertEqual((clone / "f.txt").read_text(encoding="utf-8"), "v2\n")

        r2 = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r2)
        self.assertIn("package owner/repo: up to date", r2.stdout)

    def test_update_cache_refreshes_url_files(self):
        url_rule = self.tmp / "remote_rule.md"
        url_rule.write_text("# Description: R\n- Remote rule body one.\n", encoding="utf-8")
        cmd = [str(SCRIPT), "--rule", url_rule.as_uri()]
        r1 = self._run(cmd, cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r1)
        self.assertIn("Remote rule body one.", r1.stdout)

        url_rule.write_text("# Description: R\n- Remote rule body two.\n", encoding="utf-8")
        ru = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(ru)
        self.assertIn(f"url {url_rule.as_uri()}: updated", ru.stdout)

        r2 = self._run(cmd, cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertIn("Remote rule body two.", r2.stdout)

        ru2 = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertIn(f"url {url_rule.as_uri()}: unchanged", ru2.stdout)

    def test_refresh_fetches_each_remote_once_per_run(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                body = b"# Description: Served\n- Served rule body.\n"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/served.md"
            (self.tmp / ".context.bundle").write_text(f"rule {url}\nrule {url}\n", encoding="utf-8")
            r = self._run([str(SCRIPT), "--refresh"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self._assert_ok(r)
        self.assertIn("Served rule body.", r.stdout)
        self.assertEqual(hits, ["/served.md"])

    def test_no_implicit_home_package_fallback(self):
        home = self.tmp / "home"
        rule_dir = home / "agents-rules" / "rules" / "core"
        rule_dir.mkdir(parents=True)
        (rule_dir / "ssot.md").write_text("# Description: S\n- Home fallback body.\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CONTEXT_BUNDLE_LOCAL_PKG_DIR"}
        env.update(
            {
                "HOME": str(home),
                "USERPROFILE": str(home),
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "url.file:///nonexistent/.insteadOf",
                "GIT_CONFIG_VALUE_0": "https://github.com/",
            }
        )
        r = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:core/ssot"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r.returncode, 0, msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        self.assertNotIn("Home fallback body", r.stdout)
        self.assertIn("failed to fetch package", r.stderr)

    def test_circular_bundle_references_fail_fast(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        (pkg_dir / "agents" / "self_loop.bundle").write_text(
            "# Description: Self-referential bundle\n"
            "bundle self_loop\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "cycle_a.bundle").write_text(
            "# Description: Cycle A\n"
            "rule core/start\n"
            "bundle cycle_b\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "cycle_b.bundle").write_text(
            "# Description: Cycle B\n"
            "bundle cycle_c\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "cycle_c.bundle").write_text(
            "# Description: Cycle C\n"
            "bundle vitalio/agents-rules:cycle_a\n",
            encoding="utf-8",
        )

        # 1. Self-referential bundle fails fast with cycle path
        r_rs_self = self._run(
            [str(SCRIPT), "--bundle", "vitalio/agents-rules:self_loop"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_rs_self.returncode, 0, msg=f"stdout:\n{r_rs_self.stdout}\nstderr:\n{r_rs_self.stderr}")
        self.assertNotIn("RecursionError", r_rs_self.stderr)
        self.assertIn(
            "circular bundle reference detected: vitalio/agents-rules:self_loop -> self_loop",
            r_rs_self.stderr,
        )

        # 2. Multi-step package bundle cycle fails fast with full cycle path
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:cycle_a\n",
            encoding="utf-8",
        )
        r_rs_multi = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_rs_multi.returncode, 0, msg=f"stdout:\n{r_rs_multi.stdout}\nstderr:\n{r_rs_multi.stderr}")
        self.assertNotIn("RecursionError", r_rs_multi.stderr)
        self.assertIn(
            "circular bundle reference detected: "
            ".context.bundle -> vitalio/agents-rules:cycle_a -> cycle_b -> "
            "cycle_c -> vitalio/agents-rules:cycle_a",
            r_rs_multi.stderr,
        )

        # 3. Local file bundle cycle across relative and absolute paths fails fast
        rs_file_a = self.tmp / "rs_a.bundle"
        rs_file_b = self.tmp / "rs_b.bundle"
        rs_file_a.write_text("bundle ./rs_b.bundle\n", encoding="utf-8")
        rs_file_b.write_text(f"bundle {rs_file_a.resolve().as_posix()}\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text("bundle ./rs_a.bundle\n", encoding="utf-8")
        r_rs_file = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_rs_file.returncode, 0, msg=f"stdout:\n{r_rs_file.stdout}\nstderr:\n{r_rs_file.stderr}")
        self.assertNotIn("RecursionError", r_rs_file.stderr)
        self.assertIn("circular bundle reference detected:", r_rs_file.stderr)
        self.assertIn("./rs_a.bundle -> ./rs_b.bundle ->", r_rs_file.stderr)

        # 4. Self-referential bundle (both local file and package repo shorthand alias) fails fast
        self_bundle = self.tmp / "self.bundle"
        self_bundle.write_text(f"bundle {self_bundle.resolve().as_posix()}\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text("bundle ./self.bundle\n", encoding="utf-8")
        r_b_self = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_b_self.returncode, 0, msg=f"stdout:\n{r_b_self.stdout}\nstderr:\n{r_b_self.stderr}")
        self.assertNotIn("RecursionError", r_b_self.stderr)
        self.assertIn("circular bundle reference detected: .context.bundle -> ./self.bundle ->", r_b_self.stderr)

        loop_pkg = pkg_dir / "vitalio" / "loop_pkg" / "agents"
        loop_pkg.mkdir(parents=True)
        (loop_pkg / "loop_pkg.bundle").write_text(
            "bundle vitalio/loop_pkg:loop_pkg\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text("bundle vitalio/loop_pkg\n", encoding="utf-8")
        r_b_alias = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_b_alias.returncode, 0, msg=f"stdout:\n{r_b_alias.stdout}\nstderr:\n{r_b_alias.stderr}")
        self.assertNotIn("RecursionError", r_b_alias.stderr)
        self.assertIn(
            "circular bundle reference detected: .context.bundle -> vitalio/loop_pkg -> vitalio/loop_pkg:loop_pkg",
            r_b_alias.stderr,
        )

        # 5. Multi-step bundle cycle and cycle back to .context.bundle fail fast
        b1 = self.tmp / "b1.bundle"
        b2 = self.tmp / "b2.bundle"
        b3 = self.tmp / "b3.bundle"
        b1.write_text("bundle ./b2.bundle\n", encoding="utf-8")
        b2.write_text("bundle ./b3.bundle\n", encoding="utf-8")
        b3.write_text(f"bundle {b1.resolve().as_posix()}\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text("bundle ./b1.bundle\n", encoding="utf-8")
        r_b_multi = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_b_multi.returncode, 0, msg=f"stdout:\n{r_b_multi.stdout}\nstderr:\n{r_b_multi.stderr}")
        self.assertNotIn("RecursionError", r_b_multi.stderr)
        self.assertIn(
            "circular bundle reference detected: .context.bundle -> ./b1.bundle -> ./b2.bundle -> ./b3.bundle ->",
            r_b_multi.stderr,
        )

        b_root = self.tmp / "back_to_root.bundle"
        b_root.write_text("bundle ./.context.bundle\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text("bundle ./back_to_root.bundle\n", encoding="utf-8")
        r_b_root = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_b_root.returncode, 0, msg=f"stdout:\n{r_b_root.stdout}\nstderr:\n{r_b_root.stderr}")
        self.assertNotIn("RecursionError", r_b_root.stderr)
        self.assertIn(
            "circular bundle reference detected: .context.bundle -> ./back_to_root.bundle -> ./.context.bundle",
            r_b_root.stderr,
        )

        # 6. Non-circular diamond bundle references succeed
        shared_b = self.tmp / "diamond_shared.bundle"
        shared_b.write_text("bundle vitalio/agents-rules:core\n", encoding="utf-8")
        branch_b = self.tmp / "diamond_branch.bundle"
        branch_b.write_text(
            f"bundle {shared_b.as_posix()}\n"
            "rule vitalio/agents-rules:stack/python-cli\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            f"bundle {shared_b.as_posix()}\n"
            f"bundle {branch_b.as_posix()}\n",
            encoding="utf-8",
        )
        r_diamond = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_diamond)
        self.assertIn("Python 3.9+ compatibility", r_diamond.stdout)

    def test_agents_package_dir_domain_bundles_and_relative_paths(self):
        pkg_root = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        mod_pkg = pkg_root / "vitalio" / "modern_pkg"
        (mod_pkg / "agents" / "core").mkdir(parents=True)
        (mod_pkg / "agents" / "coding").mkdir(parents=True)
        (mod_pkg / "agents" / "stack" / "python").mkdir(parents=True)
        (mod_pkg / "custom" / "sub").mkdir(parents=True)

        (mod_pkg / "agents" / "AGENTS.md").write_text("# Ignored repo AGENTS.md\n", encoding="utf-8")
        (mod_pkg / "agents" / "README.md").write_text("# Ignored repo README.md\n", encoding="utf-8")
        (mod_pkg / "agents" / "core" / "axiom.md").write_text(
            "# Description: Core axiom\n- Canonical agents/ core axiom body.\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "coding" / "arch.md").write_text(
            "# Description: Coding arch\n- Coding architecture rule body.\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "coding" / "coding.bundle").write_text(
            "# Description: Coding domain bundle\n"
            "rule coding/arch\n"
            "rule ./local_coding.md\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "coding" / "local_coding.md").write_text(
            "# Description: Local coding rule\n- Relative rule inside coding domain.\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "stack" / "python" / "python.bundle").write_text(
            "# Description: Python stack bundle\n"
            "rule stack/python/typing\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "stack" / "python" / "typing.md").write_text(
            "# Description: Python typing\n- Postponed annotations rule.\n",
            encoding="utf-8",
        )
        (mod_pkg / "agents" / "default.bundle").write_text(
            "# Description: Default modern bundle\n"
            "rule core/axiom\n",
            encoding="utf-8",
        )
        (mod_pkg / "custom" / "sub" / "extra.md").write_text(
            "# Description: Custom relative rule\n- Explicit package-relative rule body.\n",
            encoding="utf-8",
        )
        (mod_pkg / "custom" / "sub" / "extra.bundle").write_text(
            "# Description: Custom relative bundle\n"
            "rule ./extra.md\n",
            encoding="utf-8",
        )

        # 1. --list discovers rules and bundles under agents/ and ignores AGENTS.md / README.md
        r_list = self._run(
            [str(SCRIPT), "--list", "vitalio/modern_pkg"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_list)
        self.assertIn("vitalio/modern_pkg:core/axiom", r_list.stdout)
        self.assertIn("vitalio/modern_pkg:coding/coding", r_list.stdout)
        self.assertIn("vitalio/modern_pkg:default", r_list.stdout)
        self.assertNotIn(":agents", r_list.stdout)
        self.assertNotIn(":readme", r_list.stdout)

        # 2. owner/repo resolves agents/default.bundle when agents/<repo>.bundle is absent
        r_def = self._run(
            [str(SCRIPT), "--bundle", "vitalio/modern_pkg", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_def)
        self.assertIn("Canonical agents/ core axiom body.", r_def.stdout)

        # 3. owner/repo prefers agents/<repo>.bundle over agents/default.bundle when present
        (mod_pkg / "agents" / "modern_pkg.bundle").write_text(
            "# Description: Repo-named bundle\n"
            "rule core/axiom\n"
            "rule stack/python/typing\n",
            encoding="utf-8",
        )
        r_repo = self._run(
            [str(SCRIPT), "--bundle", "vitalio/modern_pkg", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_repo)
        self.assertIn("Canonical agents/ core axiom body.", r_repo.stdout)
        self.assertIn("Postponed annotations rule.", r_repo.stdout)

        # 4. owner/repo:domain -> agents/domain/domain.bundle and nested stack/python -> agents/stack/python/python.bundle
        r_dom = self._run(
            [str(SCRIPT), "--bundle", "vitalio/modern_pkg:coding", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_dom)
        self.assertIn("Coding architecture rule body.", r_dom.stdout)
        self.assertIn("Relative rule inside coding domain.", r_dom.stdout)

        r_nested = self._run(
            [str(SCRIPT), "--bundle", "vitalio/modern_pkg:stack/python", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_nested)
        self.assertIn("Postponed annotations rule.", r_nested.stdout)

        # 5. Explicit relative file paths inside a package (owner/repo:path/to/file)
        r_rel_rule = self._run(
            [str(SCRIPT), "--rule", "vitalio/modern_pkg:custom/sub/extra.md"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_rel_rule)
        self.assertIn("Explicit package-relative rule body.", r_rel_rule.stdout)

        r_rel_bundle = self._run(
            [str(SCRIPT), "--bundle", "vitalio/modern_pkg:custom/sub/extra.bundle", "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_rel_bundle)
        self.assertIn("Explicit package-relative rule body.", r_rel_bundle.stdout)

        # Path traversal escaping package root fails fast
        r_escape = self._run(
            [str(SCRIPT), "--rule", "vitalio/modern_pkg:../../outside.md"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_escape.returncode, 0)
        self.assertIn("escapes package root", r_escape.stderr)

    def test_explicit_ref_fetches_remote_ref_instead_of_unpinned_local_override(self):
        pkg_root = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        local_unpinned = pkg_root / "vitalio" / "ref_pkg" / "agents"
        local_unpinned.mkdir(parents=True)
        (local_unpinned / "info.md").write_text(
            "# Description: Local unpinned\n- UNPINNED_LOCAL_WORKING_TREE\n",
            encoding="utf-8",
        )
        (local_unpinned / "ref_pkg.bundle").write_text(
            "rule info\n",
            encoding="utf-8",
        )

        # Create an offline git origin for vitalio/ref_pkg.git with tag v1.0 and a later main commit
        remotes_dir = self.tmp / "remotes" / "vitalio"
        remote_repo = remotes_dir / "ref_pkg.git"
        (remote_repo / "agents").mkdir(parents=True)
        self._git(remote_repo, "init", "-q")
        self._git(remote_repo, "symbolic-ref", "HEAD", "refs/heads/main")
        (remote_repo / "agents" / "info.md").write_text(
            "# Description: Pinned v1.0\n- PINNED_TAG_V1_0_BODY\n",
            encoding="utf-8",
        )
        (remote_repo / "agents" / "ref_pkg.bundle").write_text(
            "rule info\n",
            encoding="utf-8",
        )
        (remote_repo / "custom" ).mkdir()
        (remote_repo / "custom" / "pinned.md").write_text(
            "# Description: Custom pinned\n- CUSTOM_PINNED_REL_PATH\n",
            encoding="utf-8",
        )
        self._git(remote_repo, "add", ".")
        self._git(remote_repo, "commit", "-q", "-m", "release v1.0")
        self._git(remote_repo, "tag", "v1.0")

        (remote_repo / "agents" / "info.md").write_text(
            "# Description: Main head\n- REMOTE_MAIN_HEAD_BODY\n",
            encoding="utf-8",
        )
        self._git(remote_repo, "add", ".")
        self._git(remote_repo, "commit", "-q", "-m", "advance main")

        env = {
            **os.environ,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{remotes_dir.parent.as_uri()}/.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/",
        }

        # Unpinned vitalio/ref_pkg uses CONTEXT_BUNDLE_LOCAL_PKG_DIR
        r_unpinned = self._run(
            [str(SCRIPT), "--rule", "vitalio/ref_pkg:info"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_unpinned)
        self.assertIn("UNPINNED_LOCAL_WORKING_TREE", r_unpinned.stdout)

        # Explicit @v1.0 fetches the requested ref into cache instead of returning unpinned local tree
        r_pinned = self._run(
            [str(SCRIPT), "--rule", "vitalio/ref_pkg@v1.0:info"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pinned)
        self.assertIn("PINNED_TAG_V1_0_BODY", r_pinned.stdout)
        self.assertNotIn("UNPINNED_LOCAL_WORKING_TREE", r_pinned.stdout)
        self.assertTrue((self.tmp / "cache" / "packages" / "vitalio" / "ref_pkg@v1.0").is_dir())

        # Explicit @v1.0 with explicit relative file path inside package
        r_pinned_rel = self._run(
            [str(SCRIPT), "--rule", "vitalio/ref_pkg@v1.0:custom/pinned.md"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pinned_rel)
        self.assertIn("CUSTOM_PINNED_REL_PATH", r_pinned_rel.stdout)

        # Explicit @v1.0 on bundle shorthand vitalio/ref_pkg@v1.0
        r_pinned_bundle = self._run(
            [str(SCRIPT), "--bundle", "vitalio/ref_pkg@v1.0", "--plain"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pinned_bundle)
        self.assertIn("PINNED_TAG_V1_0_BODY", r_pinned_bundle.stdout)

        # Explicit @v1.0 on rule shorthand vitalio/ref_pkg@v1.0 (sole rule fallback)
        r_pinned_rule_shorthand = self._run(
            [str(SCRIPT), "--rule", "vitalio/ref_pkg@v1.0"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pinned_rule_shorthand)
        self.assertIn("PINNED_TAG_V1_0_BODY", r_pinned_rule_shorthand.stdout)

    def test_package_rule_shorthand_resolution_order_and_ambiguity_rejection(self):
        pkg_root = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])

        # 1. Sole rule in agents/*.md (e.g. vitalio/todo-md -> agents/todo.md -> vitalio/todo-md:todo)
        todo_pkg = pkg_root / "vitalio" / "todo-md" / "agents"
        todo_pkg.mkdir(parents=True)
        (todo_pkg / "todo.md").write_text(
            "# Description: Todo rule\n- SOLE_RULE_TODO_MD_BODY\n",
            encoding="utf-8",
        )
        mod = self._load_bundle_module()
        items_sole = mod.collect_directive_items("rule", "vitalio/todo-md", work_dir=self.tmp)
        self.assertEqual(len(items_sole), 1)
        self.assertEqual(items_sole[0][0], "vitalio/todo-md:todo")
        self.assertIn("SOLE_RULE_TODO_MD_BODY", items_sole[0][2])

        # 2. agents/default.md preferred when multiple rules exist and <repo>.md is absent
        (todo_pkg / "extra.md").write_text(
            "# Description: Extra rule\n- EXTRA_RULE_BODY\n",
            encoding="utf-8",
        )
        r_ambig = self._run(
            [str(SCRIPT), "--rule", "vitalio/todo-md"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_ambig.returncode, 0)
        self.assertIn("unknown rule", r_ambig.stderr)

        (todo_pkg / "default.md").write_text(
            "# Description: Default rule\n- DEFAULT_RULE_TODO_MD_BODY\n",
            encoding="utf-8",
        )
        items_def = mod.collect_directive_items("rule", "vitalio/todo-md", work_dir=self.tmp)
        self.assertEqual(items_def[0][0], "vitalio/todo-md:default")
        self.assertIn("DEFAULT_RULE_TODO_MD_BODY", items_def[0][2])

        # 3. agents/<repo>.md (with '-' / '_' normalization) preferred over agents/default.md
        (todo_pkg / "todo-md.md").write_text(
            "# Description: Repo-named rule\n- REPO_NAMED_TODO_MD_BODY\n",
            encoding="utf-8",
        )
        items_repo = mod.collect_directive_items("rule", "vitalio/todo-md", work_dir=self.tmp)
        self.assertEqual(items_repo[0][0], "vitalio/todo-md:todo-md")
        self.assertIn("REPO_NAMED_TODO_MD_BODY", items_repo[0][2])

    def test_root_targets_require_explicit_package_or_local_agents_and_no_intra_pkg_shorthand_fallback(self):
        from unittest import mock

        repo = self.tmp / "no_default_pkg_repo"
        repo.mkdir()

        with self.subTest(case="unprefixed root rule or bundle without local agents/ fails fast"):
            for cmd_args, target in (
                (["--rule", "core"], "core"),
                (["--bundle", "core"], "core"),
            ):
                r_unpref = self._run([str(SCRIPT), *cmd_args], cwd=str(repo))
                self.assertNotEqual(r_unpref.returncode, 0)
                self.assertIn(f"missing package prefix in {target!r}", r_unpref.stderr)

        with self.subTest(case="unprefixed root rule or bundle resolves from current repository local agents/"):
            (repo / "agents").mkdir()
            (repo / "agents" / "my_rule.md").write_text(
                "# Description: Local rule\n- LOCAL_AGENTS_RULE_BODY\n",
                encoding="utf-8",
            )
            (repo / "agents" / "my_bundle.bundle").write_text(
                "# Description: Local bundle\nrule my_rule\n",
                encoding="utf-8",
            )
            r_local_rule = self._run([str(SCRIPT), "--rule", "my_rule"], cwd=str(repo))
            self._assert_ok(r_local_rule)
            self.assertIn("LOCAL_AGENTS_RULE_BODY", r_local_rule.stdout)

            r_local_bundle = self._run([str(SCRIPT), "--bundle", "my_bundle", "--plain"], cwd=str(repo))
            self._assert_ok(r_local_bundle)
            self.assertIn("LOCAL_AGENTS_RULE_BODY", r_local_bundle.stdout)

        with self.subTest(case="nested bundle resolves sibling-owner repo shorthand but fails fast on intra-package typos"):
            mod = self._load_bundle_module()
            pkg_root = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
            todo_pkg = pkg_root / "vitalio" / "todo-md" / "agents"
            todo_pkg.mkdir(parents=True, exist_ok=True)
            (todo_pkg / "todo.md").write_text(
                "# Description: Todo rule\n- NESTED_REPO_SHORTHAND_TODO_BODY\n",
                encoding="utf-8",
            )
            adapters_dir = pkg_root / "agents" / "adapters"
            adapters_dir.mkdir(parents=True, exist_ok=True)
            (adapters_dir / "todo-md.bundle").write_text(
                "# Description: Todo-md adapter\n"
                "rule vitalio/todo-md\n"
                "if role\n"
                "    rule role/{{role:}}\n",
                encoding="utf-8",
            )

            # 1. rule vitalio/todo-md inside vitalio/agents-rules:adapters/todo-md resolves to vitalio/todo-md:todo
            assembled_ok, _ = mod.build_bundle(
                work_dir=repo,
                cli_bundles=["vitalio/agents-rules:adapters/todo-md"],
            )
            _, ok_frags = self._extract_fragments(assembled_ok)
            ok_rules = [(m["id"], b) for m, b in ok_frags if m["kind"] == "rule" and m["id"] != "vitalio/context-bundle:context"]
            self.assertEqual([r[0] for r in ok_rules], ["vitalio/todo-md:todo"])
            self.assertIn("NESTED_REPO_SHORTHAND_TODO_BODY", ok_rules[0][1])

            r_adapter_ok = self._run(
                [str(SCRIPT), "--bundle", "vitalio/agents-rules:adapters/todo-md", "--plain"],
                cwd=str(repo),
            )
            self._assert_ok(r_adapter_ok)
            self.assertIn("NESTED_REPO_SHORTHAND_TODO_BODY", r_adapter_ok.stdout)

            # 2. Intra-package typos (role/reivew, core/isolatoin) fail in default_pkg without git clone fallback
            (adapters_dir / "typo_core.bundle").write_text(
                "rule core/isolatoin\n",
                encoding="utf-8",
            )
            with mock.patch.object(mod, "_ensure_remote_package", wraps=mod._ensure_remote_package) as spy_remote:
                for b_target, cli_extra, bad_rule in (
                    ("vitalio/agents-rules:adapters/todo-md", ["role=reivew"], "role/reivew"),
                    ("vitalio/agents-rules:default", ["role=reivew"], "role/reivew"),
                    ("vitalio/agents-rules:adapters/typo_core", [], "core/isolatoin"),
                ):
                    r_typo_cli = self._run(
                        [str(SCRIPT), "--bundle", b_target, *cli_extra],
                        cwd=str(repo),
                    )
                    self.assertNotEqual(r_typo_cli.returncode, 0)
                    self.assertIn(f"unknown rule {bad_rule!r} in package 'vitalio/agents-rules'", r_typo_cli.stderr)
                    for call in spy_remote.call_args_list:
                        self.assertNotEqual(call.args[0], bad_rule)

                    with self.assertRaises(SystemExit) as ctx:
                        mod.build_bundle(
                            work_dir=repo,
                            cli_bundles=[b_target],
                            cli_vars={"role": "reivew"} if cli_extra else None,
                        )
                    self.assertIn(f"unknown rule {bad_rule!r} in package 'vitalio/agents-rules'", str(ctx.exception))
                    for call in spy_remote.call_args_list:
                        self.assertNotEqual(call.args[0], bad_rule)

        with self.subTest(case="_ensure_remote_package disables interactive git terminal prompts"):
            import subprocess as sp

            mod = self._load_bundle_module()
            fake_cp = sp.CompletedProcess(args=["git"], returncode=128, stdout="", stderr="fatal: repository not found")
            env_no_local = {k: v for k, v in os.environ.items() if k != "CONTEXT_BUNDLE_LOCAL_PKG_DIR"}
            with mock.patch.dict(os.environ, env_no_local, clear=True), mock.patch.object(
                mod.subprocess, "run", return_value=fake_cp
            ) as mock_run:
                with self.assertRaises(SystemExit) as ctx:
                    mod._ensure_remote_package("nonexistent_owner/nonexistent_repo", refresh=True)
                self.assertIn("failed to fetch package", str(ctx.exception))
                self.assertEqual(mock_run.call_count, 1)
                _, kwargs = mock_run.call_args
                self.assertIs(kwargs.get("stdin"), sp.DEVNULL)
                self.assertEqual(kwargs.get("env", {}).get("GIT_TERMINAL_PROMPT"), "0")


    def test_leading_dot_builtins_if_interpolation_and_let_rebinding(self):
        mod = self._load_bundle_module()
        sub_dir = self.tmp / "sub_wdir"
        sub_dir.mkdir()
        bvars = mod.builtin_vars(sub_dir, piped=True, spec_dir=self.tmp)
        self.assertEqual(set(bvars.keys()), {".os", ".vcs", ".piped", ".workdir", ".dir"})
        self.assertEqual(bvars[".workdir"], str(sub_dir.resolve()))
        self.assertEqual(bvars[".dir"], str(self.tmp.resolve()))
        self.assertEqual(bvars[".piped"], "1")
        self.assertIn(bvars[".os"], ("linux", "macos"))
        self.assertNotIn("os", bvars)
        self.assertNotIn("vcs", bvars)
        self.assertNotIn("piped", bvars)

        # eval_if_condition interpolates {{var:default}} tokens before comparison
        vmap = {
            ".workdir": "/repo/main",
            "todo_md.dir": "/repo/other",
            "same_dir": "/repo/main",
        }
        self.assertTrue(mod.eval_if_condition("todo_md.dir and todo_md.dir!={{.workdir:}}", vmap))
        self.assertFalse(mod.eval_if_condition("same_dir and same_dir!={{.workdir:}}", vmap))
        self.assertTrue(mod.eval_if_condition("same_dir={{fallback_var:/repo/main}}", vmap))

        # collect_directive_items handles only 'rule' directives
        with self.assertRaises(SystemExit) as bad_kind_cm:
            mod.collect_directive_items("bundle", "vitalio/agents-rules:default", work_dir=self.tmp)
        self.assertIn("directive kind must be 'rule'", str(bad_kind_cm.exception))

        # parse_spec / build_bundle support mutable local let rebinding and reject readonly .var / child workdir & mount
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        (pkg_dir / "agents" / "rebind_test.md").write_text(
            "# Description: Rebind rule\n- CMD={{cmd:unset}} WDIR={{.workdir:}} DIR={{.dir:}}\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "rebind_test.bundle").write_text(
            "let cmd=todo\n"
            "if todo_md.dir and todo_md.dir!={{.workdir:}}\n"
            "    let cmd=todo -C {{todo_md.dir:}}\n"
            "rule rebind_test\n",
            encoding="utf-8",
        )
        body_default, _ = mod.build_bundle(
            work_dir=self.tmp,
            cli_bundles=["vitalio/agents-rules:rebind_test"],
            cli_vars={"todo_md.dir": str(self.tmp.resolve())},
            plain=True,
        )
        self.assertIn("CMD=todo ", body_default)

        body_rebound, _ = mod.build_bundle(
            work_dir=self.tmp,
            cli_bundles=["vitalio/agents-rules:rebind_test"],
            cli_vars={"todo_md.dir": "/custom/tasks"},
            plain=True,
        )
        self.assertIn("CMD=todo -C /custom/tasks ", body_rebound)

        body_cli_ovr, _ = mod.build_bundle(
            work_dir=self.tmp,
            cli_bundles=["vitalio/agents-rules:rebind_test"],
            cli_vars={"todo_md.dir": "/custom/tasks", "cmd": "my-todo"},
            plain=True,
        )
        self.assertIn("CMD=my-todo ", body_cli_ovr)

        for bad_name, bad_line, expected_err in (
            ("let_dot", "let .os=macos\nrule rebind_test\n", "leading-dot builtin variables are read-only"),
            ("export_dot", "export .workdir\nrule rebind_test\n", "leading-dot builtin variables are read-only"),
            ("child_workdir", "workdir .\nrule rebind_test\n", "'workdir' directive is only allowed in root .context.bundle"),
            ("child_mount", "mount .\nrule rebind_test\n", "'mount' directive is only allowed in root .context.bundle"),
        ):
            with self.subTest(bad_case=bad_name):
                (pkg_dir / "agents" / f"bad_{bad_name}.bundle").write_text(bad_line, encoding="utf-8")
                with self.assertRaises(SystemExit) as cm:
                    mod.parse_spec(f"bundle vitalio/agents-rules:bad_{bad_name}\n", work_dir=self.tmp)
                self.assertIn(expected_err, str(cm.exception))

    def test_double_brace_vars_single_brace_preservation_and_skill_md_support(self):
        mod = self._load_bundle_module()
        # 1. {{var}} defaults to "" and {{var:default}} uses default; single-brace literals are untouched
        tpl = (
            "cmd={{cmd}} fallback={{cmd:todo}} unset={{missing}} "
            "js={timeout: 60_000} obj={rules: raw_rules} "
            "bash=${XDG_STATE_HOME:-~/.local/state} py={idx:02d}"
        )
        rendered_empty = mod._render_rule_vars(tpl, {})
        self.assertEqual(
            rendered_empty,
            "cmd= fallback=todo unset= js={timeout: 60_000} obj={rules: raw_rules} "
            "bash=${XDG_STATE_HOME:-~/.local/state} py={idx:02d}",
        )
        rendered_set = mod._render_rule_vars(tpl, {"cmd": "custom-todo", "missing": "found"})
        self.assertEqual(
            rendered_set,
            "cmd=custom-todo fallback=custom-todo unset=found js={timeout: 60_000} obj={rules: raw_rules} "
            "bash=${XDG_STATE_HOME:-~/.local/state} py={idx:02d}",
        )
        self.assertTrue(mod.eval_if_condition("todo_md.dir!={{.workdir}}", {".workdir": "/a", "todo_md.dir": "/b"}))
        self.assertFalse(mod.eval_if_condition("todo_md.dir!={{.workdir}}", {".workdir": "/a", "todo_md.dir": "/a"}))

        # 2. _parse_md_text strips leading YAML frontmatter and extracts description / name
        skill_raw = (
            "---\n"
            "name: unblocker-sbr-test\n"
            "description: \"Use when writing or running sbr_test scenarios.\"\n"
            "---\n\n"
            "# Unblocker SBR Test\n\n"
            "Wait with `{timeout: 60_000}` and `{rules: raw_rules}` in `{{.workdir:~/zon1}}`.\n"
        )
        desc, body = mod._parse_md_text(skill_raw, "fallback")
        self.assertEqual(desc, "Use when writing or running sbr_test scenarios.")
        self.assertNotIn("name: unblocker-sbr-test", body)
        self.assertNotIn("# Unblocker SBR Test", body)
        self.assertIn("{timeout: 60_000}", body)
        self.assertIn("{rules: raw_rules}", body)

        name_only_raw = "---\nname: custom-skill-name\n---\n# Title\nSkill body line.\n"
        desc_name, body_name = mod._parse_md_text(name_only_raw, "fallback")
        self.assertEqual(desc_name, "custom-skill-name")
        self.assertEqual(body_name, "Skill body line.")

        # 3. _load_package_from_dir discovers skills/*/SKILL.md and <pkg_dir>/*/SKILL.md, and rule resolves <dir>/SKILL.md
        skills_container = self.tmp / "ext_repo"
        sbr_dir = skills_container / "pkg" / "svc" / "unblocker" / "skills" / "unblocker-sbr-test"
        sbr_dir.mkdir(parents=True)
        (sbr_dir / "SKILL.md").write_text(skill_raw, encoding="utf-8")
        other_dir = skills_container / "pkg" / "svc" / "unblocker" / "skills" / "unblocking"
        other_dir.mkdir(parents=True)
        (other_dir / "SKILL.md").write_text(
            "---\nname: unblocking\ndescription: End-to-end domain unblocking workflow.\n---\n# Unblocking\nBody.\n",
            encoding="utf-8",
        )

        # Listing both the parent directory with skills/ and the skills/ directory itself
        for list_target in (
            skills_container / "pkg" / "svc" / "unblocker",
            skills_container / "pkg" / "svc" / "unblocker" / "skills",
        ):
            r_list = self._run([str(SCRIPT), "--list", str(list_target)], cwd=str(self.tmp))
            self._assert_ok(r_list)
            self.assertIn("unblocker-sbr-test", r_list.stdout)
            self.assertIn("Use when writing or running sbr_test scenarios.", r_list.stdout)
            self.assertIn("unblocking", r_list.stdout)
            self.assertIn("End-to-end domain unblocking workflow.", r_list.stdout)

        # Including a skill directory via rule (both direct path and relative to workdir)
        tickets_dir = self.tmp / "tickets_ws"
        tickets_dir.mkdir()
        (tickets_dir / ".context.bundle").write_text(
            f"workdir {skills_container.as_posix()}\n"
            "rule pkg/svc/unblocker/skills/unblocker-sbr-test\n",
            encoding="utf-8",
        )
        r_bundle = self._run([str(SCRIPT), "--plain"], cwd=str(tickets_dir))
        self._assert_ok(r_bundle)
        self.assertIn("{timeout: 60_000}", r_bundle.stdout)
        self.assertIn("{rules: raw_rules}", r_bundle.stdout)
        self.assertIn(f"in `{skills_container.resolve().as_posix()}`.", r_bundle.stdout)
        self.assertNotIn("description: ", r_bundle.stdout)


    def test_upgraded_if_condition_syntax_unary_pipe_and_or_precedence_and_invariance(self):
        mod = self._load_bundle_module()
        vmap = {
            ".os": "linux",
            ".vcs": "git",
            ".piped": "",
            ".workdir": "/repo/main",
            "todo_md.status": "NEXT",
            "todo_md.dir": "/repo/other",
            "role": "",
            "fallback_status": "NEXT",
        }

        # Unary <key> and !<key>
        self.assertTrue(mod.eval_if_condition("todo_md.status", vmap))
        self.assertFalse(mod.eval_if_condition("!todo_md.status", vmap))
        self.assertTrue(mod.eval_if_condition("!role", vmap))
        self.assertFalse(mod.eval_if_condition("role", vmap))
        self.assertTrue(mod.eval_if_condition("!.piped", vmap))
        self.assertFalse(mod.eval_if_condition(".piped", vmap))

        # Pipe '|' value alternatives and template interpolation per option
        self.assertTrue(mod.eval_if_condition("todo_md.status=WIP|NEXT", vmap))
        self.assertFalse(mod.eval_if_condition("todo_md.status=HOLD|DONE", vmap))
        self.assertTrue(mod.eval_if_condition("todo_md.status!=HOLD|DONE", vmap))
        self.assertFalse(mod.eval_if_condition("todo_md.status!=WIP|NEXT", vmap))
        self.assertTrue(mod.eval_if_condition("todo_md.status=HOLD|{{fallback_status:WIP}}", vmap))

        # Boolean 'and' / 'or' precedence ('and' binds tighter than 'or')
        # False and False or True -> True
        self.assertTrue(
            mod.eval_if_condition("role=work and .piped or todo_md.status=WIP|NEXT", vmap)
        )
        # True or False and False -> True
        self.assertTrue(
            mod.eval_if_condition("todo_md.status=WIP|NEXT or role=work and .piped", vmap)
        )
        # False and True or False and True -> False
        self.assertFalse(
            mod.eval_if_condition("role and todo_md.status=NEXT or .piped and .os=linux", vmap)
        )
        # Complex conjunctions
        self.assertTrue(
            mod.eval_if_condition("todo_md.dir and todo_md.dir!={{.workdir}} and !.piped", vmap)
        )

        # _cond_is_invariant with unary, pipe, and/or tokens (dotless os/vcs are NOT invariant builtins)
        dyn = {"role", "task", ".piped", "todo_md.status"}
        self.assertTrue(mod._cond_is_invariant(".os=linux|macos and .vcs=git|cvs", dyn))
        self.assertTrue(mod._cond_is_invariant(".vcs and !.os", dyn))
        self.assertFalse(mod._cond_is_invariant("os=linux", dyn))
        self.assertFalse(mod._cond_is_invariant("vcs=git", dyn))
        self.assertFalse(mod._cond_is_invariant("!.piped", dyn))
        self.assertFalse(mod._cond_is_invariant(".os=linux or role=work", dyn))
        self.assertFalse(mod._cond_is_invariant(".os={{role:linux}}", dyn))

        # Nested if blocks and if/elif/else fallthrough joined with canonical "and"
        nested_spec = (
            "if role=work|design|review\n"
            "    if lifecycle=1\n"
            "        rule vitalio/agents-rules:vcs/git\n"
            "if .os=linux\n"
            "    if .vcs=git\n"
            "        rule vitalio/agents-rules:core/ssot\n"
            "if role=plan\n"
            "    rule vitalio/agents-rules:role/plan\n"
            "elif task=F99\n"
            "    rule vitalio/agents-rules:role/audit\n"
            "else\n"
            "    rule vitalio/agents-rules:core/lang\n"
        )
        # Condition negation and conjunction helpers preserve valid condition syntax & boolean truth tables
        self.assertEqual(mod.negate_if_condition("role=work|design|review"), "role!=work|design|review")
        self.assertEqual(mod.negate_if_condition("role!=work|design"), "role=work|design")
        self.assertEqual(mod.negate_if_condition("role"), "!role")
        self.assertEqual(mod.negate_if_condition("!role"), "role")
        self.assertEqual(mod.negate_if_condition("title='foo bar'"), "title!='foo bar'")
        self.assertEqual(mod.negate_if_condition("role=plan or task=F99"), "role!=plan and task!=F99")
        self.assertEqual(mod.negate_if_condition("role=work and lifecycle=1"), "role!=work or lifecycle!=1")
        self.assertEqual(
            mod.negate_if_condition("role=work and lifecycle=1 or task=F99"),
            "role!=work and task!=F99 or lifecycle!=1 and task!=F99",
        )
        for expr in (
            "a=1",
            "a!=1|2",
            "a",
            "!a",
            "a=1 or b=2",
            "a=1 and b=2",
            "a=1 and b=2 or c=3",
        ):
            neg_expr = mod.negate_if_condition(expr)
            for va in ("", "1", "2"):
                for vb in ("", "2", "9"):
                    for vc in ("", "3"):
                        env_sample = {"a": va, "b": vb, "c": vc}
                        self.assertEqual(
                            mod.eval_if_condition(neg_expr, env_sample),
                            not mod.eval_if_condition(expr, env_sample),
                        )

        stripped = mod.strip_if_blocks_and_lines(nested_spec)
        self.assertEqual(
            stripped,
            [
                ("role=work|design|review and lifecycle=1", "rule vitalio/agents-rules:vcs/git"),
                (".os=linux and .vcs=git", "rule vitalio/agents-rules:core/ssot"),
                ("role=plan", "rule vitalio/agents-rules:role/plan"),
                ("elif task=F99", "rule vitalio/agents-rules:role/audit"),
                ("else", "rule vitalio/agents-rules:core/lang"),
            ],
        )
        deep_stripped = mod.strip_if_blocks_and_lines(
            "if role=plan or role=review\n"
            "    rule r_top\n"
            "elif task=F99\n"
            "    if .vcs=git\n"
            "        rule r_elif_nested\n"
            "else\n"
            "    if .os=linux\n"
            "        rule r_else_nested\n"
        )
        self.assertEqual(
            deep_stripped,
            [
                ("role=plan or role=review", "rule r_top"),
                ("role!=plan and role!=review and task=F99 and .vcs=git", "rule r_elif_nested"),
                ("role!=plan and role!=review and task!=F99 and .os=linux", "rule r_else_nested"),
            ],
        )

        nested_bdir = self.tmp / "agents"
        nested_bdir.mkdir(parents=True, exist_ok=True)
        (nested_bdir / "nested_cond.bundle").write_text(
            "# Description: Nested condition bundle\n" + nested_spec,
            encoding="utf-8",
        )
        parsed_entries = mod.parse_spec(
            f"bundle {(nested_bdir / 'nested_cond.bundle').as_posix()}\n",
            cli_vars={"role": "work", "lifecycle": "1", ".os": "linux", ".vcs": "git"},
            work_dir=self.tmp,
        )
        inv_map: dict[str, bool] = {}
        collected = []
        for e_kind, e_val, e_cond, e_chain in parsed_entries:
            if e_kind == "directive":
                d_parts = mod.shlex.split(e_val)
                d_tgt, d_vmap = mod._parse_directive_tokens(d_parts[1:], "context")
                collected.extend(
                    mod.collect_directive_items(
                        d_parts[0],
                        d_tgt,
                        cli_vars=d_vmap,
                        work_dir=self.tmp,
                        chain=e_chain,
                        cond_expr=e_cond,
                        dynamic_vars={"role", "lifecycle", "task"},
                        rule_invariance=inv_map,
                    )
                )
        collected_ids = [uid for uid, _p, _b, _c in collected]
        self.assertEqual(
            collected_ids,
            [
                "vitalio/agents-rules:vcs/git",
                "vitalio/agents-rules:core/ssot",
                "vitalio/agents-rules:core/lang",
            ],
        )
        by_cond = {mod.shlex.split(v)[1]: c for k, v, c, _ch in parsed_entries if k == "directive"}
        self.assertEqual(by_cond["vitalio/agents-rules:core/lang"], "role!=plan and task!=F99")
        self.assertFalse(inv_map["vitalio/agents-rules:vcs/git"])
        self.assertTrue(inv_map["vitalio/agents-rules:core/ssot"])
        self.assertFalse(inv_map["vitalio/agents-rules:core/lang"])

        # Syntax error checks for removed shims, malformed boolean operators, and variable names
        for bad_cond, expected_msg in (
            ("todo_md.status=WIP,NEXT", "comma ',' is not supported in condition 'todo_md.status=WIP,NEXT'"),
            ("todo_md.status!=WIP,NEXT", "use '|' to separate values (e.g. 'todo_md.status!=WIP|NEXT')"),
            ("role=", "empty comparison 'role=' is not supported in 'if role='; use unary 'if !role'"),
            ("role!=", "empty comparison 'role!=' is not supported in 'if role!='; use unary 'if role'"),
            ("todo_md.dir todo_md.dir!={{.workdir}}", "missing 'and' or 'or' before 'todo_md.dir!={{.workdir}}'"),
            ("role=work .os=linux", "missing 'and' or 'or' before '.os=linux'"),
            ("role=work|plan|", "empty value in condition 'role=work|plan|'"),
            ("and role=work", "unexpected boolean operator 'and'"),
            ("or role=work", "unexpected boolean operator 'or'"),
            ("role=work and", "trailing boolean operator 'and'"),
            ("role=work or", "trailing boolean operator 'or'"),
            ("role=work and or .os=linux", "unexpected boolean operator 'or'"),
            ("!123bad", "invalid variable name '123bad'"),
            ("123bad", "invalid variable name '123bad'"),
        ):
            with self.subTest(bad_cond=bad_cond):
                with self.assertRaises(SystemExit) as cm:
                    mod.eval_if_condition(bad_cond, vmap)
                self.assertIn(expected_msg, str(cm.exception))

    def test_embedded_bundle_rule_on_demand_offline_and_listing(self):
        offline_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("CONTEXT_BUNDLE_LOCAL_PKG_DIR",)
        }
        # 1. --list vitalio/context-bundle works offline and lists both 'bundle' and 'context'
        r_list = self._run(
            [str(SCRIPT), "--list", "vitalio/context-bundle"],
            cwd=str(self.tmp),
            env=offline_env,
        )
        self._assert_ok(r_list)
        self.assertIn("vitalio/context-bundle:bundle", r_list.stdout)
        self.assertIn("vitalio/context-bundle:context", r_list.stdout)
        self.assertIn("Declarative .context.bundle and .bundle directive language reference", r_list.stdout)

        # 2. --rule vitalio/context-bundle:bundle works offline and substitutes custom prog_name
        r_rule = self._run(
            [str(SCRIPT), "--rule", "vitalio/context-bundle:bundle", "cmd=custom-ctx"],
            cwd=str(self.tmp),
            env=offline_env,
        )
        self._assert_ok(r_rule)
        self.assertIn("Declarative `.context.bundle` & `.bundle` directive reference (`custom-ctx`):", r_rule.stdout)
        self.assertIn("`custom-ctx --trust`", r_rule.stdout)
        self.assertIn("`inherited_vars`", r_rule.stdout)
        self.assertNotIn("\r", r_rule.stdout)
        self.assertNotIn("\x00", r_rule.stdout)
        self.assertIn("`\\r`/`\\n`/`\\0`", r_rule.stdout)

        # 3. Default bundle build does NOT emit vitalio/context-bundle:bundle unless requested
        (self.tmp / ".context.bundle").write_text("prompt just_default\n", encoding="utf-8")
        r_def = self._run([str(SCRIPT)], cwd=str(self.tmp), env=offline_env)
        self._assert_ok(r_def)
        _, def_frags = self._extract_fragments(r_def.stdout)
        def_rule_ids = [m["id"] for m, _ in def_frags if m["kind"] == "rule"]
        self.assertEqual(def_rule_ids, ["vitalio/context-bundle:context"])

        # 4. Explicit 'rule vitalio/context-bundle:bundle' includes it in Layer 1 and works with --compile offline
        (self.tmp / ".context.bundle").write_text(
            "rule vitalio/context-bundle:bundle\n"
            "prompt with_bundle_rule\n",
            encoding="utf-8",
        )
        r_comp = self._run([str(SCRIPT), "--compile", "-C", str(self.tmp)], cwd=str(self.tmp), env=offline_env)
        self._assert_ok(r_comp)
        r_built = self._run([str(SCRIPT)], cwd=str(self.tmp), env=offline_env)
        self._assert_ok(r_built)
        _, built_frags = self._extract_fragments(r_built.stdout)
        built_rule_ids = [m["id"] for m, _ in built_frags if m["kind"] == "rule"]
        self.assertEqual(
            built_rule_ids,
            ["vitalio/context-bundle:bundle", "vitalio/context-bundle:context"],
        )


class TestPackageOverlay(AgentsBundleTestCase):
    def test_package_slug_variants(self):
        mod = self._load_bundle_module()
        cases = {
            "vitalio/agents-rules": "vitalio/agents-rules",
            "vitalio/agents-rules@v1": "vitalio/agents-rules@v1",
            "https://example.com/x/y.git": "https_example.com_x_y.git",
        }
        for spec, slug in cases.items():
            with self.subTest(spec=spec):
                self.assertEqual(mod.package_slug(spec), slug)
        with self.assertRaises(SystemExit):
            mod.package_slug("not a package")

    def test_package_overlay_takes_precedence_and_is_strict(self):
        mod = self._load_bundle_module()
        overlay = self.tmp / "overlay"
        (overlay / "vitalio/agents-rules/agents").mkdir(parents=True)
        (overlay / "vitalio/agents-rules@v2/agents").mkdir(parents=True)
        mod.set_package_overlay(overlay)
        try:
            self.assertEqual(mod._resolve_package_dir("vitalio/agents-rules"), overlay / "vitalio/agents-rules")
            self.assertEqual(mod._resolve_package_dir("vitalio/agents-rules@v2"), overlay / "vitalio/agents-rules@v2")
            with self.assertRaises(SystemExit) as cm:
                mod._resolve_package_dir("vitalio/missing")
            self.assertIn("not embedded in the compiled AGENTS.md block", str(cm.exception))
        finally:
            mod.set_package_overlay(None)
        self.assertEqual(mod._resolve_package_dir("vitalio/agents-rules"), self.tmp / "offline_rules_pkg")


if __name__ == "__main__":
    unittest.main()
