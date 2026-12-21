# Changelog

## Unreleased

- Cursor, Gemini CLI and GitHub Copilot CLI: `oops setup` finds and connects them (`oops setup cursor|gemini|copilot`, `--remove`), from each agent's hook documentation. Cursor's own runs of `~/.claude/settings.json` hooks are recorded once.
- `oops blame PATH`: for each line, the turn and step that last wrote it, or that you did, or that it predates oops (`--json` too).
- Per-step undo: `oops diff N` numbers the turn's steps (tool calls that changed files, with tool and files); `oops undo N --step K` takes back one, with the same keep-what-changed-since rule, and `oops redo` brings it back.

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
