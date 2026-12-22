# oops

**Ctrl+Z for AI coding agents.** Your agent deleted a folder or rewrote the wrong files? Type `oops` and that turn is taken back, including what shell commands like `rm -rf` did to files git tracks or could track (not ignored files like `.env` or `node_modules`). Your own uncommitted edits are kept or merged, never silently overwritten.

Works with **Codex CLI** and **Claude Code**, and through their documented hooks with **Cursor**, **Gemini CLI** and **GitHub Copilot CLI** ([agents](#agents)). Local, free, no API key, no service to run.

![oops restoring a folder an agent deleted](docs/demo.gif)

<sub>The agent turn in this recording is scripted ([docs/demo_agent.py](docs/demo_agent.py)) so it's reproducible; `README.md` staying modified is the user's own uncommitted note, left alone. Live runs with the real CLIs are under [Tested with](#tested-with).</sub>

```
$ oops
Turn 12 · codex · 2 min ago · "the helpers in src/utils are unused, delete them"
  restore  src/app.py             (changed by the agent)
  restore  src/utils/helper_1.py  (deleted by the agent)
  restore  src/utils/helper_2.py  (deleted by the agent)
  merge    src/config.py          (undid 2 agent hunks; kept 1 you also edited)
  keep     README.md              (changed since this turn; use --force to put it back anyway)
Undo these 4 changes? [y/N] y
✓ Done: 3 restored, 1 merged, 0 removed. Nothing else was touched.
  Changed your mind? oops redo
```

## Quick start

**1. Install** (Python 3.10+):

```sh
pipx install oops-agent        # or: uv tool install oops-agent
```

**2. Connect it to your agents:**

```sh
oops setup         # finds your agents (Codex, Claude Code, Cursor, Gemini CLI, Copilot CLI) and adds the hooks; configs are backed up first
```

**3. Start a new agent session** in a git project. Codex asks you once to approve the new hooks: approve the oops ones. The other agents need no approval (Cursor reloads its hooks by itself).

**4. Check it's on:**

```sh
oops status        # "hooks installed", and snapshots appear after the agent's first tool call
```

That's all. Work as usual; there's nothing to remember until something goes wrong.

**When the agent breaks something**, in a terminal in that project:

```sh
oops               # shows what it will put back, then asks: press y
oops redo          # changed your mind? brings the agent's version back
```

**Undo from the chat** (Claude Code, optional):

```sh
oops setup --slash-command   # adds /oops to Claude Code (~/.claude/commands/oops.md)
```

Type `/oops` in a new session: the agent shows the plan (`oops undo --dry-run`) and only runs the undo after you say yes. Codex has no custom slash commands, so there it's `oops` in a terminal.

**Try it safely first** (one minute, in a throwaway repo):

```sh
mkdir try-oops && cd try-oops && git init
echo "print('my app')" > app.py && git add . && git commit -m start
echo "my note, not committed" >> app.py
```

Now open Codex or Claude Code in `try-oops` and ask it to *"delete app.py and create hello.py"*. When it's done, run `oops` and press `y`: `app.py` is back, your uncommitted note included, and `hello.py` is gone.

## Use

| Command | What it does |
|---|---|
| `oops` | Undo the agent's last turn that changed files (asks first; `-y` to skip) |
| `oops list` | Recent turns: when, which agent, how many files, the prompt |
| `oops diff [N]` | What turn N changed, with its steps (each tool call that changed files) numbered; `--step K` for one |
| `oops undo N` | Undo a specific turn; `--file PATH` for just one file or folder; `--step K` for just one tool call |
| `oops --dry-run` | Show what would be put back, change nothing |
| `oops blame PATH` | For each line of a file: the turn and step that last wrote it, or `(you)`, or `(before oops)`; `--json` |
| `oops redo` | Take back your last undo |
| `oops status` | Hooks, snapshot store, speed |

A **turn** is one prompt you sent and everything the agent did for it. A **step** is one of its tool calls.

```
$ oops diff 41
Turn 41 · claude · 3 min ago · "add logging and a helper"
  step 1  Edit         src/app.py
  step 3  Bash         src/utils/helper.py, tests/test_helper.py
  (1 other tool call changed no files)
$ oops undo 41 --step 3        # takes back only what step 3 did

$ oops blame src/app.py
                                   (before oops)               1) import os
#41 s1    claude  2026-12-21 10:26 "add logging and a he…"     2) import logging
                  2026-12-21 10:31 (you)                       3) # my note
                                   (not snapshotted yet)       4) x = 1
```

## Why not just ask the agent, or use git?

- **Asking the agent to undo is another turn.** It rewrites the files again from memory, often misses what its shell commands changed, and spends tokens doing it. `oops` puts back the exact bytes, instantly, with no model involved.
- **Git only knows what you committed.** Agents change files between your commits, many times per prompt. A `git checkout` throws away your own uncommitted edits along with the agent's.
- **Native undo is partial.** Codex removed `/undo` ([#9203](https://github.com/openai/codex/issues/9203), 500+ 👍). Claude Code's `/rewind` (also `/undo`) doesn't track a file that only shell commands changed; its own docs list "Bash command changes not tracked" as a limitation ([checkpointing docs](https://code.claude.com/docs/en/checkpointing)).
- **`oops` counts only what the agent did.** It compares the project just before and just after each of the agent's tool calls, so edits you make between the agent's tool calls are never counted as the agent's. During an edit tool call (Claude's Edit or Write, Gemini's write_file), only the file the tool names counts, so saving another file while the agent waits at a permission prompt is safe. During a shell command (say, a long test run), an edit you make can't be told apart from the agent's; the plan shows it before anything is written, and `oops redo` brings it back.

### How it compares

Plenty of tools snapshot an agent's work; that part isn't new. What `oops` adds is **attribution per tool call plus a line-level merge**: it takes back what the agent did in a turn, across every agent you use, while your own edits survive, even edits in the same file.

| | Shell changes (`rm -rf`) | Your edits since the agent | Scope |
|---|---|---|---|
| Claude Code `/rewind` | A file only shell commands changed isn't tracked ([docs](https://code.claude.com/docs/en/checkpointing)) | Restore can discard them | Claude Code |
| Copilot CLI rewind | Tracked | Skips the whole file ([docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/roll-back-changes)) | Copilot CLI |
| Cline, Roo, Gemini CLI checkpoints | Tracked (shadow git) | Restore resets the workspace | That one agent |
| [agent-vcr](https://github.com/ixchio/agent-vcr) | Tracked, plus `.env`, databases, `.git` | Restores whole snapshots | 9 agents |
| [rewindagents](https://github.com/Johnbjoseph-cybersec/rewindagents) | Tracked | Per step; refuses when they overlap | 7 agents |
| **`oops`** | Tracked | Undoes the agent's lines, keeps yours, even in the same file | 5 agents |

Already use [jj](https://github.com/jj-vcs/jj)? It snapshots your working copy when a jj command runs, but knows nothing about agent turns. `oops` is for plain git repos: no workflow change, and it undoes by agent turn. Sandboxes and worktrees limit damage; `oops` undoes it in place. They work well together.

## How it works

Full design, with the formal model, the properties the tests check, and benchmarks up to 100,000 files: **[the oops paper (PDF, 4 pages)](docs/oops-paper.pdf)**.

```
your prompt ─▶ snapshot ─▶ agent tool call ─▶ snapshot ─▶ ... ─▶ turn ends
                  │                              │
                  └──── private git store (outside your project) ────┘
```

- Each hook runs `git add -A` and `git write-tree` into a **separate git database** under `~/.local/state/oops-agent/` (folder permissions 0700). Your project's `.git`, index, branches and stash are never written. Alongside the snapshots it keeps a small log with the first 100 characters of each prompt (for `oops list`); nothing leaves your machine. Hooks call the installed `oops` by its absolute path.
- Unchanged files are not re-read (git's stat cache), so a snapshot costs about the same as `git status`.
- The first snapshot borrows your project's own index and objects, then copies what it needs in the background, so later `git gc` in your repo can't break an undo.
- **Undo is surgical.** For each file the turn changed: if it still looks exactly as the agent left it, it is put back. If you or a later turn edited a text file since, it is merged line by line (`git merge-file`): hunks only the agent touched are taken back, and where your edits overlap or touch the agent's, your version stays. The plan lists these as `merge`. A file where every agent hunk is one you also edited, a binary file, or anything that can't be merged cleanly is kept whole and listed. `--force` puts whole files back instead; `oops redo` brings your version back, because every undo is snapshotted too.
- **Nothing changes under you.** Each file is checked again just before it is written: if it changed while you were reading the plan, it's left as it is and reported.
- An undo run inside an agent's tool call (`/oops`, or `oops` in a terminal during a long command) is recorded as the undo, not as the agent's change.
- **Steps** are the turn's tool calls, numbered in the order they started. `--step K` runs the same planner on that one call's before/after snapshots, so a file a later step or you changed since is kept. Tool calls that ran in parallel overlap, so a step's window can include a parallel call's change.
- **Blame** reads the file's version in every snapshot (one `git cat-file --batch-check`), the distinct versions (one `--batch`), and diffs each version against the one before in memory. A change between two consecutive snapshots that both sit inside one tool call is that turn and step's; any other change is yours. 300 turns with 600 changes to a 2,000-line file: 0.6 s, start-up included. It follows a path, not renames, and only as far back as the kept snapshots (7 days by default); an `oops undo` is named as the change that brought lines back.

## Speed

Measured with [`bench/speed.py`](bench/speed.py) on an M-series Mac, whole hook process including Python start-up. A tool call runs two hooks, one before and one after:

| Project size | Per hook (median) | Per tool call | First snapshot |
|---|---|---|---|
| 2,000 files | 41 ms | about 80 ms | 0.15 s |
| 10,000 files | 58 ms | about 120 ms | 0.2 s |
| 50,000 files | 121 ms | about 240 ms | 0.6 s |
| 100,000 files | 188 ms | about 380 ms | 1.0 s |

Without borrowing the project's git objects, the first snapshot of a 50,000-file project takes about 19 s; with it, 0.6 s. Store size stays small: 500 turns on a 10,000-file project take about 6 MB after cleanup.

In Claude Code, Cursor and Gemini CLI, read-only tools (read, search, web) skip the snapshot entirely.

## Undo benchmark

[`bench/undo`](bench/undo) holds 40 scripted situations where undoing an agent's turn is hard: `rm -rf`, your edits between, during and after the agent's tool calls, ignored files and secrets, big and binary files, links, parallel calls, two sessions, a nested repository, a stopped rebase. Each one plays a turn against the tool, runs its undo and redo, and grades the files left on disk. The run is deterministic and takes under a minute: `python bench/undo/run.py`.

| | PASS | Partial | Lost, recoverable | Lost for good | Redo works |
|---|---:|---:|---:|---:|---:|
| **`oops`** 0.2.0 | 30 | 4 | 3 | 3 | 40 of 40 |
| Copy of the project at turn start, put back whole (`git-checkpoint`) | 20 | 0 | 16 | 2 | 38 of 38 |
| `git stash -u` | 9 | 0 | 21 | 8 | 37 of 38 |
| `git checkout -- . && git clean -fd` | 10 | 0 | 1 | 27 | none |

The three baselines are plain git, not other products; none of them can undo a single tool call, so two scenarios don't apply to them. `oops` is not perfect here. Its three permanent losses are files the agent destroyed that it never copies (an ignored file, a file over 5 MB, a nested repository). The whole-project copy beats it on three scenarios (two with big files, one with a tracked certificate), and in 16 others its undo removes work that isn't the agent's (yours, or another session's); its redo returns that work together with the agent's change. Every scenario, every result and each of the 10 where `oops` falls short: **[bench/undo/RESULTS.md](bench/undo/RESULTS.md)**. Adding another tool is one adapter class: [bench/undo/README.md](bench/undo/README.md#adding-a-tool).

## Agents

| Agent | Config `oops setup` edits | Hooks used | How a tool call's before/after pair up |
|---|---|---|---|
| Codex CLI | `~/.codex/config.toml` | SessionStart, UserPromptSubmit, Pre/PostToolUse, Stop | `tool_use_id`, turns by `turn_id` |
| Claude Code | `~/.claude/settings.json` | same | `tool_use_id`, turns counted from prompts |
| Cursor | `~/.cursor/hooks.json` | sessionStart, beforeSubmitPrompt, preToolUse, postToolUse(Failure), stop ([docs](https://cursor.com/docs/agent/hooks)) | `tool_use_id`, turns by `generation_id` |
| Gemini CLI | `~/.gemini/settings.json` | SessionStart, BeforeAgent, BeforeTool, AfterTool, AfterAgent ([docs](https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md)) | tool name + arguments (no id in the payload) |
| Copilot CLI | `~/.copilot/hooks/oops.json` | sessionStart, userPromptSubmitted, preToolUse, postToolUse(Failure), agentStop ([docs](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-hooks-reference)) | tool name + arguments (no id in the payload) |

- **Cursor** requires an answer from `preToolUse`; oops answers `{"permission": "ask"}`, which its docs say is accepted and not enforced for preToolUse, so oops neither blocks nor approves anything. Cursor also runs the hooks in `~/.claude/settings.json`; with oops's Cursor hooks in place those calls are not recorded twice. Tab completions have no before-hook, so they are not counted as the agent's.
- **Copilot CLI** denies a tool call when a preToolUse command fails, so the oops line ends in `|| true`.
- **Not supported:** Cline (its extension hooks give no id to pair a tool call's before and after, need a settings toggle, and the hook reference is no longer on its docs site), OpenCode and Amp (in-process plugins, not command hooks).

## What it can't undo

Be clear about this before you rely on it:

- **Anything outside the project folder**: databases, deployed servers, `~/.ssh`, cloud resources, git pushes. If an agent drops a production table, `oops` can't help.
- **Ignored files.** Files matched by `.gitignore` (like `node_modules/`, build output, `.env`) are not snapshotted, so they can't be restored.
- **Secrets**, on purpose: `.env*`, `.envrc`, `*.pem`, `*.key`, SSH keys, `credentials*.json`, service-account keys, Terraform state and `*.tfvars`, kube config and similar are never copied, even if your repo tracks them.
- **Files over 5 MB** (change with `OOPS_MAX_FILE_MB`).
- **The conversation.** `oops` restores files, not the agent's chat history.
- **Two agents at once in one project.** Each records its own tool calls, but while both are running a change made in one's tool call can land in the other's window. Undo still shows the plan first.
- **The agent's lines in hunks you also edited.** Where your edit overlaps or sits right next to the agent's, that hunk stays as you left it. Use `--force` for the whole file, or fix those lines by hand.
- **Binary or non-UTF-8 files you edited after the turn** are kept whole, not merged.
- **Nested git repos and submodules** inside the project (a `vendor/` with its own `.git`): their contents aren't snapshotted.
- Projects that aren't git repos (`git init` first), and folders that are your home directory.

## Safety

- Hooks never block or fail the agent: any problem is written to stderr and `errors.log`, and the tool call goes ahead.
- `setup --write` backs up the config, validates the result (TOML/JSON) before writing, and `setup --remove` takes out exactly what it added.
- Restores never follow a symlink out of the project.
- Snapshots older than 7 days are pruned daily (`oops maintain --days N`).
- Secrets are never snapshotted: `.env` files, private keys (`*.pem`, `*.key`, `id_rsa*`), `.ssh/`, `.aws/`, `.gnupg/`, `.netrc`, `.npmrc` and `.pypirc` are skipped even when a project tracks them, and so are files over 5 MB (`OOPS_MAX_FILE_MB`). Add big generated folders to `.gitignore` so they stay out of snapshots too.

## Tested with

- Codex CLI 0.160.1 and Claude Code 2.1.353 (live runs: the agent deleted a folder and rewrote a file; `oops` restored both while an uncommitted edit stayed intact)
- Cursor, Gemini CLI and Copilot CLI: built from their hook documentation (December 2026) and tested by replaying the payloads it shows; no live runs yet
- macOS (live runs) and Linux (CI), Python 3.10 to 3.13. Windows: the test suite runs in CI (Python 3.12) from 0.2.0; no live runs yet.

## Uninstall

```sh
oops setup --remove            # hooks and /oops, from every agent (or: oops setup claude --remove)
pipx uninstall oops-agent       # or: uv tool uninstall oops-agent
rm -rf ~/.local/state/oops-agent   # Windows: %LOCALAPPDATA%\oops-agent
```

## License

MIT. Provided as is, without warranty. Keep committing your work: `oops` is a safety net, not a backup.
