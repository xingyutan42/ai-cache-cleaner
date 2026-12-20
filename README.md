# ai-cache-cleaner

> 面向 **Windows 重度 AI 开发者** 的零依赖单文件 CLI 清理器：覆盖国内外主流 AI IDE 与 Agent，严防 NTFS Junction 穿透，内置高危记忆/技能/数据库白名单，默认 `--dry-run` 只读预览。

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-orange.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/Dependencies-0%20(Stdlib%20Only)-brightgreen.svg)](src/clean_ai_caches.py)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg)](#)

---

## 为什么做这个工具？

重度使用多款 AI IDE、本地 Agent 与 MCP 工具几周后，Windows C 盘往往会悄无声息地被吃掉 **10 GB ~ 30 GB**：
- Electron / WebView 字节码与 HTTP 缓存（`Cache`、`CachedData`、`Code Cache`、`WebStorage`）越滚越大；
- 桌面端自动更新器残留的 `*-updater` 完整安装包（动辄 300–550 MB/个）；
- CLI 工具升级留下的 `.old-*.exe`、中断下载 `.download-*`、旧版 `claude/versions/*` 与旧版 Playwright 浏览器内核；
- `%TEMP%` 中反复解压未清理的 VS Installer / VSIX 临时目录，以及大量 Agent 追踪日志与崩溃转储。

但通用磁盘清理软件（甚至粗暴的 PowerShell 一行删）在 AI 开发机上**极度危险**：
1. 很容易误删 `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`、`memory/`、`skills/`、`llm-wiki`、MCP 配置、认证凭证与 SQLite 对话索引库；
2. 很多开发者会把大目录或共享 Skills 用 **NTFS Junction** 联接到 D 盘——普通递归删除脚本如果不屏蔽 `ReparsePoint`，会直接穿透联接把 D 盘源文件清空！

**`ai-cache-cleaner` 的差异化设计**：
- **覆盖国内外主流 AI 工具**：WorkBuddy、Trae CN、CodeBuddy CN、DeepSeek DSH、Claude Code / Claude Desktop、OpenAI Codex、Cursor、Antigravity、T3 Code、ZCode、Magpie、豆包输入法（DoubaoIme）、Obsidian、Playwright、npm、uv、pip。
- **单文件、零依赖、全文可审计**：核心逻辑全部集中在 [`src/clean_ai_caches.py`](src/clean_ai_caches.py)，仅依赖 Python 标准库，可直接拷贝单个 `.py` 文件到任意机器运行。
- **防 NTFS Junction / Symlink 穿透**：禁用 `shutil.rmtree`，采用自底向上 `os.scandir(follow_symlinks=False)` 遍历，逐节点检查 `os.path.islink()` 与 Win32 `FILE_ATTRIBUTE_REPARSE_POINT (0x0400)`，遇联接直接跳过。
- **三层安全防线**：默认 `--dry-run` 只读预览；硬编码 🔴 高危资产白名单 + 🟡 模型/对话禁止表（命中精确路径、子路径或递归父级包含关系直接中止）；遇 `PermissionError` / `WinError 32` 锁文件优雅跳过并记录日志。
- **动态版本识别，告别写死版本号**：自动保留 Claude Code 最新版本、Playwright 各浏览器内核最新修订号与 Codex 现役运行时，仅清理明确过期的旧版本与 `.previous-*`。

---

## 支持的清理分类与工具标签

运行 `python src/clean_ai_caches.py --list-tags` 可随时查看所有可用于 `--only` / `--exclude` 的标签：

| 分组标签 (`category`) | 清理内容说明 | 涉及工具 (`tool`) |
| :--- | :--- | :--- |
| `temp` | `%TEMP%` 临时文件与安装残留、`%LOCALAPPDATA%\CrashDumps`（保留空目录） | `system` |
| `updaters` | 桌面端自动更新安装包残留（`*-updater`） | `deepseek`, `workbuddy`, `t3code`, `antigravity`, `obsidian`, `zcode` |
| `electron` | Electron HTTP `Cache`、`CachedData`、`Code Cache`、`WebStorage`、`Crashpad` / `CrashReport` | `antigravity`, `trae`, `codebuddy`, `cursor`, `workbuddy`, `claude` |
| `logs` | 运行日志、Agent 链路追踪 `traces`、溢出缓存、远程插件目录缓存 | `workbuddy`, `trae`, `doubao`, `codex` |
| `versions` | 动态识别并清理旧版 Claude Code 二进制、旧版 Playwright 内核、Codex `.previous-*` 旧运行时（自动保留最新版） | `claude`, `playwright`, `codex` |
| `leftovers` | 混合目录内精准单删 `.old-*.exe` / `.download-*` / `claude.exe.old.*`（硬保护现役 `agy.exe`、`claude.exe`） | `magpie`, `claude` |
| `pkg` | `npm-cache`（含旧根目录残留）+ 官方命令 `uv cache clean` & `pip cache purge` | `npm`, `uv`, `pip` |

### 默认严格跳过保护（永不触碰）
- **🔴 高危资产白名单**：`AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`MEMORY.md`、`SOUL.md`、`USER.md`、`memory/`、`skills/`、`llm-wiki`、`mcp_config.json`、`settings.json`、`config.toml`、`auth.json`、`credentials.json`、所有 `.sqlite`/`.vscdb` 数据库、近期备份目录与现役程序本体。
- **🟡 需人工决策的大文件**：`conversations/`、`brain/`、`sessions/`、`projects/`、`workspace/`、`blobs/`、Hugging Face 模型权重、HyperFrames 渲染内核、`codex-primary-runtime` 以及最新一版 Playwright 内核。

---

## 快速上手

环境要求：**Windows 10 / 11 + Python 3.10+**（无需 `pip install` 任何依赖）。

### 1. 默认预览（`--dry-run`，绝对零修改）
```powershell
python src/clean_ai_caches.py
```

### 2. 按分组或工具名精细过滤
```powershell
# 仅预览系统临时文件、更新器残留与包管理器缓存
python src/clean_ai_caches.py --only temp,updaters,pkg --no-log

# 排除某些工具（例如保留 Trae CN 和 WorkBuddy 的缓存）
python src/clean_ai_caches.py --exclude trae,workbuddy
```

### 3. 显式执行清理（`--apply`）
> 建议先关闭正在运行的 AI 桌面客户端以减少 `WinError 32` 锁文件跳过。

```powershell
python src/clean_ai_caches.py --apply
```

### 4. 运行内置安全自检与单元测试
```powershell
python src/clean_ai_caches.py --self-test
python -m unittest discover -s tests -v
```

---

## 效果示例（脱敏输出）

### `--dry-run` 预览示例
```text
==============================================================================
 ai-cache-cleaner v1.0.0 | Mode: DRY-RUN
 Log File : C:\Users\<USER>\ai-cache-cleaner_dry-run_20261207_193000.log
 C:\ Free (Before): 138.71 GB / 300.01 GB
==============================================================================

--- Itemized Targets (existing items only) ---
 # | Category   | Tool        | Status         |      Size |  Files | Locked | Target
----------------------------------------------------------------------------------------------------------------------------
 1 | temp       | system      | PREVIEW        |   8.32 GB |  31311 |      0 | C:\Users\<USER>\AppData\Local\Temp
 2 | updaters   | deepseek    | PREVIEW        |  552.6 MB |      5 |      0 | C:\Users\<USER>\AppData\Local\@deepseek-aidsh-desktop-updater
 3 | electron   | trae        | PREVIEW        |  480.1 MB |   1408 |      0 | C:\Users\<USER>\AppData\Roaming\Trae CN\CachedData
 4 | logs       | workbuddy   | PREVIEW        |  449.4 MB |   1038 |      0 | C:\Users\<USER>\.workbuddy\traces
 5 | versions   | playwright  | PREVIEW        |  270.1 MB |    293 |      0 | C:\Users\<USER>\AppData\Local\ms-playwright\chromium_headless_shell-1243
 6 | leftovers  | magpie      | PREVIEW        |  633.4 MB |      7 |      0 | C:\Users\<USER>\AppData\Local\magpie-agy-cli (.old-*.exe, .download-*)
 7 | pkg        | npm         | PREVIEW        |  806.4 MB |   3334 |      0 | C:\Users\<USER>\AppData\Local\npm-cache
 8 | pkg        | uv          | PREVIEW        |  459.3 MB |   6759 |      0 | `uv cache clean` (C:\Users\<USER>\AppData\Local\uv\cache)
 9 | pkg        | pip         | PREVIEW        |  331.3 MB |    787 |      0 | `pip cache purge` (C:\Users\<USER>\AppData\Local\pip\cache)

--- Summary ---
  temp        : 8.40 GB
  updaters    : 2.22 GB
  electron    : 1.56 GB
  logs        : 999.1 MB
  versions    : 737.8 MB
  leftovers   : 988.6 MB
  pkg         : 1.66 GB
  TOTAL (Estimated Reclaimable): 16.55 GB (65650 files across 33 targets)
  Skipped Locked Files  : 0
  Skipped ReparsePoints : 0
  C:\ Free (Before -> After): 138.71 GB -> 138.71 GB (delta +0.00 GB)

[DRY-RUN COMPLETE] No files were modified. Pass --apply to execute cleanup.
```

### `--apply` 执行摘要示例
```text
--- Summary ---
  TOTAL (Actual Freed)  : 15.92 GB (64120 files across 33 targets)
  Skipped Locked Files  : 14
  Skipped ReparsePoints : 0
  C:\ Free (Before -> After): 138.71 GB -> 154.63 GB (delta +15.92 GB)
  Elapsed Time          : 11.42s
```

---

## 作为 Agent Skill 使用

本仓库根目录内置了标准 [`SKILL.md`](SKILL.md)，支持 **Claude Code**、**Codex**、**Antigravity** 等 Agent 直接加载调用。将仓库目录放入对应工具的 `skills/` 目录（或建立软链接）后，Agent 会严格遵循「先 `--dry-run` 展示清单 -> 等待人工确认 -> 再执行 `--apply`」的安全工作流。

---

## 安全免责声明

本项目自本次提交起采用 [MITNC-1.0](LICENSE)（Source-available 协议），非传统 OSI 开源协议。尽管脚本内置了默认 `--dry-run`、高危资产白名单、NTFS ReparsePoint 防穿透与单元测试校验，**在执行 `--apply` 前仍请务必审阅 `--dry-run` 输出清单**，并确保重要工作数据已做好备份。作者不对因用户修改白名单或不当执行造成的任何数据损失承担责任。
