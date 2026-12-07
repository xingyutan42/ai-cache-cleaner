#!/usr/bin/env python3
"""Standard unittest suite for ai-cache-cleaner (fully sandboxed in temp dirs)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import clean_ai_caches as cleaner  # noqa: E402


def write_bytes(path: Path, size: int = 1024, content: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content if content is not None else (b"x" * size)
    path.write_bytes(data)
    return path


class SandboxMixin:
    """Creates an isolated fake Windows UserEnv inside a temporary directory."""

    def make_sandbox(self) -> tuple[tempfile.TemporaryDirectory[str], cleaner.UserEnv]:
        td = tempfile.TemporaryDirectory(prefix="ai_cache_cleaner_test_")
        root = Path(td.name)
        home = root / "home"
        appdata = home / "AppData" / "Roaming"
        localappdata = home / "AppData" / "Local"
        temp_dir = localappdata / "Temp"
        for d in (home, appdata, localappdata, temp_dir):
            d.mkdir(parents=True, exist_ok=True)
        return td, cleaner.UserEnv(home=home, appdata=appdata, localappdata=localappdata, temp_dir=temp_dir)


class TestSafetyGuards(unittest.TestCase, SandboxMixin):
    def setUp(self) -> None:
        self.td, self.env = self.make_sandbox()
        self.guard = cleaner.SafetyGuard(self.env)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_red_whitelist_blocks_exact_child_and_ancestor(self) -> None:
        cases = (
            (self.env.home / ".codex" / "AGENTS.md", False),
            (self.env.home / ".gemini" / "config" / "skills" / "custom-skill", True),
            (self.env.home / ".workbuddy", True),
            (self.env.home / ".codex", True),
            (self.env.home / ".workbuddy" / "workbuddy.db", False),
            (self.env.localappdata / "magpie-agy-cli" / "agy.exe", False),
            (self.env.home / ".local" / "bin" / "claude.exe", False),
            (self.env.appdata / "Trae CN" / "ModularData" / "ai-agent" / "database.db", False),
        )
        for candidate, is_rec in cases:
            with self.subTest(candidate=str(candidate), is_rec=is_rec):
                with self.assertRaises(cleaner.SafetyViolationError):
                    self.guard.assert_safe(candidate, is_dir_recursive=is_rec)

    def test_global_filename_and_uuid_pattern_guards(self) -> None:
        # Protected filenames blocked even inside %TEMP%
        for fname in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "MEMORY.md", "auth.json"):
            with self.subTest(fname=fname):
                with self.assertRaises(cleaner.SafetyViolationError):
                    self.guard.assert_safe(self.env.temp_dir / fname, is_dir_recursive=False)

        # Personal UUID memory dir & sqlite DB blocked outside %TEMP%
        with self.assertRaises(cleaner.SafetyViolationError):
            self.guard.assert_safe(self.env.home / ".workbuddy" / "user-abcdef12-personal", is_dir_recursive=True)
        with self.assertRaises(cleaner.SafetyViolationError):
            self.guard.assert_safe(self.env.home / ".codex" / "any_new_db.sqlite", is_dir_recursive=False)
        with self.assertRaises(cleaner.SafetyViolationError):
            self.guard.assert_safe(self.env.home / ".codebuddy" / "skills-marketplace.backup-99999", is_dir_recursive=True)

    def test_yellow_forbidden_list_blocks_models_and_conversations(self) -> None:
        cases = (
            self.env.home / ".cache" / "hyperframes",
            self.env.home / ".cache" / "huggingface" / "hub",
            self.env.home / ".cache" / "codex-runtimes" / "codex-primary-runtime",
            self.env.home / ".gemini" / "antigravity" / "conversations",
            self.env.home / ".gemini" / "antigravity" / "brain",
            self.env.home / ".codex" / "sessions",
            self.env.home / ".workbuddy" / "projects",
            self.env.home / ".workbuddy" / "workspace",
        )
        for candidate in cases:
            with self.subTest(candidate=str(candidate)):
                with self.assertRaises(cleaner.SafetyViolationError):
                    self.guard.assert_safe(candidate, is_dir_recursive=True)

    def test_safe_green_targets_pass_guard(self) -> None:
        safe_dirs = (
            self.env.temp_dir,
            self.env.home / ".workbuddy" / "logs",
            self.env.home / ".workbuddy" / "traces",
            self.env.appdata / "Antigravity" / "Cache",
            self.env.appdata / "Trae CN" / "CachedData",
            self.env.localappdata / "npm-cache",
        )
        for d in safe_dirs:
            self.guard.assert_safe(d, is_dir_recursive=True)


class TestNTFSJunctionSafety(unittest.TestCase, SandboxMixin):
    def setUp(self) -> None:
        self.td, self.env = self.make_sandbox()

    def tearDown(self) -> None:
        self.td.cleanup()

    @unittest.skipUnless(os.name == "nt", "NTFS Junction test requires Windows")
    def test_junction_inside_target_is_detected_and_never_traversed(self) -> None:
        # Simulate a valuable external folder on a secondary drive
        external_dir = Path(self.td.name) / "simulated_d_drive_data"
        precious_file = write_bytes(external_dir / "precious_notes.txt", content=b"DO NOT DELETE")

        # Create a real NTFS Junction inside %TEMP% pointing to external_dir
        junction_path = self.env.temp_dir / "linked_external_folder"
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_path), str(external_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"mklink /J failed: {proc.stderr}")
        self.assertTrue(cleaner.is_reparse_point(junction_path))

        # Also place a normal disposable file next to the Junction
        disposable = write_bytes(self.env.temp_dir / "junk.tmp", size=2048)

        # 1. Dry-run must skip junction and leave both files intact
        dry_res = cleaner.run_cleanup(self.env, apply=False, only_tags={"temp"}, include_commands=False)
        temp_res = [r for r in dry_res if r.target == str(self.env.temp_dir)][0]
        self.assertEqual(temp_res.skipped_reparse, 1)
        self.assertEqual(temp_res.files_processed, 1)
        self.assertTrue(disposable.exists())
        self.assertTrue(precious_file.exists())

        # 2. Apply must delete junk.tmp, skip the Junction, and keep precious_file untouched
        apply_res = cleaner.run_cleanup(self.env, apply=True, only_tags={"temp"}, include_commands=False)
        temp_apply = [r for r in apply_res if r.target == str(self.env.temp_dir)][0]
        self.assertEqual(temp_apply.skipped_reparse, 1)
        self.assertFalse(disposable.exists())
        self.assertTrue(junction_path.exists())
        self.assertTrue(precious_file.exists())
        self.assertEqual(precious_file.read_bytes(), b"DO NOT DELETE")


class TestDynamicRulesAndExecution(unittest.TestCase, SandboxMixin):
    def setUp(self) -> None:
        self.td, self.env = self.make_sandbox()

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_dynamic_version_pruning_keeps_latest(self) -> None:
        # Claude Code versions: 2.1.320, 2.1.325, 2.1.326 -> keep 2.1.326
        c_vers = self.env.home / ".local" / "share" / "claude" / "versions"
        v_old1 = write_bytes(c_vers / "2.1.320", size=500)
        v_old2 = write_bytes(c_vers / "2.1.325", size=600)
        v_new = write_bytes(c_vers / "2.1.326", size=700)

        # Playwright browsers: keep 1248 & 1013, delete 1243 & 1011
        pw = self.env.localappdata / "ms-playwright"
        pw_old = write_bytes(pw / "chromium_headless_shell-1243" / "bin.exe", size=1000)
        pw_new = write_bytes(pw / "chromium_headless_shell-1248" / "bin.exe", size=1000)
        pw_single = write_bytes(pw / "chromium-1248" / "chrome.exe", size=1000)

        # Codex previous runtime vs primary runtime
        rt = self.env.home / ".cache" / "codex-runtimes"
        rt_old = write_bytes(rt / "codex-primary-runtime.previous-deadbeef" / "old.node", size=800)
        rt_cur = write_bytes(rt / "codex-primary-runtime" / "cur.node", size=800)

        # Dry-run modifies nothing
        cleaner.run_cleanup(self.env, apply=False, only_tags={"versions"}, include_commands=False)
        for p in (v_old1, v_old2, v_new, pw_old, pw_new, pw_single, rt_old, rt_cur):
            self.assertTrue(p.exists(), f"Dry-run unexpectedly modified {p}")

        # Apply deletes ONLY older versions / previous runtime
        cleaner.run_cleanup(self.env, apply=True, only_tags={"versions"}, include_commands=False)
        self.assertFalse(v_old1.exists())
        self.assertFalse(v_old2.exists())
        self.assertTrue(v_new.exists())
        self.assertFalse(pw_old.exists())
        self.assertTrue(pw_new.exists())
        self.assertTrue(pw_single.exists())
        self.assertFalse(rt_old.exists())
        self.assertTrue(rt_cur.exists())

    def test_mixed_dir_leftovers_preserve_active_binaries(self) -> None:
        mg = self.env.localappdata / "magpie-agy-cli"
        active_agy = write_bytes(mg / "agy.exe", size=900)
        active_ver = write_bytes(mg / "agy.exe.version", size=16)
        old_agy = write_bytes(mg / ".old-123456.exe", size=900)
        dl_part = write_bytes(mg / ".download-abcdef", size=400)

        lbin = self.env.home / ".local" / "bin"
        active_claude = write_bytes(lbin / "claude.exe", size=900)
        old_claude = write_bytes(lbin / "claude.exe.old.999999.1234", size=900)

        cleaner.run_cleanup(self.env, apply=True, only_tags={"leftovers"}, include_commands=False)

        self.assertTrue(active_agy.exists())
        self.assertTrue(active_ver.exists())
        self.assertTrue(active_claude.exists())
        self.assertFalse(old_agy.exists())
        self.assertFalse(dl_part.exists())
        self.assertFalse(old_claude.exists())

    def test_only_and_exclude_filtering(self) -> None:
        temp_file = write_bytes(self.env.temp_dir / "a.tmp", size=100)
        updater_file = write_bytes(self.env.localappdata / "t3code-updater" / "setup.exe", size=200)
        log_file = write_bytes(self.env.home / ".workbuddy" / "logs" / "app.log", size=300)

        # Clean only updaters, excluding nothing
        cleaner.run_cleanup(self.env, apply=True, only_tags={"updaters"}, include_commands=False)
        self.assertFalse(updater_file.exists())
        self.assertTrue(temp_file.exists())
        self.assertTrue(log_file.exists())

        # Exclude workbuddy -> temp cleaned, workbuddy logs untouched
        cleaner.run_cleanup(self.env, apply=True, exclude_tags={"workbuddy"}, include_commands=False)
        self.assertFalse(temp_file.exists())
        self.assertTrue(log_file.exists())

        # Invalid tag raises ValueError
        with self.assertRaises(ValueError):
            cleaner.parse_tag_list("temp,nonexistent_tag")

    def test_locked_file_gracefully_skipped_without_aborting(self) -> None:
        locked_file = write_bytes(self.env.temp_dir / "locked.tmp", size=100)
        ok_file = write_bytes(self.env.temp_dir / "ok.tmp", size=200)
        real_unlink = os.unlink

        def flaky_unlink(path: str) -> None:
            if os.path.basename(path) == "locked.tmp":
                raise PermissionError(13, "The process cannot access the file because it is being used")
            real_unlink(path)

        with mock.patch("os.unlink", side_effect=flaky_unlink):
            res = cleaner.run_cleanup(self.env, apply=True, only_tags={"temp"}, include_commands=False)

        temp_res = [r for r in res if r.target == str(self.env.temp_dir)][0]
        self.assertEqual(temp_res.status, "PARTIAL_LOCKED")
        self.assertEqual(temp_res.skipped_locked, 1)
        self.assertEqual(temp_res.files_processed, 1)
        self.assertTrue(locked_file.exists())
        self.assertFalse(ok_file.exists())
        # Container dir itself must remain in contents mode
        self.assertTrue(self.env.temp_dir.is_dir())


if __name__ == "__main__":
    unittest.main()
