# Changelog

## 0.2.0

- Line-level undo for text files you edited after the turn: hunks only the agent touched are taken back, and where your edits overlap or touch the agent's, your version stays. The plan lists such files as `merge  path  (undid N agent hunks; kept M you also edited)`. A file where every agent hunk overlaps yours, binary and non-UTF-8 files stay `keep` as before. `--force` still puts the whole file back.
- Each file is checked again just before it is written: if it changed after the plan was shown (while you read it or answered the prompt), it's left alone and reported as kept. `--force` overwrites as before.
- `oops undo --dry-run` (also `oops --dry-run`): print the plan, change nothing, exit 0.
- `oops setup --slash-command` adds `/oops` to Claude Code (`~/.claude/commands/oops.md`): the agent shows the plan and runs the undo only after you confirm in the chat. `oops setup --remove` takes it out. Not available for Codex, which has no custom slash commands.
- An undo that runs inside an agent's tool call (`/oops`, or `oops` in a terminal during a long command) no longer counts as that turn's change, so `oops` afterwards doesn't take it back like a redo.
- Windows: restores no longer call `os.fchmod` (missing there before Python 3.13), and output that a Windows pipe can't encode is replaced instead of crashing. A Windows job (Python 3.12) runs the tests in CI.
- Cursor, Gemini CLI and GitHub Copilot CLI: `oops setup` finds and connects them (`oops setup cursor|gemini|copilot`, `--remove`), from each agent's hook documentation. Cursor's own runs of `~/.claude/settings.json` hooks are recorded once.
- `oops blame PATH`: for each line, the turn and step that last wrote it, or that you did, or that it predates oops (`--json` too).
- During an edit tool call (Claude Code's Edit/Write/MultiEdit/NotebookEdit, Gemini CLI's write_file/replace), only the file the tool names is counted as the agent's change, so a file you save while the agent waits at a permission prompt stays yours. `oops blame` follows the same rule.
- An undo never deletes or overwrites a file its own first snapshot couldn't save (too big, ignored or secret), even with `--force`, so `oops redo` can always bring back what it replaced.
- A file the snapshots say the agent created, but whose modified time is older than the step, is kept: it was most likely moved in from an ignored or secret file.
- More secrets are never copied: `.envrc`, `credentials*.json`, service-account keys, Terraform state and `*.tfvars`, `.kube/`.
- Faster hooks: about 41 ms per hook on 2,000 files (was about 105), 188 ms on 100,000 (was about 240). Hooks skip the CLI's imports, snapshots point at trees (no commit object), refs are written directly, and on macOS git is called without the xcrun shim.
- Snapshot cleanup drops expired refs in one git call (was one call per ref, which could hold the store lock long enough for a hook to skip its snapshot), and undo plans merges in parallel.
- Per-step undo: `oops diff N` numbers the turn's steps (tool calls that changed files, with tool and files); `oops undo N --step K` takes back one, with the same keep-what-changed-since rule, and `oops redo` brings it back.
- A folder the agent moved now goes back cleanly: undo removes the moved copies when it restores the originals.
- Undo benchmark (`bench/undo`): 40 scripted scenarios run against `oops` and three plain-git baselines, with every result in `bench/undo/RESULTS.md`, including the 10 where `oops` is partial or loses a file. CI fails when a scenario gets worse.

## 0.1.2

- `oops setup` on its own finds Codex and Claude Code and connects both (`oops setup --remove` takes oops out of both).
- Clearer messages: Claude setup says to start a new session; "nothing recorded yet" says to start an agent session once the hooks are in; redo says "deleted by your undo", not "by the agent".

## 0.1.1

- `oops status` now sees hooks installed with pipx or uv (it read the config's escaped quotes as a different command), and so does setup's check for hooks added by hand.
- `oops`, `oops undo` and `oops diff` read snapshots under the store lock, so an undo right after a session starts can't collide with the background clean-up.

## 0.1.0

First release.

- `oops` undoes the agent's last turn that changed files: every file it changed is put back, if it still looks exactly as the agent left it. Files you or a later turn changed since are kept and listed (`--force` overrides).
- Works with Codex CLI and Claude Code through their hooks: `oops setup codex|claude --write` (with a backup; `--remove` takes it out again).
- Changes are attributed per tool call (snapshot before and after each one), so your own edits while the agent works are never counted as the agent's.
- `oops list`, `oops diff`, `oops undo N`, `oops undo --file PATH`, `oops redo`, `oops status`, `oops maintain`.
- Snapshots live in a private git store outside the project; the project's `.git`, index, branches and stash are never written. Secrets (`.env*`, keys, certificates) and ignored files are never copied; files over 5 MB are skipped.
- About 85 ms per tool call on a 2,000-file project, 176 ms on 50,000 files (`bench/speed.py`).
