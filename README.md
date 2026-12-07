# Hibi (日々)

Hibi is a local-first desktop workspace for managing tasks, milestones, Markdown notes, focus sessions, and Git repositories in one native window. Everything lives in a single SQLite database on disk with no account, cloud sync service, or background telemetry.

You can attach Hibi to local Git repositories to track commits alongside tasks and work hours, or use the built-in **Personal** workspace without Git.

![Dashboard](docs/screenshots/dashboard.png)

## Hibi for the Web

There is a browser build of Hibi — **Hibi for Web** — in [`web/`](web/). It is the same local-first workspace (workspaces, kanban tasks with the quick-add grammar, Markdown-ish notes, a Pomodoro focus timer, and a dashboard) reimplemented in C on [CUI](https://github.com/yappologistic/CUI) and compiled to WebAssembly. No account, no server: data is stored in the browser's local storage on the device.

- **Open it**: <https://x017.github.io/hibi/> (once GitHub Pages is enabled for the repo — see [`web/README.md`](web/README.md))
- **Embed it on your site**: `<iframe src="https://x017.github.io/hibi/" style="width:100%;height:640px;border:0" title="Hibi"></iframe>`
- **Built and deployed with GitHub Actions** (`.github/workflows/pages.yml`) — clang compiles `web/src/hibi.c` to `wasm` on every push to `main`.

The web build does not include the desktop-only parts (Git repository tracking, the CLI, the system tray, screenshots). See [`web/README.md`](web/README.md) for details, development, and embedding.

## Install

Requires Python 3.10+ and `git` on `PATH` if you use Git repositories.

### System-Wide or Per-User Install (`install.sh`)

`install.sh` copies Hibi into an isolated virtualenv (`/usr/local/lib/hibi` or `~/.local/lib/hibi`), installs the `hibi` executable onto `PATH`, and registers desktop integration (`.desktop` launcher + quick-capture dock actions + SVG icon on Linux; `Hibi.app` bundle on macOS) without modifying your OS Python packages:

```bash
git clone https://github.com/x017/hibi.git
cd hibi

# System-wide (/usr/local/bin/hibi + desktop entry; prompts via sudo if needed)
./install.sh

# Or per-user (~/.local/bin/hibi + ~/.local/share/applications/hibi.desktop, no sudo)
./install.sh --user

# Include optional system tray & hotkey packages (pystray, Pillow, pynput)
./install.sh --with-tray

# Uninstall binaries and desktop entry (leaves ~/.local/share/hibi/hibi.db intact)
./install.sh --uninstall
```

### Run from Source (`uv` or `venv`)

```bash
# With uv
uv sync
uv run hibi

# Or with pip / venv
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/hibi
```

Optional extras for OS quick-capture and tray integration:

- `hibi capture` uses `tkinter` (on Debian/Ubuntu: `sudo apt install python3-tk`).
- `hibi tray` uses `pystray`, `Pillow`, and `pynput` (`pip install pystray Pillow pynput`).
- GitHub PR/CI status in Daily Workspace shells out to [`gh`](https://cli.github.com/) using your existing `gh auth` session; Hibi never reads or stores API tokens.

## What's Inside

### Work & Milestones

Tasks and milestones share one data model and four views: **Todo & Milestones**, **Kanban Board**, **Gantt Timeline**, and **Calendar**.

- Any item can be toggled between a regular **Todo** and a **Milestone** (`⚑` with custom version/release label).
- If a task description contains GitHub-flavored Markdown checkboxes (`- [ ]` / `- [x]`), its completion percentage is calculated directly from checked steps; otherwise you can set progress manually.
- Tasks support Pomodoro estimates, daily/weekly repeat schedules (spawning the next occurrence once upon completion), multi-tag filters, start/due dates, and logged work time.

![Work & Milestones](docs/screenshots/tasks.png)

### Pomodoro & Blackhole Focus

Inspired by [Pomodorus](https://github.com/yazdanctx/pomodorus): while a focus session is active, the interface shifts to a high-contrast monochrome stage so only active timer signals stand out.

- **Pomodoro**: configurable work, short chill, and long chill intervals. Nominal work time is credited as soon as a session finishes; letting the completion bell ring deducts the overtime from your break rather than silently starting the next timer.
- **Blackhole (`∞`)**: open-ended stopwatch for deep work when fixed intervals get in the way. Counts up until you click **Stop & Credit Focus** (or **Discard**).
- **Focus Profile**: 7-day, 30-day, and 90-day focus curves with per-day session breakdowns.

![Pomodoro Blackhole Focus](docs/screenshots/pomodoro.png)

### Git Workbench

LazyGit-style working-tree, history, and conflict management for attached repositories:

- **Hunk & line-level staging**: step through diff hunks (`n` / `b`), stage or unstage individual hunks (`s` / `u`), or select specific `-` / `+` lines inside a hunk to stage, unstage, or discard.
- **Inline Diff Code Editor**: switch between `Diff`, `Diff + Edit` (live diff above a syntax-highlighted editor), and `Editor` (`e` jumps directly to the active hunk line; `Ctrl+S` saves; **Save & Stage** writes and stages in one step).
- **Merge Conflict Resolver**: detects active `merge`, `rebase`, `cherry-pick`, `revert`, and `bisect` sequencer states with top **Continue / Skip / Abort** controls. Conflicted files open side-by-side `Ours vs Theirs` conflict region diffs above a live merged code buffer with per-region **Accept Ours**, **Accept Theirs**, and **Accept Both** actions.
- **Interactive commit & branch tools**: non-interactive commit **Reword**, **Squash**, **Fixup**, **Drop**, **Cherry-pick**, **Revert**, and **Soft / Mixed / Hard Reset**; branch checkout, merge, rebase-onto, fast-forward, rename, and `--force-with-lease` push; **Reflog** recovery timeline, linked **Worktrees**, and **Remotes** management.
- **Task linking**: link commits to tasks from the Commit Composer (`[task:<id>]`).

![Git Workbench](docs/screenshots/git-workbench.png)

### Notes Studio & Knowledge Graph

- Folder-organized Markdown notes with Editor, Split, and Reader modes, syntax-highlighted code editing, GFM tables, callout blocks (`> [!NOTE]`, `> [!WARNING]`), YAML frontmatter badges, and `.md` import/export.
- `[[Wiki Links]]` (`[[Note Title]]`, `[[Note Title#Heading]]`, `[[Note Title|Alias]]`) render as interactive links in preview and automatically build forward links, backlinks, and an interactive **Knowledge Graph** (`Node Canvas`, `Flow Graph`, and `Link Flow & Map`).
- Recursive Obsidian / Markdown folder import copies `.md` files into SQLite once while preserving folder paths; external vault files are never modified.
- Note checklists (`- [ ]`) can be promoted into tracked project tasks idempotently, and completing the task checks off the corresponding line in the note.

![Daily Workspace & Knowledge Graph](docs/screenshots/knowledge-graph.png)

### Typography, Themes & Persian RTL

- **Themes**: Nexa Dark, Nexa Light, OS Auto, 8 built-in developer presets (Tokyo Night, Catppuccin Mocha, Nord Frost, Rosé Pine, Gruvbox Dark, Dracula, Solarized Light, Paper & Ink), and a full token-level Theme Creator with hex import/export.
- **Fonts & UI Scale**: independent selectors for **UI Font**, **Persian / RTL Font** (auto-detected via SFNT `OS/2` Arabic Unicode range bits), and **Code / Monospace Font**, `.ttf` / `.otf` file loading, and `0.80x`–`1.60x` proportional UI & font scaling (`Ctrl+=` / `Ctrl+-` / `Ctrl+0`). Bundled `NotoSansJP` covers Japanese kana/kanji out of the box.
- **Bilingual LTR / RTL**: full English (LTR) and Persian / فارسی (RTL) layout switching, connected Arabic/Persian shaping in text inputs, and Persian numerals in timers.

![Settings & Theme Customization](docs/screenshots/customization.png)

## Quick-Add Task Syntax

Used by `hibi add`, `hibi capture`, Kanban column quick-add, and the task composer:

| Token | Meaning | Examples |
|---|---|---|
| `#tag` | Attach tag (created if new) | `#backend`, `#ui/fonts`, `#v0.4` |
| `!priority` | Set priority (`medium` by default) | `!low`, `!medium`, `!high`, `!urgent` |
| `today` / `tomorrow` | Set due date relative to today | `Fix migration tomorrow` |
| `next <weekday>` | Next occurrence of weekday | `Prepare release notes next friday` |
| `YYYY-MM-DD` | Explicit ISO due date | `Cut rc1 2026-12-15` |

Example:

```bash
hibi --project hibi add "Verify WAL checkpoint before backup tomorrow !high #storage #test"
```

## CLI Reference

Running `hibi` (or `python -m hibi`) with no arguments opens the GUI. All subcommands run headlessly without creating a window and default to the `Personal` workspace unless `--project <name-or-id>` is given.

```bash
hibi projects                           # List project IDs and names
hibi add "Write parser tests !high #qa" # Add a task using quick-add syntax
hibi --project hibi add "Ship v0.4"     # Add a task to a specific project

hibi start [task_id]                    # Start a persistent CLI timer (survives shell exit)
hibi status                             # Print elapsed time on the running CLI timer
hibi stop                               # Stop CLI timer and log work (splits across midnight)

hibi journal [--date YYYY-MM-DD]        # Generate or update daily review note
hibi digest  [--date YYYY-MM-DD]        # Generate or update 7-day digest note
hibi import /path/to/obsidian-vault     # Recursively import .md files into active project

hibi backup ~/backups/hibi.sqlite3      # Consistent online SQLite backup (0600 permissions)
hibi restore ~/backups/hibi.sqlite3 --yes  # Replace DB (close Hibi first; keeps .before-restore)
hibi sync ~/private-hibi-sync push      # Write snapshot + commit + push to a private Git repo
hibi sync ~/private-hibi-sync pull      # Fast-forward pull snapshot into ~/private-hibi-sync

hibi capture                            # Open standalone Tk quick-capture popup
hibi tray                               # Run system tray icon (Ctrl+Alt+H hotkey on X11/macOS/Win)
```

> **Wayland note:** Wayland compositors block global X11-style key listeners by design. Bind a desktop shortcut directly to `hibi capture` in your compositor settings instead of relying on `hibi tray`'s global hotkey.

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+K` / `Cmd+K` | Open Command Palette |
| `Ctrl+1` | Dashboard |
| `Ctrl+2` | Work & Milestones |
| `Ctrl+3` | Git Workbench |
| `Ctrl+4` | Notes Studio |
| `Ctrl+5` | Settings |
| `Ctrl+6` or `Ctrl+P` | Pomodoro & Blackhole Timer |
| `Ctrl+7` | Daily Workspace & Knowledge Graph |
| `Ctrl+S` / `Cmd+S` | Save current Markdown note or active Git editor buffer |
| `Ctrl+=` / `Ctrl++`, `Ctrl+-`, `Ctrl+0` | Zoom UI scale in (`+5%`), out (`-5%`), or reset (`1.00x`) |
| `j` / `k`, `Space`, `n` / `b`, `s` / `u`, `e`, `?` | LazyGit navigation, stage/unstage, hunk step, hunk stage/unstage, inline edit, and keymap inside Git Workbench |
| `F11` | Toggle fullscreen |

## Data Storage & Backups

- **Database path**: `~/.local/share/hibi/hibi.db` by default. Set `HIBI_DATA_DIR=/custom/dir` to relocate the database and automatic backups (useful for isolated profiles or testing).
- **Automatic backups**: Hibi writes rolling SQLite online backups under `$HIBI_DATA_DIR/backups/` (keeping the 14 most recent daily snapshots).
- **Single-writer Git sync**: `hibi sync <repo> push|pull` exchanges whole SQLite snapshots through a separate private Git repository you control. Pulling downloads `hibi.sqlite3` into that sync folder without overwriting a live open database; apply it explicitly with `hibi restore <path> --yes` after closing Hibi.

## Development & Tests

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

The test suite covers the SQLite layer, quick-add parser, recurring tasks, habits, wiki-link graph & Obsidian import, Pomodoro/Blackhole state machine, headless UI rendering across English and Persian RTL, font/theme customization, and snapshot backup/restore.
