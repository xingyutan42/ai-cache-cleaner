---
name: ai-cache-cleaner
description: >-
  Audits and safely cleans Windows AI IDE and Agent caches, runtime logs,
  obsolete updater installers, old Playwright/Claude versions, and uv/pip/npm
  caches without traversing NTFS Junctions or touching configs, memory, skills,
  or databases. Use when the user asks to clean C: drive AI caches, free disk
  space from WorkBuddy, Trae CN, CodeBuddy CN, DeepSeek DSH, Claude Code,
  Codex, Cursor, or Antigravity, or run ai-cache-cleaner.
disable-model-invocation: true
---

# AI Cache Cleaner (Windows)

Safely preview and reclaim Windows `C:` drive space consumed by AI IDEs, Agent CLIs, and developer package caches using a single zero-dependency Python script (`src/clean_ai_caches.py`).

## Mandatory Safety Protocol

1. **Always preview first (`--dry-run`)**: Never run `--apply` on the first turn. Run the default `--dry-run` command first and present the itemized target list and estimated reclaimable space to the user.
2. **Require explicit confirmation**: Only invoke `--apply` after the user reviews the `--dry-run` summary and explicitly approves execution.
3. **Never bypass safety guards**: Do not disable the hardcoded RED protected whitelist, YELLOW forbidden guard, or NTFS `ReparsePoint` skip logic.
4. **Never touch user memory/configs/conversations**: `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `MEMORY.md`, `skills/`, `llm-wiki`, credentials, SQLite/VSCDB databases, local model weights (`huggingface`, `hyperframes`), and conversation/brain histories are protected by design.

## Workflow

### Step 1: Dry-Run Preview (Read-Only)

Run the standalone script from the repository root (or any copied path):

```powershell
python src/clean_ai_caches.py --no-log
```

To inspect available category and tool tags for selective cleanup:

```powershell
python src/clean_ai_caches.py --list-tags
```

To preview only specific categories or tools (for example `%TEMP%`, updaters, and Electron caches):

```powershell
python src/clean_ai_caches.py --only temp,updaters,electron --no-log
```

### Step 2: Review with the User

Summarize the dry-run output concisely:
- Total estimated reclaimable space and file count.
- Breakdown by category (`temp`, `updaters`, `electron`, `logs`, `versions`, `leftovers`, `pkg`).
- Remind the user that closing running AI desktop apps (WorkBuddy, Trae CN, CodeBuddy CN, Cursor, Antigravity, Claude Desktop) before `--apply` minimizes Windows `WinError 32` locked-file skips.

### Step 3: Execute Cleanup (Only After Explicit User Approval)

```powershell
python src/clean_ai_caches.py --apply
```

Or apply a scoped cleanup:

```powershell
python src/clean_ai_caches.py --apply --only temp,updaters,pkg
```

After execution, report:
- Actual freed space and `C:` drive free space before vs. after.
- Any gracefully skipped locked files or skipped NTFS ReparsePoints.
- Path to the generated execution log file.
