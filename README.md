# oops

**Ctrl+Z for AI coding agents.** Your agent deleted a folder or rewrote the wrong files? Type `oops` and that turn is taken back, including what shell commands like `rm -rf` did. Your own uncommitted work is never touched.

Works with **Codex CLI** and **Claude Code**. Local, free, no API key, no service to run.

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
oops setup         # finds Codex and Claude Code and adds the hooks (your config is backed up first)
```

**3. Start a new agent session** in a git project. Codex asks you once to approve the new hooks: approve the oops ones. Claude Code needs no approval.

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
| `oops diff [N]` | What turn N changed |
| `oops undo N` | Undo a specific turn; `--file PATH` for just one file or folder |
| `oops --dry-run` | Show what would be put back, change nothing |
| `oops redo` | Take back your last undo |
| `oops status` | Hooks, snapshot store, speed |

A **turn** is one prompt you sent and everything the agent did for it.

## Why not just ask the agent, or use git?

- **Asking the agent to undo is another turn.** It rewrites the files again from memory, often misses what its shell commands changed, and spends tokens doing it. `oops` puts back the exact bytes, instantly, with no model involved.
- **Git only knows what you committed.** Agents change files between your commits, many times per prompt. A `git checkout` throws away your own uncommitted edits along with the agent's.
- **Native undo is partial.** Codex removed `/undo` ([#9203](https://github.com/openai/codex/issues/9203), 500+ 👍). Claude Code's `/rewind` only tracks its own edit tools, not files changed through shell commands ([#87575](https://github.com/anthropics/claude-code/issues/87575)).
- **`oops` counts only what the agent did.** It compares the project just before and just after each of the agent's tool calls, so edits you make in your editor meanwhile are never treated as the agent's.

Already use [jj](https://github.com/jj-vcs/jj)? It snapshots your working copy too. `oops` is for plain git repos: no workflow change, and it undoes by agent turn.

## How it works

Full design, with the formal model, proofs and benchmarks up to 100,000 files: **[the oops paper (PDF, 4 pages)](docs/oops-paper.pdf)**.

```
your prompt ─▶ snapshot ─▶ agent tool call ─▶ snapshot ─▶ ... ─▶ turn ends
                  │                              │
                  └──── private git store (outside your project) ────┘
```

- Each hook runs `git add -A` and `git write-tree` into a **separate git database** under `~/.local/state/oops-agent/` (folder permissions 0700). Your project's `.git`, index, branches and stash are never written.
- Unchanged files are not re-read (git's stat cache), so a snapshot costs about the same as `git status`.
- The first snapshot borrows your project's own index and objects, then copies what it needs in the background, so later `git gc` in your repo can't break an undo.
- **Undo is surgical.** For each file the turn changed: if it still looks exactly as the agent left it, it is put back. If you or a later turn edited a text file since, it is merged line by line (`git merge-file`): hunks only the agent touched are taken back, and where your edits overlap or touch the agent's, your version stays. The plan lists these as `merge`. A file where every agent hunk is one you also edited, a binary file, or anything that can't be merged cleanly is kept whole and listed. `--force` puts whole files back instead; `oops redo` brings your version back, because every undo is snapshotted too.
- **Nothing changes under you.** Each file is checked again just before it is written: if it changed while you were reading the plan, it's left as it is and reported.
- An undo run inside an agent's tool call (`/oops`, or `oops` in a terminal during a long command) is recorded as the undo, not as the agent's change.

## Speed

Measured with [`bench/speed.py`](bench/speed.py) on an M-series Mac, full hook call including Python start-up:

| Project size | Per tool call (median) | First snapshot |
|---|---|---|
| 2,000 files | 85 ms | 0.2 s |
| 20,000 files | 116 ms | 0.3 s |
| 50,000 files | 176 ms | 0.5 s |

In Claude Code, read-only tools (Read, Grep, Glob, web) skip the snapshot entirely.

## What it can't undo

Be clear about this before you rely on it:

- **Anything outside the project folder**: databases, deployed servers, `~/.ssh`, cloud resources, git pushes. If an agent drops a production table, `oops` can't help.
- **Ignored files.** Files matched by `.gitignore` (like `node_modules/`, build output, `.env`) are not snapshotted, so they can't be restored.
- **Secrets**, on purpose: `.env*`, `*.pem`, `*.key`, SSH keys and similar are never copied, even if your repo tracks them.
- **Files over 5 MB** (change with `OOPS_MAX_FILE_MB`).
- **The conversation.** `oops` restores files, not the agent's chat history.
- **The agent's lines in hunks you also edited.** Where your edit overlaps or sits right next to the agent's, that hunk stays as you left it. Use `--force` for the whole file, or fix those lines by hand.
- **Binary or non-UTF-8 files you edited after the turn** are kept whole, not merged.
- Projects that aren't git repos (`git init` first), and folders that are your home directory.

## Safety

- Hooks never block or fail the agent: any problem is written to stderr and `errors.log`, and the tool call goes ahead.
- `setup --write` backs up the config, validates the result (TOML/JSON) before writing, and `setup --remove` takes out exactly what it added.
- Restores never follow a symlink out of the project.
- Snapshots older than 7 days are pruned daily (`oops maintain --days N`).
- Secrets are never snapshotted: `.env` files, private keys (`*.pem`, `*.key`, `id_rsa*`), `.ssh/`, `.aws/`, `.gnupg/`, `.netrc`, `.npmrc` and `.pypirc` are skipped even when a project tracks them, and so are files over 5 MB (`OOPS_MAX_FILE_MB`). Add big generated folders to `.gitignore` so they stay out of snapshots too.

## Tested with

- Codex CLI 0.160.1 and Claude Code 2.1.353 (live runs: the agent deleted a folder and rewrote a file; `oops` restored both while an uncommitted edit stayed intact)
- macOS (live runs) and Linux (CI), Python 3.10 to 3.13. Windows: the test suite runs in CI (Python 3.12) from 0.2.0; no live runs yet.

## Uninstall

```sh
oops setup --remove            # hooks and /oops, from every agent (or: oops setup claude --remove)
pipx uninstall oops-agent       # or: uv tool uninstall oops-agent
rm -rf ~/.local/state/oops-agent
```

## License

MIT. Provided as is, without warranty. Keep committing your work: `oops` is a safety net, not a backup.
