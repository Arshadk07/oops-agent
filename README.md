# oops

**Ctrl+Z for AI coding agents.** Your agent deleted a folder or rewrote the wrong files? Type `oops` and that turn is taken back, including what shell commands like `rm -rf` did to files git tracks or could track. Ignored files like `.env` or a local database are skipped unless you [`oops protect`](#protect) them. Your own uncommitted edits are kept or merged, never silently overwritten.

Works with **Codex CLI** and **Claude Code**, and through their documented hooks with **Cursor**, **Gemini CLI** and **GitHub Copilot CLI** ([agents](#agents)). Local, free, no API key, no service to run.

![oops restoring a folder an agent deleted](https://raw.githubusercontent.com/Arshadk07/oops-agent/main/docs/demo.gif)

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

Type `/oops` in a new session: the agent shows the plan (`oops undo --dry-run`) and only runs the undo after you say yes. In the other agents, run `oops` in a terminal.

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
| `oops protect PATTERN...` | Also snapshot files oops skips: ignored files, `.env`, local databases ([Protect](#protect)); `--list`, `--remove PATTERN` |
| `oops guard on` | Make the agent ask you before commands oops can't undo ([Guard](#guard)); `off`, `status`, `check 'CMD'` |
| `oops status` | Hooks, snapshot store, speed, what is protected |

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

## Protect

By default oops skips what git ignores and anything that looks like a secret, so an agent's `rm -rf` or `git clean -fdx` loses your `.env` and your local database for good. Name the ones you want back:

```sh
oops protect .env '*.db'       # in the project; patterns are like .gitignore lines
oops protect --list            # what is protected here, and which files are saved
oops protect --remove .env     # stop, and delete every stored copy of the files it covered
```

- **Nothing is protected until you ask**, and it is per project. The patterns are kept in the project's store folder, not in your repo.
- Protected files go through the same undo as everything else: the plan, the merge with your own later edits, `oops redo`, and the rule that an undo never removes a file its own first snapshot didn't save.
- **Copies are not encrypted.** They sit in the private store outside the project (`~/.local/state/oops-agent/`, folder `0700`, object files readable only by your user), next to the other snapshots, and are dropped with them after 7 days. oops has no key management and doesn't invent any: if a second plain copy of a secret on your own disk is not acceptable, don't protect that file. A restored protected file comes back `0600`.
- `oops protect --remove PATTERN` rewrites every snapshot without those files, prunes the store, and checks the old contents are gone. `rm -rf ~/.local/state/oops-agent` deletes everything.
- `oops diff` and `oops blame` never print a protected file's contents.
- **Patterns.** A bare name (`.env`, `*.db`) matches at any depth but is not searched for inside folders the project ignores (`node_modules/`, `data/`), so hooks stay fast. To protect files in an ignored folder, name the folder (`data/`) or the path (`data/*.db`).
- **Size.** Protected files may be up to 50 MB each (`OOPS_PROTECT_MAX_FILE_MB`) instead of 5 MB. Every change to a protected file stores a new full copy, so a large database that changes on every tool call grows the store quickly; bigger files are reported by `oops protect --list` and left alone.
- **SQLite.** `X-wal` and `X-journal` are saved and restored together with a protected `X` (the `-shm` file is rebuilt by SQLite). A snapshot is a plain file copy: if a process is writing the database at that moment the copy can be inconsistent, so stop the app before you rely on it.

## Guard

Some things can't be put back by restoring files. With guard on, the agent asks you before it runs one of them:

```sh
oops guard on                  # or: oops setup --guard
oops guard check 'git push --force origin main'   # what would guard do with this command?
oops guard status              # on or off, and what it does in each agent
```

It asks before: `git push` with `--force`, `-f`, `--force-with-lease`, `--mirror`, `--delete` or a `+ref`/`:ref`; `git clean` with `-x` or `-X` (ignored files); `git stash drop` and `clear`; `rm`, `rmdir`, `mv` and `find -delete` on paths outside the project (temp folders excepted), on the whole project, or on `.git`; `DROP TABLE`, `DROP DATABASE`, `DROP SCHEMA` and `TRUNCATE` given to `psql`, `mysql`, `mariadb` or `sqlite3`, and `dropdb`; `terraform`/`tofu`/`terragrunt`/`pulumi` `destroy`; `kubectl delete` and `helm uninstall`; `docker volume rm`/`prune`, `docker system prune` and `compose down -v`; `dd of=/dev/...`, `mkfs` and `wipefs -a`; and the agent itself running `oops guard off` or `oops setup --remove`.

It does not ask for what oops can undo or what changes nothing: `rm -rf node_modules` or any delete inside the project, `git reset --hard`, a plain `git push`, `terraform plan`, `--dry-run`, or `echo "git push --force"`.

- The command is read, never run. oops splits it the way a shell does (quotes including `$'...'`, `&&`, `;`, pipes, `$(...)` and backticks also inside double quotes, heredocs, `sudo` and `env` prefixes, `bash -c '...'`, `cd` before `rm`) and looks at the words. A command it can't read gets no opinion and runs as if guard were off; one nested too deep in `bash -c` or `eval` to follow is asked about.
- **It only ever asks.** Guard never denies a command, and it is off until you turn it on. Where nobody can answer (`claude -p`, Copilot CLI's autopilot), those agents turn a question into a refusal themselves.
- **Which agents.** A hook can only ask where the agent's documentation gives it a way to:

| Agent | With guard on |
|---|---|
| Claude Code | Asks: `permissionDecision: "ask"` from PreToolUse ([docs](https://code.claude.com/docs/en/hooks)) |
| Copilot CLI | Asks: `permissionDecision: "ask"` from preToolUse ([docs](https://docs.github.com/en/copilot/reference/hooks-reference)) |
| Codex CLI | Nothing: hooks can deny, but `"ask"` is "parsed but not supported yet" ([docs](https://developers.openai.com/codex/hooks)) |
| Cursor | Nothing: `"ask"` is "not enforced for preToolUse" ([docs](https://cursor.com/docs/agent/hooks)) |
| Gemini CLI | Nothing: BeforeTool can only allow or deny ([docs](https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md)) |

- It is a seat belt, not a sandbox: the list is short on purpose, and a command hidden in a script file, in `python -c`, over `ssh`, or behind a variable is not seen.

## Why not just ask the agent, or use git?

- **Asking the agent to undo is another turn.** It rewrites the files again from memory, often misses what its shell commands changed, and spends tokens doing it. `oops` puts back the exact bytes, instantly, with no model involved.
- **Git only knows what you committed.** Agents change files between your commits, many times per prompt. A `git checkout` throws away your own uncommitted edits along with the agent's.
- **Native undo is partial.** Codex removed `/undo` ([#9203](https://github.com/openai/codex/issues/9203), 500+ 👍). Claude Code's `/rewind` (also `/undo`) doesn't track a file that only shell commands changed; its own docs list "Bash command changes not tracked" as a limitation ([checkpointing docs](https://code.claude.com/docs/en/checkpointing)).
- **`oops` counts only what the agent did.** It compares the project just before and just after each of the agent's tool calls, so edits you make between the agent's tool calls are never counted as the agent's. During an edit tool call (Claude's Edit or Write, Gemini's write_file), only the file the tool names counts, so saving another file while the agent waits at a permission prompt is safe. During a shell command (say, a long test run), an edit you make can't be told apart from the agent's; the plan shows it before anything is written, and `oops redo` brings it back.

### How it compares

Plenty of tools snapshot an agent's work; that part isn't new. What `oops` is built around is **attribution per tool call plus a line-level merge**: it takes back what the agent did in a turn, in five agents, while your own edits survive, even edits in the same file.

| | Shell changes (`rm -rf`) | Your edits since the agent | Scope |
|---|---|---|---|
| Claude Code `/rewind` | A file only shell commands changed isn't tracked ([docs](https://code.claude.com/docs/en/checkpointing)) | Restore can discard them | Claude Code |
| Copilot CLI rewind | Tracked | Skips the whole file ([docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/roll-back-changes)) | Copilot CLI |
| Cline, Roo, Gemini CLI checkpoints | Tracked (shadow git) | Restore resets the workspace | That one agent |
| [agent-vcr](https://github.com/ixchio/agent-vcr) | Tracked, plus `.env`, databases, `.git` | Restores whole snapshots | 9 agents |
| [rewindagents](https://github.com/Johnbjoseph-cybersec/rewindagents) | Tracked | Per step; refuses when they overlap | 7 agents |
| **`oops`** | Tracked; `.env`, ignored files and local databases when you [`oops protect`](#protect) them; [asks first](#guard) before what no snapshot can undo (Claude Code, Copilot CLI) | Undoes the agent's lines, keeps yours, even in the same file | 5 agents |

Already use [jj](https://github.com/jj-vcs/jj)? It snapshots your working copy when a jj command runs, but knows nothing about agent turns. `oops` is for plain git repos: no workflow change, and it undoes by agent turn. Sandboxes and worktrees limit damage; `oops` undoes it in place. They work well together.

## How it works

The original design, with the formal model and the properties the tests check: **[the oops paper (PDF, 4 pages)](docs/oops-paper.pdf)**. It describes 0.1; the numbers, agents and limits on this page are the current ones.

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

With nothing protected and guard off (the defaults), both features cost one file check per hook: no measurable difference at 2,000 files. Guard on adds no measurable time either. Protected patterns add one `git ls-files` per hook: about 6 ms at 2,000 files with a 10,000-file ignored `node_modules/`, which is not walked.

## Undo benchmark

[`bench/undo`](bench/undo) holds 40 scripted situations where undoing an agent's turn is hard: `rm -rf`, your edits between, during and after the agent's tool calls, ignored files and secrets, big and binary files, links, parallel calls, two sessions, a nested repository, a stopped rebase. Each one plays a turn against the tool, runs its undo and redo, and grades the files left on disk. The run is deterministic and takes under a minute: `python bench/undo/run.py`.

| | PASS | Partial | Lost, recoverable | Lost for good | Redo works |
|---|---:|---:|---:|---:|---:|
| **`oops`** 0.3.0 | 30 | 4 | 3 | 3 | 40 of 40 |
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

- **Anything outside the project folder**: databases, deployed servers, `~/.ssh`, cloud resources, git pushes. If an agent drops a production table, `oops` can't help. [`oops guard`](#guard) makes Claude Code and Copilot CLI ask you before the commonest of these; it can't undo them either.
- **Ignored files.** Files matched by `.gitignore` (like `node_modules/`, build output, `.env`) are not snapshotted, so they can't be restored, unless you [`oops protect`](#protect) them.
- **Secrets**, on purpose: `.env*`, `.envrc`, `*.pem`, `*.key`, SSH keys, `credentials*.json`, service-account keys, Terraform state and `*.tfvars`, kube config and similar are never copied, even if your repo tracks them. The one exception is a file you name with `oops protect`.
- **Files over 5 MB** (change with `OOPS_MAX_FILE_MB`); 50 MB for protected files (`OOPS_PROTECT_MAX_FILE_MB`).
- **A protected database a process is writing** while the snapshot is taken: the copy can be inconsistent.
- **The conversation.** `oops` restores files, not the agent's chat history.
- **Two agents at once in one project.** Each records its own tool calls, but while both are running a change made in one's tool call can land in the other's window. Undo still shows the plan first.
- **The agent's lines in hunks you also edited.** Where your edit overlaps or sits right next to the agent's, that hunk stays as you left it. Use `--force` for the whole file, or fix those lines by hand.
- **Binary or non-UTF-8 files you edited after the turn** are kept whole, not merged.
- **Nested git repos and submodules** inside the project (a `vendor/` with its own `.git`): their contents aren't snapshotted.
- Projects that aren't git repos (`git init` first), and folders that are your home directory.

## Safety

- Hooks never block or fail the agent: any problem is written to stderr and `errors.log`, and the tool call goes ahead. The one exception is `oops guard`, off by default, which makes the agent ask you first.
- `setup --write` backs up the config, validates the result (TOML/JSON) before writing, and `setup --remove` takes out exactly what it added.
- Restores never follow a symlink out of the project.
- Snapshots older than 7 days are pruned daily (`oops maintain --days N`).
- Secrets are never snapshotted: `.env` files, private keys (`*.pem`, `*.key`, `id_rsa*`), `.ssh/`, `.aws/`, `.gnupg/`, `.netrc`, `.npmrc` and `.pypirc` are skipped even when a project tracks them, and so are files over 5 MB (`OOPS_MAX_FILE_MB`). Only `oops protect PATTERN` changes that, for the files you name: their copies are stored unencrypted in the private store, and `oops protect --remove` deletes them. Add big generated folders to `.gitignore` so they stay out of snapshots too.

## Tested with

- Codex CLI 0.160.1 and Claude Code 2.1.353 (live runs: the agent deleted a folder and rewrote a file; `oops` restored both while an uncommitted edit stayed intact)
- Cursor, Gemini CLI and Copilot CLI: built from their hook documentation (December 2026) and tested by replaying the payloads it shows; no live runs yet
- `oops guard`: the answers for Claude Code and Copilot CLI are built from their hook documentation and tested by replaying payloads; no live runs yet
- macOS (live runs) and Linux (CI), Python 3.10 to 3.13. Windows is experimental: its CI job (Python 3.12) is non-blocking and some tests still fail there; no live runs yet.

## Uninstall

```sh
oops setup --remove            # hooks and /oops, from every agent (or: oops setup claude --remove)
pipx uninstall oops-agent       # or: uv tool uninstall oops-agent
rm -rf ~/.local/state/oops-agent   # Windows: %LOCALAPPDATA%\oops-agent
```

## License

MIT. Provided as is, without warranty. Keep committing your work: `oops` is a safety net, not a backup.
