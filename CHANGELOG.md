# Changelog

## 0.1.0

First release.

- `oops` undoes the agent's last turn that changed files: every file it changed is put back, if it still looks exactly as the agent left it. Files you or a later turn changed since are kept and listed (`--force` overrides).
- Works with Codex CLI and Claude Code through their hooks: `oops setup codex|claude --write` (with a backup; `--remove` takes it out again).
- Changes are attributed per tool call (snapshot before and after each one), so your own edits while the agent works are never counted as the agent's.
- `oops list`, `oops diff`, `oops undo N`, `oops undo --file PATH`, `oops redo`, `oops status`, `oops maintain`.
- Snapshots live in a private git store outside the project; the project's `.git`, index, branches and stash are never written. Secrets (`.env*`, keys, certificates) and ignored files are never copied; files over 5 MB are skipped.
- About 85 ms per tool call on a 2,000-file project, 176 ms on 50,000 files (`bench/speed.py`).
