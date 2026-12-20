#!/usr/bin/env python3
"""Package discovery, git/URL cache, overlay, and --update-cache tests for context-bundle."""
import contextlib
import http.server
import importlib
import os
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestPackages(AgentsBundleTestCase):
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

    @contextlib.contextmanager
    def _serve_http(self, respond):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = respond(self.path).encode("utf-8")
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
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_update_cache_refreshes_url_files(self):
        payload = ["# Description: R\n- Remote rule body one.\n"]
        with self._serve_http(lambda _path: payload[0]) as base_url:
            url = f"{base_url}/remote_rule.md"
            cmd = [str(SCRIPT), "--rule", url]
            r1 = self._run(cmd, cwd=str(self.tmp))
            self._assert_ok(r1)
            self.assertIn("Remote rule body one.", r1.stdout)

            payload[0] = "# Description: R\n- Remote rule body two.\n"
            r_cached = self._run(cmd, cwd=str(self.tmp))
            self._assert_ok(r_cached)
            self.assertIn("Remote rule body one.", r_cached.stdout)

            ru = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp))
            self._assert_ok(ru)
            self.assertIn(f"url {url}: updated", ru.stdout)

            r2 = self._run(cmd, cwd=str(self.tmp))
            self._assert_ok(r2)
            self.assertIn("Remote rule body two.", r2.stdout)

            ru2 = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp))
            self._assert_ok(ru2)
            self.assertIn(f"url {url}: unchanged", ru2.stdout)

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

    def test_standalone_packages_module_catalog_and_slug(self):
        pkg_mod = importlib.import_module("src.packages")
        self.assertFalse(hasattr(pkg_mod, "_packages_rules_engine_fn"))
        self.assertEqual(pkg_mod.package_slug("vitalio/agents-rules@v1"), "vitalio/agents-rules@v1")
        rules_dict, bundles_dict = pkg_mod._get_package_catalog("vitalio/agents-rules", work_dir=self.tmp)
        self.assertIn("core/start", rules_dict)
        self.assertIn("default", bundles_dict)

    def test_file_url_reads_directly_without_caching_and_reflects_edits(self):
        local_dir = self.tmp / "dir space"
        local_dir.mkdir()
        rule_path = local_dir / "café.md"
        nested_path = local_dir / "nested.md"
        bundle_path = local_dir / "flow.bundle"
        rule_path.write_text("# Description: Direct\n- Direct file body v1.\n", encoding="utf-8")
        nested_path.write_text("# Description: Nested\n- Nested relative body v1.\n", encoding="utf-8")
        bundle_path.write_text(
            f"rule {rule_path.as_uri()}\n"
            "rule ./nested.md\n",
            encoding="utf-8",
        )
        urls_cache = self.tmp / "cache" / "urls"

        r1 = self._run([str(SCRIPT), "--bundle", bundle_path.as_uri(), "--plain"], cwd=str(self.tmp))
        self._assert_ok(r1)
        self.assertIn("Direct file body v1.", r1.stdout)
        self.assertIn("Nested relative body v1.", r1.stdout)
        self.assertFalse(urls_cache.exists())

        localhost_url = rule_path.as_uri().replace("file:///", "file://localhost/", 1)
        r_lh = self._run([str(SCRIPT), "--rule", localhost_url], cwd=str(self.tmp))
        self._assert_ok(r_lh)
        self.assertIn("Direct file body v1.", r_lh.stdout)
        self.assertFalse(urls_cache.exists())

        # Edits on disk take effect immediately without --refresh
        rule_path.write_text("# Description: Direct\n- Direct file body v2.\n", encoding="utf-8")
        nested_path.write_text("# Description: Nested\n- Nested relative body v2.\n", encoding="utf-8")
        r2 = self._run([str(SCRIPT), "--bundle", bundle_path.as_uri(), "--plain"], cwd=str(self.tmp))
        self._assert_ok(r2)
        self.assertIn("Direct file body v2.", r2.stdout)
        self.assertIn("Nested relative body v2.", r2.stdout)
        self.assertFalse(urls_cache.exists())

        # file:// remains classified as __url__ and rejected by --compile
        (self.tmp / ".context.bundle").write_text(f"rule {rule_path.as_uri()}\n", encoding="utf-8")
        r_comp = self._run([str(SCRIPT), "--compile", "-C", str(self.tmp)], cwd=str(self.tmp))
        self.assertNotEqual(r_comp.returncode, 0)
        self.assertIn("cannot compile", r_comp.stderr)

    def test_file_url_error_reporting_for_missing_target_and_invalid_host(self):
        missing_url = (self.tmp / "nonexistent_rule.md").as_uri()
        dir_url = self.tmp.as_uri()
        bad_host_url = "file://remotehost/tmp/rule.md"
        for case, bad_url in (
            ("missing_file", missing_url),
            ("directory_target", dir_url),
            ("unsupported_netloc", bad_host_url),
        ):
            with self.subTest(case=case):
                r = self._run([str(SCRIPT), "--rule", bad_url], cwd=str(self.tmp))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"failed to fetch {bad_url!r}:", r.stderr)
                self.assertFalse((self.tmp / "cache" / "urls").exists())

    def test_update_cache_prunes_legacy_file_urls_and_orphaned_origins(self):
        udir = self.tmp / "cache" / "urls"
        udir.mkdir(parents=True)
        deleted_url = (self.tmp / "deleted_local_rule.md").as_uri()
        legacy_payload = udir / "file____deleted_local_rule.md"
        legacy_origin = udir / "file____deleted_local_rule.md.origin"
        legacy_payload.write_text("- Stale cached file:// rule.\n", encoding="utf-8")
        legacy_origin.write_text(deleted_url + "\n", encoding="utf-8")

        orphan_file_url = (self.tmp / "orphan_deleted.md").as_uri()
        orphan_file_origin = udir / "file____orphan_deleted.md.origin"
        orphan_file_origin.write_text(orphan_file_url + "\n", encoding="utf-8")

        orphan_http_url = "http://127.0.0.1:9/orphaned.md"
        orphan_http_origin = udir / "http_127.0.0.1_9_orphaned.md.origin"
        orphan_http_origin.write_text(orphan_http_url + "\n", encoding="utf-8")

        with self._serve_http(lambda _path: "# Description: Live\n- Live HTTP body.\n") as base_url:
            live_url = f"{base_url}/live.md"
            r_seed = self._run([str(SCRIPT), "--rule", live_url], cwd=str(self.tmp))
            self._assert_ok(r_seed)

            ru = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp))
            self._assert_ok(ru)

        self.assertIn(f"url {deleted_url}: pruned local file:// cache entry", ru.stdout)
        self.assertIn(f"url {orphan_file_url}: pruned local file:// cache entry", ru.stdout)
        self.assertIn(f"url {orphan_http_url}: pruned local file:// cache entry", ru.stdout)
        self.assertIn(f"url {live_url}: unchanged", ru.stdout)
        self.assertIn("Refreshed cache: 3 updated, 1 unchanged, 0 skipped, 0 failed.", ru.stdout)
        self.assertFalse(legacy_payload.exists())
        self.assertFalse(legacy_origin.exists())
        self.assertFalse(orphan_file_origin.exists())
        self.assertFalse(orphan_http_origin.exists())

    def test_failed_clone_and_update_cache_prune_empty_cache_directories(self):
        pdir = self.tmp / "cache" / "packages"
        udir = self.tmp / "cache" / "urls"

        # Seed a valid cached git repo under kept_owner (containing empty .git/refs/tags)
        upstream = self.tmp / "kept_upstream"
        upstream.mkdir()
        self._git(upstream, "init", "-q")
        self._git(upstream, "symbolic-ref", "HEAD", "refs/heads/main")
        (upstream / "f.txt").write_text("ok\n", encoding="utf-8")
        self._git(upstream, "add", "f.txt")
        self._git(upstream, "commit", "-q", "-m", "init")
        kept_repo = pdir / "kept_owner" / "valid_repo"
        kept_repo.parent.mkdir(parents=True)
        self._git(self.tmp, "clone", "-q", "--depth", "1", upstream.as_uri(), str(kept_repo))
        git_empty_tags_dir = kept_repo / ".git" / "refs" / "tags"
        git_empty_tags_dir.mkdir(parents=True, exist_ok=True)

        env = {
            **self._offline_env(),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "url.file:///nonexistent_git_origin/.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/",
        }
        for spec in (
            "ghost_owner/missing_repo:core",
            "ghost_nested/missing_repo@feat/sub:core",
            "kept_owner/missing_repo:core",
        ):
            with self.subTest(failed_spec=spec):
                rf = self._run([str(SCRIPT), "--rule", spec], cwd=str(self.tmp), env=env)
                self.assertNotEqual(rf.returncode, 0)
                self.assertIn("failed to fetch package", rf.stderr)

        self.assertFalse((pdir / "ghost_owner").exists())
        self.assertFalse((pdir / "ghost_nested").exists())
        self.assertFalse((pdir / "kept_owner" / "missing_repo").exists())
        self.assertTrue(kept_repo.is_dir())

        # Also clean up when a failed clone created an empty target directory itself
        mod = self._load_bundle_module()

        def fake_failed_clone(cmd, **_kwargs):
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="fatal: clone failed")

        with mock.patch.dict(os.environ, self._offline_env(), clear=True):
            with mock.patch.object(mod.subprocess, "run", side_effect=fake_failed_clone):
                with self.assertRaises(SystemExit):
                    mod._ensure_remote_package("empty_target_owner/empty_repo")
        self.assertFalse((pdir / "empty_target_owner").exists())

        # Seed leftover empty subdirectories under packages/ and urls/ and prune via --update-cache
        (pdir / "stale_owner" / "deep_empty").mkdir(parents=True)
        (pdir / "kept_owner" / "empty_sibling").mkdir(parents=True)
        (udir / "stale_url_dir" / "nested_empty").mkdir(parents=True)

        ru = self._run([str(SCRIPT), "--update-cache"], cwd=str(self.tmp))
        self._assert_ok(ru)
        self.assertFalse((pdir / "stale_owner").exists())
        self.assertFalse((pdir / "kept_owner" / "empty_sibling").exists())
        self.assertFalse((udir / "stale_url_dir").exists())
        self.assertTrue(kept_repo.is_dir())
        self.assertTrue(git_empty_tags_dir.is_dir())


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
