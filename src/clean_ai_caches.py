#!/usr/bin/env python3
"""
ai-cache-cleaner: Zero-Dependency Windows AI IDE & Agent Cache Cleaner
======================================================================
A single-file, standard-library-only CLI cleaner tailored for heavy Windows AI
developers using domestic & international AI IDEs and agents (WorkBuddy, Trae CN,
CodeBuddy CN, DeepSeek DSH, Claude Code, OpenAI Codex, Cursor, Antigravity,
T3 Code, ZCode, Magpie, Playwright, uv, pip, npm).

Core safety guarantees:
1. Default --dry-run preview (explicit --apply required for any disk modification).
2. Generic hardcoded RED protected whitelist (AGENTS.md, CLAUDE.md, GEMINI.md,
   memory, skills, llm-wiki, credentials, SQLite/VSCDB databases, active binaries)
   + YELLOW forbidden guard (conversations, brain, sessions, local model weights).
   Any collision raises SafetyViolationError and aborts immediately.
3. Custom bottom-up os.scandir(follow_symlinks=False) walker (never shutil.rmtree)
   with dual os.path.islink() + Win32 FILE_ATTRIBUTE_REPARSE_POINT (0x0400) checks
   to strictly prevent traversing NTFS Junctions or Symlinks into secondary drives.
4. Graceful handling of locked files (PermissionError / WinError 32 / 5 / 145)
   with structured logging so active desktop apps never crash the cleanup run.
"""

from __future__ import annotations

import argparse
import fnmatch
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

__version__ = "1.0.0"

FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C

CATEGORIES: Tuple[str, ...] = (
    "temp",
    "updaters",
    "electron",
    "logs",
    "versions",
    "leftovers",
    "pkg",
)

TOOLS: Tuple[str, ...] = (
    "system",
    "workbuddy",
    "trae",
    "codebuddy",
    "antigravity",
    "claude",
    "codex",
    "cursor",
    "deepseek",
    "t3code",
    "zcode",
    "obsidian",
    "doubao",
    "magpie",
    "playwright",
    "npm",
    "uv",
    "pip",
)

ALL_VALID_TAGS: Set[str] = set(CATEGORIES) | set(TOOLS)

# Global protected basenames: blocked EVERYWHERE (even if unexpectedly inside a target dir)
GLOBAL_PROTECTED_FILENAMES: Set[str] = {
    "agents.md",
    "claude.md",
    "gemini.md",
    "memory.md",
    "soul.md",
    "user.md",
    "mcp_config.json",
    "auth.json",
    "credentials.json",
    ".claude.json",
}

# Protected directory name patterns outside %TEMP%
PROTECTED_DIR_GLOBS: Tuple[str, ...] = (
    "user-*-personal",
    "*llm-wiki*",
    "*backup*",
    "skills",
    "memory",
    "memories",
)

# Protected database extensions outside %TEMP%
PROTECTED_DB_EXTS: Set[str] = {".sqlite", ".sqlite3", ".vscdb"}

PLAYWRIGHT_VERSION_RE = re.compile(
    r"^(chromium|chromium_headless_shell|firefox|webkit|ffmpeg)-(\d+)$", re.IGNORECASE
)


class SafetyViolationError(RuntimeError):
    """Raised immediately if any target collides with protected or forbidden assets."""


def norm_path(path: os.PathLike[str] | str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(path))))


def is_reparse_point(path: os.PathLike[str] | str) -> bool:
    """Return True if path is a Symlink, NTFS Junction, or Windows ReparsePoint."""
    p = os.fspath(path)
    if os.path.islink(p):
        return True
    try:
        st = os.lstat(p)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    tag = getattr(st, "st_reparse_tag", 0)
    if tag in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK):
        return True
    return False


def fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f} GB"
    return f"{num_bytes / (1024 ** 2):.1f} MB"


def parse_version_tuple(name: str) -> Optional[Tuple[int, ...]]:
    nums = re.findall(r"\d+", name)
    if not nums:
        return None
    return tuple(int(n) for n in nums)


# =============================================================================
# 1. DYNAMIC ENVIRONMENT & SAFETY GUARD
# =============================================================================
@dataclass(frozen=True)
class UserEnv:
    home: Path
    appdata: Path
    localappdata: Path
    temp_dir: Path

    @classmethod
    def from_system(cls) -> "UserEnv":
        home = Path.home()
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        localappdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        temp_dir = Path(os.environ.get("TEMP", str(localappdata / "Temp")))
        return cls(home=home, appdata=appdata, localappdata=localappdata, temp_dir=temp_dir)

    @property
    def system_drive(self) -> str:
        drive = os.path.splitdrive(str(self.home))[0]
        return (drive + "\\") if drive else "C:\\"


@dataclass
class SafetyGuard:
    env: UserEnv
    protected_paths: List[str] = field(default_factory=list)
    forbidden_yellow_paths: List[str] = field(default_factory=list)
    _temp_norm: str = field(init=False)

    def __post_init__(self) -> None:
        self._temp_norm = norm_path(self.env.temp_dir)
        h = self.env.home
        r = self.env.appdata
        l = self.env.localappdata

        # --- Generic RED Protected Paths ---
        red_defaults: Sequence[Path] = (
            # Rules, personas, memory
            h / ".codex" / "AGENTS.md",
            h / ".codex" / "rules",
            h / ".gemini" / "config",
            h / ".workbuddy" / "SOUL.md",
            h / ".workbuddy" / "USER.md",
            h / ".workbuddy" / "rules",
            h / ".workbuddy" / "memory",
            h / ".workbuddy" / "app" / "memory",
            h / ".codebuddy" / "rules",
            h / ".trae-cn" / "memory",
            # Skills, plugins, runtimes, MCP
            h / ".agents" / "skills",
            h / ".claude" / "skills",
            h / ".codex" / "skills",
            h / ".codex" / "plugins",
            h / ".gemini" / "skills",
            h / ".gemini" / "antigravity" / "mcp",
            h / ".gemini" / "antigravity-cli" / "mcp",
            h / ".gemini" / "antigravity-cli" / "plugin_bin",
            h / ".skill-sources",
            h / ".workbuddy" / "skills",
            h / ".workbuddy" / "plugins",
            h / ".workbuddy" / "binaries",
            h / ".workbuddy" / "buddy-snapshots",
            h / ".workbuddy" / "connectors",
            h / ".workbuddy" / "connectors-marketplace",
            h / ".workbuddy" / "connectors-marketplace-sources",
            h / ".workbuddy" / "project-resources",
            h / ".trae-cn" / "skills",
            h / ".trae-cn" / "plugins",
            h / ".trae-cn" / "binaries",
            h / ".trae-cn" / "_skill-backups",
            h / ".codebuddy" / "skills-marketplace",
            h / ".codebuddy" / "plugins",
            h / ".codebuddycn" / "extensions",
            h / ".zcode" / "cli" / "plugins",
            h / ".zcode" / "cli" / "db",
            h / ".zcode" / "backup",
            h / ".t3" / "tools",
            h / ".t3" / "userdata",
            h / ".dsh" / "dsh-runtimes",
            h / "cloudbase-mcp",
            # Configs, credentials, databases, backups
            h / ".claude.json",
            h / ".claude" / "settings.json",
            h / ".claude" / "backups",
            h / ".codex" / "config.toml",
            h / ".codex" / "auth.json",
            h / ".codex" / "computer-use",
            h / ".codex" / "sqlite",
            h / ".gemini" / "antigravity" / "conversation_summaries.db",
            h / ".gemini" / "antigravity-cli" / "conversation_summaries.db",
            h / ".gemini" / "antigravity-cli" / "settings.json",
            h / ".gemini" / "antigravity-cli" / "history.jsonl",
            h / ".workbuddy" / "settings.json",
            h / ".workbuddy" / "mcp.json",
            h / ".workbuddy" / "workbuddy.db",
            h / ".workbuddy" / "edge-sync-mapping-v4.db",
            h / ".workbuddy" / "security",
            h / ".workbuddy" / ".workbuddy-sqlite-migrations",
            h / ".workbuddy" / "skill-cloud-sync",
            h / ".codebuddy" / "settings.json",
            h / ".codebuddy" / "mcp.json",
            h / ".zcode" / "cli" / "config.json",
            h / ".zcode" / "v2" / "credentials.json",
            h / ".zcode" / "v2" / "tasks-index.sqlite",
            r / "Trae CN" / "User",
            r / "Trae CN" / "ModularData",
            r / "Trae CN" / "Local Storage",
            r / "Trae CN" / "Backups",
            r / "CodeBuddy CN" / "User",
            r / "CodeBuddy CN" / "Backups",
            r / "CodeBuddy CN" / "automations",
            r / "CodeBuddy CN" / "codebuddy-sessions.vscdb",
            r / "Cursor" / "User",
            r / "Cursor" / "Backups",
            r / "Cursor" / "snapshots",
            # Active installed apps & binaries
            l / "Programs" / "t3code",
            l / "Programs" / "antigravity",
            l / "OpenAI" / "Codex",
            l / "agy" / "bin",
            l / "magpie-agy-cli" / "agy.exe",
            l / "magpie-agy-cli" / "agy.exe.version",
            h / ".local" / "bin" / "claude.exe",
            h / ".local" / "bin" / "uv.exe",
            h / ".local" / "bin" / "bsk.exe",
        )

        # --- Generic YELLOW Forbidden Paths (conversations, brain, models, active runtimes) ---
        yellow_defaults: Sequence[Path] = (
            h / ".cache" / "codex-runtimes" / "codex-primary-runtime",
            h / ".cache" / "hyperframes",
            h / ".cache" / "huggingface",
            h / ".cache" / "magpie",
            h / ".gemini" / "antigravity" / "conversations",
            h / ".gemini" / "antigravity" / "brain",
            h / ".config" / "magpie-agy-bridge",
            h / ".codex" / "sessions",
            h / ".workbuddy" / "workspace",
            h / ".workbuddy" / "projects",
            h / ".workbuddy" / "changes-detail",
            h / ".workbuddy" / "blobs",
            h / ".workbuddy" / "file-history",
            l / "Quark" / "User Data" / "quark-agent",
            l / "JetBrains",
            l / "CodeBuddyExtension" / "Data",
            r / "magpie.exe" / "EBWebView",
        )

        self.protected_paths = [norm_path(p) for p in red_defaults] + [
            norm_path(p) for p in self.protected_paths
        ]
        self.forbidden_yellow_paths = [norm_path(p) for p in yellow_defaults] + [
            norm_path(p) for p in self.forbidden_yellow_paths
        ]

        # Dynamically protect any Store Codex package under LocalAppData\Packages\OpenAI.Codex_*
        pkgs_dir = l / "Packages"
        if pkgs_dir.is_dir() and not is_reparse_point(pkgs_dir):
            try:
                with os.scandir(pkgs_dir) as it:
                    for entry in it:
                        if fnmatch.fnmatch(entry.name.lower(), "openai.codex_*"):
                            self.add_forbidden(entry.path)
            except OSError:
                pass

    def add_protected(self, path: os.PathLike[str] | str) -> None:
        n = norm_path(path)
        if n not in self.protected_paths:
            self.protected_paths.append(n)

    def add_forbidden(self, path: os.PathLike[str] | str) -> None:
        n = norm_path(path)
        if n not in self.forbidden_yellow_paths:
            self.forbidden_yellow_paths.append(n)

    def _is_inside_temp(self, cand_norm: str) -> bool:
        return cand_norm == self._temp_norm or cand_norm.startswith(self._temp_norm + os.sep)

    def assert_safe(self, candidate: os.PathLike[str] | str, *, is_dir_recursive: bool = False) -> None:
        """Raise SafetyViolationError immediately on any RED or YELLOW collision."""
        cand_str = os.fspath(candidate)
        cand_norm = norm_path(cand_str)
        base_lower = os.path.basename(cand_norm).lower()

        # 1. Global protected filenames blocked everywhere
        if base_lower in GLOBAL_PROTECTED_FILENAMES:
            raise SafetyViolationError(
                f"[RED_FILENAME_GUARD] Protected filename blocked: {cand_str!r}"
            )

        # 2. Outside %TEMP%, block protected directory patterns and SQLite/VSCDB DBs
        if not self._is_inside_temp(cand_norm):
            if is_dir_recursive:
                for pat in PROTECTED_DIR_GLOBS:
                    if fnmatch.fnmatch(base_lower, pat):
                        raise SafetyViolationError(
                            f"[RED_DIR_PATTERN_GUARD] Protected dir pattern {pat!r} matched: {cand_str!r}"
                        )
            else:
                _, ext = os.path.splitext(base_lower)
                if ext in PROTECTED_DB_EXTS:
                    raise SafetyViolationError(
                        f"[RED_DB_EXT_GUARD] Protected database file blocked: {cand_str!r}"
                    )

        # 3. Exact / descendant / recursive-ancestor check against RED & YELLOW lists
        for label, guard_list in (
            ("RED_PROTECTED_WHITELIST", self.protected_paths),
            ("YELLOW_FORBIDDEN_LIST", self.forbidden_yellow_paths),
        ):
            for guarded in guard_list:
                if cand_norm == guarded or cand_norm.startswith(guarded + os.sep):
                    raise SafetyViolationError(
                        f"[{label}] Target is protected or inside protected tree: "
                        f"candidate={cand_str!r} matched={guarded!r}"
                    )
                if is_dir_recursive and guarded.startswith(cand_norm + os.sep):
                    raise SafetyViolationError(
                        f"[{label}] Recursive delete would swallow protected child: "
                        f"candidate={cand_str!r} contains={guarded!r}"
                    )


# =============================================================================
# 2. TARGET DEFINITIONS & DYNAMIC DISCOVERY
# =============================================================================
@dataclass(frozen=True)
class DirTarget:
    category: str
    tool: str
    path: Path
    mode: str  # "contents" or "remove_dir"
    description: str


@dataclass(frozen=True)
class FileGlobTarget:
    category: str
    tool: str
    directory: Path
    patterns: Tuple[str, ...]
    description: str


@dataclass(frozen=True)
class ExactFileTarget:
    category: str
    tool: str
    path: Path
    description: str


@dataclass(frozen=True)
class OfficialCommandTarget:
    category: str
    tool: str
    name: str
    cache_dir: Path
    description: str


def build_static_dir_targets(env: UserEnv) -> List[DirTarget]:
    h, r, l = env.home, env.appdata, env.localappdata
    targets: List[DirTarget] = [
        # temp
        DirTarget("temp", "system", env.temp_dir, "contents", "Windows %TEMP% temporary files & installer leftovers"),
        DirTarget("temp", "system", l / "CrashDumps", "contents", "Windows application crash dumps (.dmp)"),
        # updaters
        DirTarget("updaters", "deepseek", l / "@deepseek-aidsh-desktop-updater", "remove_dir", "DeepSeek DSH desktop updater cache"),
        DirTarget("updaters", "workbuddy", l / "@genieworkbuddy-desktop-updater", "remove_dir", "WorkBuddy desktop updater cache"),
        DirTarget("updaters", "t3code", l / "t3code-updater", "remove_dir", "T3 Code desktop updater cache"),
        DirTarget("updaters", "antigravity", l / "antigravity-updater", "remove_dir", "Antigravity desktop updater cache"),
        DirTarget("updaters", "obsidian", l / "obsidian-updater", "remove_dir", "Obsidian desktop updater cache"),
        DirTarget("updaters", "zcode", l / "@zcodedesktop-updater", "remove_dir", "ZCode desktop updater cache"),
        # electron
        DirTarget("electron", "antigravity", r / "Antigravity" / "Cache", "contents", "Antigravity Electron HTTP cache"),
        DirTarget("electron", "trae", r / "Trae CN" / "CachedData", "contents", "Trae CN Electron V8 bytecode cache"),
        DirTarget("electron", "trae", r / "Trae CN" / "Cache", "contents", "Trae CN Electron HTTP cache"),
        DirTarget("electron", "codebuddy", r / "CodeBuddy CN" / "WebStorage", "contents", "CodeBuddy CN WebStorage cache"),
        DirTarget("electron", "codebuddy", r / "CodeBuddy CN" / "CachedData", "contents", "CodeBuddy CN Electron bytecode cache"),
        DirTarget("electron", "codebuddy", r / "CodeBuddy CN" / "CrashReport", "contents", "CodeBuddy CN crash dumps"),
        DirTarget("electron", "cursor", r / "Cursor" / "CachedData", "contents", "Cursor Electron bytecode cache"),
        DirTarget("electron", "workbuddy", h / ".workbuddy" / "app" / "Crashpad", "contents", "WorkBuddy Crashpad dumps"),
        DirTarget("electron", "workbuddy", h / ".workbuddy" / "app" / "session" / "Code Cache", "contents", "WorkBuddy Electron JS Code Cache"),
        # logs & runtime caches
        DirTarget("logs", "workbuddy", h / ".workbuddy" / "traces", "contents", "WorkBuddy Agent trace logs (.jsonl)"),
        DirTarget("logs", "workbuddy", h / ".workbuddy" / "logs", "contents", "WorkBuddy runtime logs"),
        DirTarget("logs", "workbuddy", h / ".workbuddy" / "cache", "contents", "WorkBuddy conversation spill cache"),
        DirTarget("logs", "trae", r / "Trae CN" / "logs", "contents", "Trae CN runtime logs"),
        DirTarget("logs", "doubao", r / "DoubaoIme" / "log", "contents", "Doubao IME runtime logs"),
        DirTarget("logs", "codex", h / ".codex" / "cache", "contents", "Codex remote plugin catalog cache"),
        # pkg (npm)
        DirTarget("pkg", "npm", l / "npm-cache", "contents", "npm global cache (_cacache)"),
        DirTarget("pkg", "npm", h / "npm-cache", "remove_dir", "Legacy home-directory npm-cache"),
    ]

    # Dynamically discover Claude Desktop Store Electron Cache: LocalAppData\Claude-Data\claude_*\Cache
    claude_data = l / "Claude-Data"
    if claude_data.is_dir() and not is_reparse_point(claude_data):
        try:
            with os.scandir(claude_data) as it:
                for entry in sorted(it, key=lambda e: e.name):
                    if is_reparse_point(entry.path):
                        continue
                    if entry.is_dir(follow_symlinks=False) and fnmatch.fnmatch(entry.name.lower(), "claude_*"):
                        cache_dir = Path(entry.path) / "Cache"
                        if cache_dir.is_dir() and not is_reparse_point(cache_dir):
                            targets.append(
                                DirTarget("electron", "claude", cache_dir, "contents", "Claude Desktop Electron HTTP cache")
                            )
        except OSError:
            pass

    return targets


def discover_dynamic_version_targets(
    env: UserEnv, guard: SafetyGuard
) -> Tuple[List[DirTarget], List[ExactFileTarget]]:
    """Dynamically find obsolete old versions while always protecting the newest active version."""
    dir_targets: List[DirTarget] = []
    file_targets: List[ExactFileTarget] = []

    # 1. Claude Code versions (~/.local/share/claude/versions/*) -> keep highest semver
    claude_vers = env.home / ".local" / "share" / "claude" / "versions"
    if claude_vers.is_dir() and not is_reparse_point(claude_vers):
        entries: List[Tuple[Tuple[int, ...], Path, bool]] = []
        try:
            with os.scandir(claude_vers) as it:
                for entry in it:
                    if is_reparse_point(entry.path):
                        continue
                    ver = parse_version_tuple(entry.name)
                    if ver is None:
                        continue
                    entries.append((ver, Path(entry.path), entry.is_dir(follow_symlinks=False)))
        except OSError:
            entries = []

        if entries:
            entries.sort(key=lambda x: x[0], reverse=True)
            # Always protect newest version
            guard.add_protected(entries[0][1])
            newest_name = entries[0][1].name
            for _, p, is_dir in entries[1:]:
                desc = f"Obsolete Claude Code version {p.name} (keeping latest {newest_name})"
                if is_dir:
                    dir_targets.append(DirTarget("versions", "claude", p, "remove_dir", desc))
                else:
                    file_targets.append(ExactFileTarget("versions", "claude", p, desc))

    # 2. Playwright browsers (%LOCALAPPDATA%\ms-playwright\<family>-<rev>) -> keep highest rev per family
    pw_root = env.localappdata / "ms-playwright"
    if pw_root.is_dir() and not is_reparse_point(pw_root):
        families: Dict[str, List[Tuple[int, Path]]] = {}
        try:
            with os.scandir(pw_root) as it:
                for entry in it:
                    if is_reparse_point(entry.path) or not entry.is_dir(follow_symlinks=False):
                        continue
                    m = PLAYWRIGHT_VERSION_RE.match(entry.name)
                    if not m:
                        continue
                    fam = m.group(1).lower()
                    rev = int(m.group(2))
                    families.setdefault(fam, []).append((rev, Path(entry.path)))
        except OSError:
            families = {}

        for fam, rev_list in sorted(families.items()):
            rev_list.sort(key=lambda x: x[0], reverse=True)
            # Always protect highest revision in each browser family
            guard.add_forbidden(rev_list[0][1])
            latest_rev = rev_list[0][0]
            for rev, p in rev_list[1:]:
                dir_targets.append(
                    DirTarget(
                        "versions",
                        "playwright",
                        p,
                        "remove_dir",
                        f"Obsolete Playwright {fam}-{rev} (keeping latest {fam}-{latest_rev})",
                    )
                )

    # 3. Codex previous runtimes (~/.cache/codex-runtimes/*.previous-*)
    codex_rt = env.home / ".cache" / "codex-runtimes"
    if codex_rt.is_dir() and not is_reparse_point(codex_rt):
        try:
            with os.scandir(codex_rt) as it:
                for entry in sorted(it, key=lambda e: e.name):
                    if is_reparse_point(entry.path) or not entry.is_dir(follow_symlinks=False):
                        continue
                    if ".previous-" in entry.name.lower():
                        dir_targets.append(
                            DirTarget(
                                "versions",
                                "codex",
                                Path(entry.path),
                                "remove_dir",
                                "Obsolete Codex runtime leftover (*.previous-*)",
                            )
                        )
        except OSError:
            pass

    return dir_targets, file_targets


def build_leftover_glob_targets(env: UserEnv) -> List[FileGlobTarget]:
    return [
        FileGlobTarget(
            "leftovers",
            "magpie",
            env.localappdata / "magpie-agy-cli",
            (".old-*.exe", ".download-*"),
            "magpie-agy-cli old binary & interrupted download leftovers (keeps agy.exe)",
        ),
        FileGlobTarget(
            "leftovers",
            "claude",
            env.home / ".local" / "bin",
            ("claude.exe.old.*",),
            "Claude Code upgrade leftover .old binary (keeps claude.exe)",
        ),
    ]


def build_official_command_targets(env: UserEnv) -> List[OfficialCommandTarget]:
    return [
        OfficialCommandTarget("pkg", "uv", "uv cache clean", env.localappdata / "uv" / "cache", "Official uv cache cleanup"),
        OfficialCommandTarget("pkg", "pip", "pip cache purge", env.localappdata / "pip" / "cache", "Official pip cache purge"),
    ]


# =============================================================================
# 3. EXECUTION ENGINE
# =============================================================================
@dataclass
class TargetResult:
    category: str
    tool: str
    target: str
    description: str
    status: str  # PREVIEW | CLEANED | PARTIAL_LOCKED | MISSING | SKIPPED_REPARSE | CMD_OK | CMD_FAIL
    bytes_freed: int = 0
    files_processed: int = 0
    dirs_removed: int = 0
    skipped_locked: int = 0
    skipped_reparse: int = 0
    note: str = ""


def safe_dir_size(path: os.PathLike[str] | str) -> Tuple[int, int, int]:
    """Read-only size calculation skipping all NTFS ReparsePoints. Returns (bytes, files, skipped_rp)."""
    p = os.fspath(path)
    if not os.path.lexists(p):
        return 0, 0, 0
    if is_reparse_point(p):
        return 0, 0, 1
    if not os.path.isdir(p):
        try:
            return os.lstat(p).st_size, 1, 0
        except OSError:
            return 0, 0, 0

    total_bytes = 0
    total_files = 0
    skipped_rp = 0
    stack = [p]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if is_reparse_point(entry.path):
                        skipped_rp += 1
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(entry.path)
                    else:
                        total_bytes += st.st_size
                        total_files += 1
        except OSError:
            pass
    return total_bytes, total_files, skipped_rp


def process_dir_target(
    target: DirTarget, guard: SafetyGuard, *, apply: bool, logger: logging.Logger
) -> TargetResult:
    p = os.fspath(target.path)
    guard.assert_safe(p, is_dir_recursive=True)

    if not os.path.lexists(p):
        return TargetResult(target.category, target.tool, p, target.description, "MISSING")

    if is_reparse_point(p):
        logger.warning("[SKIP-REPARSE] Top-level reparse point skipped: %s", p)
        return TargetResult(target.category, target.tool, p, target.description, "SKIPPED_REPARSE", skipped_reparse=1)

    if not os.path.isdir(p):
        return TargetResult(target.category, target.tool, p, target.description, "MISSING", note="Not a directory")

    bytes_total = 0
    files_total = 0
    dirs_removed = 0
    skipped_locked = 0
    skipped_reparse = 0

    stack: List[Tuple[str, bool]] = [(p, False)]
    root_norm = norm_path(p)

    while stack:
        cur_dir, visited = stack.pop()
        if not visited:
            stack.append((cur_dir, True))
            try:
                with os.scandir(cur_dir) as it:
                    entries = list(it)
            except (PermissionError, OSError) as exc:
                skipped_locked += 1
                logger.warning("[LOCKED-SCAN] %s (%s)", cur_dir, exc)
                continue

            for entry in entries:
                epath = entry.path
                if is_reparse_point(epath):
                    skipped_reparse += 1
                    logger.warning("[SKIP-REPARSE] Skipping Junction/Symlink: %s", epath)
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    skipped_locked += 1
                    logger.warning("[LOCKED-STAT] %s (%s)", epath, exc)
                    continue

                if stat.S_ISDIR(st.st_mode):
                    guard.assert_safe(epath, is_dir_recursive=True)
                    stack.append((epath, False))
                else:
                    guard.assert_safe(epath, is_dir_recursive=False)
                    if apply:
                        try:
                            os.unlink(epath)
                            bytes_total += st.st_size
                            files_total += 1
                        except (PermissionError, OSError) as exc:
                            skipped_locked += 1
                            logger.warning(
                                "[LOCKED-FILE] winerror=%s %s (%s)",
                                getattr(exc, "winerror", None), epath, exc,
                            )
                    else:
                        bytes_total += st.st_size
                        files_total += 1
        else:
            if norm_path(cur_dir) == root_norm and target.mode == "contents":
                continue
            if apply:
                try:
                    os.rmdir(cur_dir)
                    dirs_removed += 1
                except (PermissionError, OSError) as exc:
                    if getattr(exc, "winerror", None) != 145:
                        skipped_locked += 1
                    logger.debug("[SKIP-RMDIR] %s (%s)", cur_dir, exc)
            else:
                dirs_removed += 1

    status = "PREVIEW" if not apply else ("PARTIAL_LOCKED" if skipped_locked else "CLEANED")
    logger.info(
        "[%s] %s | %s | files=%d dirs=%d locked=%d reparse=%d",
        status, p, fmt_size(bytes_total), files_total, dirs_removed, skipped_locked, skipped_reparse,
    )
    return TargetResult(
        category=target.category,
        tool=target.tool,
        target=p,
        description=target.description,
        status=status,
        bytes_freed=bytes_total,
        files_processed=files_total,
        dirs_removed=dirs_removed,
        skipped_locked=skipped_locked,
        skipped_reparse=skipped_reparse,
        note=f"mode={target.mode}",
    )


def process_exact_file(
    target: ExactFileTarget, guard: SafetyGuard, *, apply: bool, logger: logging.Logger
) -> TargetResult:
    p = os.fspath(target.path)
    guard.assert_safe(p, is_dir_recursive=False)

    if not os.path.lexists(p):
        return TargetResult(target.category, target.tool, p, target.description, "MISSING")
    if is_reparse_point(p):
        logger.warning("[SKIP-REPARSE] %s", p)
        return TargetResult(target.category, target.tool, p, target.description, "SKIPPED_REPARSE", skipped_reparse=1)

    try:
        st = os.lstat(p)
    except OSError as exc:
        logger.warning("[LOCKED-STAT] %s (%s)", p, exc)
        return TargetResult(target.category, target.tool, p, target.description, "PARTIAL_LOCKED", skipped_locked=1)

    if stat.S_ISDIR(st.st_mode):
        raise SafetyViolationError(f"ExactFileTarget unexpectedly matched directory: {p}")

    if not apply:
        logger.info("[PREVIEW-FILE] %s (%s)", p, fmt_size(st.st_size))
        return TargetResult(target.category, target.tool, p, target.description, "PREVIEW", bytes_freed=st.st_size, files_processed=1)

    try:
        os.unlink(p)
        logger.info("[CLEANED-FILE] %s (%s)", p, fmt_size(st.st_size))
        return TargetResult(target.category, target.tool, p, target.description, "CLEANED", bytes_freed=st.st_size, files_processed=1)
    except (PermissionError, OSError) as exc:
        logger.warning("[LOCKED-FILE] winerror=%s %s (%s)", getattr(exc, "winerror", None), p, exc)
        return TargetResult(target.category, target.tool, p, target.description, "PARTIAL_LOCKED", skipped_locked=1)


def process_glob_target(
    target: FileGlobTarget, guard: SafetyGuard, *, apply: bool, logger: logging.Logger
) -> TargetResult:
    d = os.fspath(target.directory)
    if not os.path.isdir(d):
        return TargetResult(target.category, target.tool, d, target.description, "MISSING")
    if is_reparse_point(d):
        logger.warning("[SKIP-REPARSE] %s", d)
        return TargetResult(target.category, target.tool, d, target.description, "SKIPPED_REPARSE", skipped_reparse=1)

    bytes_total = 0
    files_total = 0
    skipped_locked = 0
    skipped_reparse = 0
    matched: List[str] = []

    with os.scandir(d) as it:
        entries = sorted(it, key=lambda e: e.name)

    for entry in entries:
        if not any(fnmatch.fnmatch(entry.name, pat) for pat in target.patterns):
            continue
        if is_reparse_point(entry.path):
            skipped_reparse += 1
            logger.warning("[SKIP-REPARSE] %s", entry.path)
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError as exc:
            skipped_locked += 1
            logger.warning("[LOCKED-STAT] %s (%s)", entry.path, exc)
            continue
        if stat.S_ISDIR(st.st_mode):
            continue

        guard.assert_safe(entry.path, is_dir_recursive=False)
        if apply:
            try:
                os.unlink(entry.path)
                bytes_total += st.st_size
                files_total += 1
                matched.append(entry.name)
                logger.info("[CLEANED-GLOB] %s (%s)", entry.path, fmt_size(st.st_size))
            except (PermissionError, OSError) as exc:
                skipped_locked += 1
                logger.warning("[LOCKED-FILE] winerror=%s %s (%s)", getattr(exc, "winerror", None), entry.path, exc)
        else:
            bytes_total += st.st_size
            files_total += 1
            matched.append(entry.name)
            logger.info("[PREVIEW-GLOB] %s (%s)", entry.path, fmt_size(st.st_size))

    if not matched and not skipped_locked:
        status = "MISSING"
    elif not apply:
        status = "PREVIEW"
    elif skipped_locked:
        status = "PARTIAL_LOCKED"
    else:
        status = "CLEANED"

    return TargetResult(
        category=target.category,
        tool=target.tool,
        target=f"{d} ({', '.join(target.patterns)})",
        description=target.description,
        status=status,
        bytes_freed=bytes_total,
        files_processed=files_total,
        skipped_locked=skipped_locked,
        skipped_reparse=skipped_reparse,
        note=", ".join(matched) if matched else "no matching leftovers",
    )


def resolve_official_cmd(name: str, env: UserEnv) -> Optional[List[str]]:
    if name == "uv cache clean":
        uv_exe = shutil.which("uv")
        fallback = env.home / ".local" / "bin" / "uv.exe"
        if uv_exe and os.path.isfile(uv_exe):
            return [uv_exe, "cache", "clean"]
        if fallback.is_file():
            return [str(fallback), "cache", "clean"]
        return None
    if name == "pip cache purge":
        pip_exe = shutil.which("pip")
        if pip_exe and os.path.isfile(pip_exe):
            return [pip_exe, "cache", "purge"]
        return [sys.executable, "-m", "pip", "cache", "purge"]
    return None


def process_official_cmd(
    target: OfficialCommandTarget, env: UserEnv, *, apply: bool, logger: logging.Logger
) -> TargetResult:
    before_bytes, before_files, _ = safe_dir_size(target.cache_dir)
    cmd = resolve_official_cmd(target.name, env)
    if not cmd:
        return TargetResult(target.category, target.tool, target.name, target.description, "MISSING", note="Executable not found")

    cmd_str = " ".join(cmd)
    if not apply:
        logger.info("[PREVIEW-CMD] Would run: %s (current=%s)", cmd_str, fmt_size(before_bytes))
        return TargetResult(
            category=target.category,
            tool=target.tool,
            target=f"`{target.name}` ({target.cache_dir})",
            description=target.description,
            status="PREVIEW",
            bytes_freed=before_bytes,
            files_processed=before_files,
            note=f"cmd={cmd_str}",
        )

    logger.info("[EXEC-CMD] Running: %s", cmd_str)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
        after_bytes, _, _ = safe_dir_size(target.cache_dir)
        freed = max(0, before_bytes - after_bytes)
        status = "CMD_OK" if proc.returncode == 0 else "CMD_FAIL"
        return TargetResult(
            category=target.category,
            tool=target.tool,
            target=f"`{target.name}` ({target.cache_dir})",
            description=target.description,
            status=status,
            bytes_freed=freed,
            files_processed=before_files,
            note=f"rc={proc.returncode}, remain={fmt_size(after_bytes)}",
        )
    except Exception as exc:
        logger.error("[CMD-ERROR] %s: %s", cmd_str, exc)
        return TargetResult(target.category, target.tool, target.name, target.description, "CMD_FAIL", note=str(exc))


# =============================================================================
# 4. FILTERING, ORCHESTRATION & CLI
# =============================================================================
def parse_tag_list(raw: str) -> Set[str]:
    if not raw.strip():
        return set()
    tags = {tok.strip().lower() for tok in raw.split(",") if tok.strip()}
    unknown = sorted(tags - ALL_VALID_TAGS)
    if unknown:
        raise ValueError(
            f"Unknown tag(s): {', '.join(unknown)}. Run with --list-tags to inspect valid categories and tools."
        )
    return tags


def is_selected(category: str, tool: str, only_tags: Set[str], exclude_tags: Set[str]) -> bool:
    if only_tags and (category not in only_tags and tool not in only_tags):
        return False
    if category in exclude_tags or tool in exclude_tags:
        return False
    return True


def setup_logger(log_path: Optional[str]) -> logging.Logger:
    logger = logging.getLogger("ai_cache_cleaner")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    if log_path:
        parent = os.path.dirname(os.path.abspath(log_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(fh)
    else:
        logger.addHandler(logging.NullHandler())
    return logger


def run_cleanup(
    env: UserEnv,
    *,
    apply: bool = False,
    only_tags: Optional[Set[str]] = None,
    exclude_tags: Optional[Set[str]] = None,
    logger: Optional[logging.Logger] = None,
    include_commands: bool = True,
) -> List[TargetResult]:
    only_s = only_tags or set()
    excl_s = exclude_tags or set()
    log = logger or setup_logger(None)

    guard = SafetyGuard(env)
    static_dirs = build_static_dir_targets(env)
    dyn_dirs, dyn_files = discover_dynamic_version_targets(env, guard)
    glob_targets = build_leftover_glob_targets(env)
    cmd_targets = build_official_command_targets(env) if include_commands else []

    all_dirs = [t for t in (static_dirs + dyn_dirs) if is_selected(t.category, t.tool, only_s, excl_s)]
    all_files = [t for t in dyn_files if is_selected(t.category, t.tool, only_s, excl_s)]
    all_globs = [t for t in glob_targets if is_selected(t.category, t.tool, only_s, excl_s)]
    all_cmds = [t for t in cmd_targets if is_selected(t.category, t.tool, only_s, excl_s)]

    # Pre-flight validation before touching any file
    for dt in all_dirs:
        guard.assert_safe(dt.path, is_dir_recursive=True)
    for ft in all_files:
        guard.assert_safe(ft.path, is_dir_recursive=False)

    results: List[TargetResult] = []
    for dt in all_dirs:
        results.append(process_dir_target(dt, guard, apply=apply, logger=log))
    for gt in all_globs:
        results.append(process_glob_target(gt, guard, apply=apply, logger=log))
    for ft in all_files:
        results.append(process_exact_file(ft, guard, apply=apply, logger=log))
    for ct in all_cmds:
        results.append(process_official_cmd(ct, env, apply=apply, logger=log))
    return results


def run_self_test(env: UserEnv) -> int:
    print("=== ai-cache-cleaner Built-In Self-Test (Zero Modification) ===")
    guard = SafetyGuard(env)
    static_dirs = build_static_dir_targets(env)
    dyn_dirs, dyn_files = discover_dynamic_version_targets(env, guard)
    for dt in static_dirs + dyn_dirs:
        guard.assert_safe(dt.path, is_dir_recursive=True)
    for ft in dyn_files:
        guard.assert_safe(ft.path, is_dir_recursive=False)
    print(f"[PASS] 1. Preflight cleared {len(static_dirs) + len(dyn_dirs)} dir targets and {len(dyn_files)} version files.")

    attack_cases = (
        (env.home / ".codex" / "AGENTS.md", False),
        (env.home / ".gemini" / "config" / "skills" / "demo", True),
        (env.home / ".workbuddy", True),
        (env.home / ".workbuddy" / "user-demo-personal", True),
        (env.home / ".codex" / "state_5.sqlite", False),
        (env.home / ".cache" / "hyperframes", True),
        (env.home / ".cache" / "huggingface", True),
        (env.localappdata / "magpie-agy-cli" / "agy.exe", False),
        (env.home / ".local" / "bin" / "claude.exe", False),
    )
    for p, is_rec in attack_cases:
        try:
            guard.assert_safe(p, is_dir_recursive=is_rec)
        except SafetyViolationError:
            continue
        print(f"[FAIL] Guard failed to block: {p}")
        return 1
    print(f"[PASS] 2. RED/YELLOW guards blocked all {len(attack_cases)} simulated attack paths.")
    print("=== SELF-TEST PASSED ===")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clean_ai_caches.py",
        description="Safe, zero-dependency Windows AI IDE & Agent cache cleaner (default: --dry-run).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview targets without deleting anything (DEFAULT).")
    mode.add_argument("--apply", action="store_true", help="Execute deletions and official uv/pip cache purge commands.")
    parser.add_argument("--only", default="", help="Comma-separated categories or tool names to include (e.g. temp,updaters,pkg).")
    parser.add_argument("--exclude", default="", help="Comma-separated categories or tool names to exclude.")
    parser.add_argument("--list-tags", action="store_true", help="List supported --only / --exclude categories and tool names.")
    parser.add_argument("--log-file", default="", help="Custom log file path (defaults to current working directory).")
    parser.add_argument("--no-log", action="store_true", help="Disable writing a log file.")
    parser.add_argument("--self-test", action="store_true", help="Run built-in safety self-test (zero disk modification).")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if args.list_tags:
        print("Categories:", ", ".join(CATEGORIES))
        print("Tools     :", ", ".join(TOOLS))
        return 0

    env = UserEnv.from_system()
    if args.self_test:
        return run_self_test(env)

    try:
        only_tags = parse_tag_list(args.only)
        exclude_tags = parse_tag_list(args.exclude)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    apply_mode = bool(args.apply)
    mode_label = "APPLY" if apply_mode else "DRY-RUN"
    log_path: Optional[str] = None
    if not args.no_log:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = args.log_file or str(Path.cwd() / f"ai-cache-cleaner_{mode_label.lower()}_{ts}.log")
    logger = setup_logger(log_path)

    t0 = time.time()
    drive_root = env.system_drive
    du_before = shutil.disk_usage(drive_root)

    print("=" * 78)
    print(f" ai-cache-cleaner v{__version__} | Mode: {mode_label}")
    if log_path:
        print(f" Log File : {log_path}")
    if only_tags:
        print(f" Filter --only    : {', '.join(sorted(only_tags))}")
    if exclude_tags:
        print(f" Filter --exclude : {', '.join(sorted(exclude_tags))}")
    print(f" {drive_root} Free (Before): {du_before.free / (1024**3):.2f} GB / {du_before.total / (1024**3):.2f} GB")
    print("=" * 78)
    logger.info("Starting run | mode=%s | free_before=%.2f GB", mode_label, du_before.free / (1024**3))

    results = run_cleanup(env, apply=apply_mode, only_tags=only_tags, exclude_tags=exclude_tags, logger=logger)
    visible = [r for r in results if r.status != "MISSING"]

    du_after = shutil.disk_usage(drive_root)
    elapsed = time.time() - t0

    print("\n--- Itemized Targets (existing items only) ---")
    print(f"{'#':>2s} | {'Category':<10s} | {'Tool':<11s} | {'Status':<14s} | {'Size':>9s} | {'Files':>6s} | {'Locked':>6s} | Target")
    print("-" * 124)
    for idx, r in enumerate(visible, 1):
        print(
            f"{idx:2d} | {r.category:<10s} | {r.tool:<11s} | {r.status:<14s} | {fmt_size(r.bytes_freed):>9s} | "
            f"{r.files_processed:6d} | {r.skipped_locked:6d} | {r.target}"
        )
        if r.note and r.category in ("leftovers", "pkg") and not r.note.startswith("mode="):
            print(f"   {'':10s}   {'':11s}   -> {r.note}")

    cat_totals: Dict[str, int] = {}
    for r in visible:
        cat_totals[r.category] = cat_totals.get(r.category, 0) + r.bytes_freed

    grand_bytes = sum(r.bytes_freed for r in visible)
    grand_files = sum(r.files_processed for r in visible)
    grand_locked = sum(r.skipped_locked for r in visible)
    grand_reparse = sum(r.skipped_reparse for r in visible)
    missing_cnt = len(results) - len(visible)

    print("\n--- Summary ---")
    for cat in CATEGORIES:
        if cat in cat_totals:
            print(f"  {cat:<12s}: {fmt_size(cat_totals[cat])}")
    action_word = "Actual Freed" if apply_mode else "Estimated Reclaimable"
    print(f"  TOTAL ({action_word}): {fmt_size(grand_bytes)} ({grand_files} files across {len(visible)} targets; {missing_cnt} absent)")
    print(f"  Skipped Locked Files  : {grand_locked}")
    print(f"  Skipped ReparsePoints : {grand_reparse}")
    print(
        f"  {drive_root} Free (Before -> After): {du_before.free / (1024**3):.2f} GB -> {du_after.free / (1024**3):.2f} GB "
        f"(delta {(du_after.free - du_before.free) / (1024**3):+.2f} GB)"
    )
    print(f"  Elapsed Time          : {elapsed:.2f}s")
    if not apply_mode:
        print("\n[DRY-RUN COMPLETE] No files were modified. Pass --apply to execute cleanup.")

    logger.info(
        "Completed | mode=%s | total=%s | files=%d | locked=%d | reparse=%d | free_after=%.2f GB | elapsed=%.2fs",
        mode_label, fmt_size(grand_bytes), grand_files, grand_locked, grand_reparse,
        du_after.free / (1024**3), elapsed,
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SafetyViolationError as exc:
        print(f"\n[FATAL SAFETY ABORT] {exc}", file=sys.stderr)
        sys.exit(2)
