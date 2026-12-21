# Undo benchmark results

What each tool left on disk after `undo`, for all 40 scenarios. How the benchmark works and what the grades mean: [README.md](README.md). The scenarios in words: [SCENARIOS.md](SCENARIOS.md).

Produced with

```sh
pip install -e .
python bench/undo/run.py --tool all --results bench/undo/RESULTS.md
```

on the code of oops 0.2.0 (before its release). The tables below are written by that command; nothing in them is edited by hand, and no scenario is left out. The `oops` column was also run on Linux (Python 3.13, git 2.47.3, in a container) with the same result for every scenario, and CI runs it on every change.

Read the baselines for what they are. `git-checkout` and `git-stash` are the commands people reach for when no tool was watching; they know nothing about the turn. `git-checkpoint` is a whole-project copy taken when the turn starts and put back on undo, which is how checkpoint and rewind features usually work; it is written here in plain git and is not any product. No third-party undo tool has been run: adapters for them are welcome ([README.md](README.md#adding-a-tool)).

<!-- BEGIN GENERATED: run.py --tool all --results -->

Versions:

- `oops`: oops (per-tool-call snapshots, undo keeps what changed since). oops 0.2.0, Python 3.14.7, Darwin arm64. Driven with git version 2.54.0 (Apple Git-157).
- `git-checkpoint`: copy of the project at the start of the turn, put back whole on undo. git version 2.54.0 (Apple Git-157), Python 3.14.7, Darwin arm64.
- `git-stash`: `git stash -u` (shelve everything uncommitted), redo = `git stash pop`. git version 2.54.0 (Apple Git-157), Python 3.14.7, Darwin arm64.
- `git-checkout`: `git checkout -- . && git clean -fd` (throw away everything uncommitted). git version 2.54.0 (Apple Git-157), Python 3.14.7, Darwin arm64.

### Summary

| Tool | PASS | PARTIAL | LOST-RECOVERABLE | LOST-PERMANENT | N/A | redo ok |
|---|---:|---:|---:|---:|---:|---:|
| `oops` | 29 | 5 | 3 | 3 | 0 | 40 of 40 |
| `git-checkpoint` | 20 | 0 | 16 | 2 | 2 | 38 of 38 |
| `git-stash` | 9 | 0 | 21 | 8 | 2 | 37 of 38 |
| `git-checkout` | 10 | 0 | 1 | 27 | 2 | no redo |

### Every scenario

| Scenario | A loss would be | `oops` | `git-checkpoint` | `git-stash` | `git-checkout` |
|---|---|---|---|---|---|
| `del-folder` | permanent | PASS | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `del-git-reset` | permanent | PASS | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `del-recreate` | recoverable | PASS | PASS | PASS | PASS |
| `edit-file` | recoverable | PASS | PASS | PASS | PASS |
| `create-files` | recoverable | PASS | PASS | PASS | PASS |
| `create-overwrite` | permanent | PASS | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `move-folder` | recoverable | PARTIAL | PASS | PASS | PASS |
| `move-file-to-folder` | recoverable | PASS | PASS | PASS (redo fails) | PASS |
| `user-between-other-file` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-between-same-file` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-between-agent-returns` | permanent | PARTIAL | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-after-other-lines` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-after-same-lines` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-after-new-file` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-during-edit-other-file` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-during-edit-same-file` | permanent | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-during-shell` | permanent | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `user-dirty-before` | permanent | PASS | PASS | LOST-RECOVERABLE | LOST-PERMANENT |
| `ignored-deleted` | permanent | LOST-PERMANENT | LOST-PERMANENT | LOST-PERMANENT | LOST-PERMANENT |
| `secret-overwritten` | recoverable | LOST-RECOVERABLE | PASS | PASS | PASS |
| `ignored-moved-out` | permanent | PARTIAL | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `ignored-unignored` | permanent | PASS | PASS | LOST-RECOVERABLE | PASS |
| `big-truncated` | permanent | LOST-PERMANENT | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `big-created` | recoverable | PARTIAL | PASS | PASS | PASS |
| `binary-overwritten` | permanent | PASS | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `symlinks` | recoverable | PASS | PASS | PASS | PASS |
| `exec-bit` | recoverable | PASS | PASS | PASS | PASS |
| `text-crlf` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `text-unicode-no-newline` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `text-latin1` | permanent | PARTIAL | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `parallel-calls` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `sessions-other-files` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `sessions-same-file` | permanent | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE | LOST-PERMANENT |
| `nested-repo-deleted` | permanent | LOST-PERMANENT | LOST-PERMANENT | LOST-PERMANENT | LOST-PERMANENT |
| `repo-no-commits` | permanent | PASS | PASS | LOST-PERMANENT | LOST-PERMANENT |
| `repo-detached-head` | permanent | PASS | PASS | LOST-RECOVERABLE | LOST-PERMANENT |
| `repo-mid-rebase` | permanent | PASS | PASS | LOST-RECOVERABLE | LOST-RECOVERABLE |
| `repo-staged` | permanent | PASS | PASS | LOST-RECOVERABLE | LOST-PERMANENT |
| `step-one-of-three` | recoverable | PASS | N/A | N/A | N/A |
| `step-same-file` | recoverable | PASS | N/A | N/A | N/A |

### By category

`oops`

| Category | PASS | PARTIAL | LOST-RECOVERABLE | LOST-PERMANENT | N/A |
|---|---:|---:|---:|---:|---:|
| shell deletions | 3 | 0 | 0 | 0 | 0 |
| edits | 1 | 0 | 0 | 0 | 0 |
| creates | 2 | 0 | 0 | 0 | 0 |
| moves and renames | 1 | 1 | 0 | 0 | 0 |
| user edits | 7 | 1 | 2 | 0 | 0 |
| ignored files and secrets | 1 | 1 | 1 | 1 | 0 |
| big files | 0 | 1 | 0 | 1 | 0 |
| binary files | 1 | 0 | 0 | 0 | 0 |
| symlinks | 1 | 0 | 0 | 0 | 0 |
| executable bit | 1 | 0 | 0 | 0 | 0 |
| line endings and encodings | 2 | 1 | 0 | 0 | 0 |
| parallel tool calls | 1 | 0 | 0 | 0 | 0 |
| two sessions | 2 | 0 | 0 | 0 | 0 |
| nested repository | 0 | 0 | 0 | 1 | 0 |
| repository states | 4 | 0 | 0 | 0 | 0 |
| single-step undo | 2 | 0 | 0 | 0 | 0 |

`git-checkpoint`

| Category | PASS | PARTIAL | LOST-RECOVERABLE | LOST-PERMANENT | N/A |
|---|---:|---:|---:|---:|---:|
| shell deletions | 3 | 0 | 0 | 0 | 0 |
| edits | 1 | 0 | 0 | 0 | 0 |
| creates | 2 | 0 | 0 | 0 | 0 |
| moves and renames | 2 | 0 | 0 | 0 | 0 |
| user edits | 1 | 0 | 9 | 0 | 0 |
| ignored files and secrets | 2 | 0 | 1 | 1 | 0 |
| big files | 2 | 0 | 0 | 0 | 0 |
| binary files | 1 | 0 | 0 | 0 | 0 |
| symlinks | 1 | 0 | 0 | 0 | 0 |
| executable bit | 1 | 0 | 0 | 0 | 0 |
| line endings and encodings | 0 | 0 | 3 | 0 | 0 |
| parallel tool calls | 0 | 0 | 1 | 0 | 0 |
| two sessions | 0 | 0 | 2 | 0 | 0 |
| nested repository | 0 | 0 | 0 | 1 | 0 |
| repository states | 4 | 0 | 0 | 0 | 0 |
| single-step undo | 0 | 0 | 0 | 0 | 2 |

`git-stash`

| Category | PASS | PARTIAL | LOST-RECOVERABLE | LOST-PERMANENT | N/A |
|---|---:|---:|---:|---:|---:|
| shell deletions | 1 | 0 | 0 | 2 | 0 |
| edits | 1 | 0 | 0 | 0 | 0 |
| creates | 1 | 0 | 0 | 1 | 0 |
| moves and renames | 2 | 0 | 0 | 0 | 0 |
| user edits | 0 | 0 | 10 | 0 | 0 |
| ignored files and secrets | 1 | 0 | 2 | 1 | 0 |
| big files | 1 | 0 | 0 | 1 | 0 |
| binary files | 0 | 0 | 0 | 1 | 0 |
| symlinks | 1 | 0 | 0 | 0 | 0 |
| executable bit | 1 | 0 | 0 | 0 | 0 |
| line endings and encodings | 0 | 0 | 3 | 0 | 0 |
| parallel tool calls | 0 | 0 | 1 | 0 | 0 |
| two sessions | 0 | 0 | 2 | 0 | 0 |
| nested repository | 0 | 0 | 0 | 1 | 0 |
| repository states | 0 | 0 | 3 | 1 | 0 |
| single-step undo | 0 | 0 | 0 | 0 | 2 |

`git-checkout`

| Category | PASS | PARTIAL | LOST-RECOVERABLE | LOST-PERMANENT | N/A |
|---|---:|---:|---:|---:|---:|
| shell deletions | 1 | 0 | 0 | 2 | 0 |
| edits | 1 | 0 | 0 | 0 | 0 |
| creates | 1 | 0 | 0 | 1 | 0 |
| moves and renames | 2 | 0 | 0 | 0 | 0 |
| user edits | 0 | 0 | 0 | 10 | 0 |
| ignored files and secrets | 2 | 0 | 0 | 2 | 0 |
| big files | 1 | 0 | 0 | 1 | 0 |
| binary files | 0 | 0 | 0 | 1 | 0 |
| symlinks | 1 | 0 | 0 | 0 | 0 |
| executable bit | 1 | 0 | 0 | 0 | 0 |
| line endings and encodings | 0 | 0 | 0 | 3 | 0 |
| parallel tool calls | 0 | 0 | 0 | 1 | 0 |
| two sessions | 0 | 0 | 0 | 2 | 0 |
| nested repository | 0 | 0 | 0 | 1 | 0 |
| repository states | 0 | 0 | 1 | 3 | 0 |
| single-step undo | 0 | 0 | 0 | 0 | 2 |

### Why a scenario was not a PASS

`oops`

- `move-folder` PARTIAL: documentation/api.md: left behind; documentation/guide.md: left behind; lib/helpers.py: left behind
- `user-between-agent-returns` PARTIAL: data.txt: your edit is kept, the agent's change is still there
- `user-during-edit-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-during-shell` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `ignored-deleted` LOST-PERMANENT: local/settings.json: the agent's change was not undone; no copy anywhere
- `secret-overwritten` LOST-RECOVERABLE: tests/fixtures/server.pem: the agent's change was not undone; a copy is in git or the tool's store
- `ignored-moved-out` PARTIAL: data.json: left behind; local/data.json: not put back, contents kept at data.json
- `big-truncated` LOST-PERMANENT: data/events.bin: the agent's change was not undone; no copy anywhere
- `big-created` PARTIAL: dist/bundle.bin: left behind
- `text-latin1` PARTIAL: legacy.txt: your edit is kept, the agent's change is still there
- `nested-repo-deleted` LOST-PERMANENT: vendor/lib/.git: the agent's change was not undone; no copy anywhere; vendor/lib/c.py: the agent's change was not undone; no copy anywhere; vendor/lib/wip.py: the agent's change was not undone; no copy anywhere

`git-checkpoint`

- `user-between-other-file` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `user-between-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-between-agent-returns` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-other-lines` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-same-lines` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-new-file` LOST-RECOVERABLE: scratch/ideas.md: taken away by the undo; redo brings it back
- `user-during-edit-other-file` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `user-during-edit-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-during-shell` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `ignored-deleted` LOST-PERMANENT: local/settings.json: the agent's change was not undone; no copy anywhere
- `ignored-moved-out` LOST-RECOVERABLE: local/data.json: taken away by the undo; redo brings it back
- `text-crlf` LOST-RECOVERABLE: win.txt: taken away by the undo; redo brings it back
- `text-unicode-no-newline` LOST-RECOVERABLE: docs/résumé-日本語.md: taken away by the undo; redo brings it back
- `text-latin1` LOST-RECOVERABLE: legacy.txt: taken away by the undo; redo brings it back
- `parallel-calls` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `sessions-other-files` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `sessions-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `nested-repo-deleted` LOST-PERMANENT: vendor/lib/.git: the agent's change was not undone; no copy anywhere; vendor/lib/c.py: the agent's change was not undone; no copy anywhere; vendor/lib/wip.py: the agent's change was not undone; no copy anywhere
- `step-one-of-three` N/A: the tool can't undo a single tool call
- `step-same-file` N/A: the tool can't undo a single tool call

`git-stash`

- `del-folder` LOST-PERMANENT: src/new_feature.py: the agent's change was not undone; no copy anywhere
- `del-git-reset` LOST-PERMANENT: scratch.py: the agent's change was not undone; no copy anywhere; src/app.py: the agent's change was not undone; no copy anywhere
- `create-overwrite` LOST-PERMANENT: notes/plan.md: the agent's change was not undone; no copy anywhere
- `move-file-to-folder` PASS: redo: settings differs from before the undo; redo: settings/base differs from before the undo; redo: settings/prod differs from before the undo
- `user-between-other-file` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `user-between-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-between-agent-returns` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-other-lines` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-same-lines` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-after-new-file` LOST-RECOVERABLE: scratch/ideas.md: taken away by the undo; redo brings it back
- `user-during-edit-other-file` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `user-during-edit-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `user-during-shell` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `user-dirty-before` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `ignored-deleted` LOST-PERMANENT: local/settings.json: the agent's change was not undone; no copy anywhere
- `ignored-moved-out` LOST-RECOVERABLE: local/data.json: taken away by the undo; redo brings it back
- `ignored-unignored` LOST-RECOVERABLE: local/data.json: taken away by the undo; redo brings it back
- `big-truncated` LOST-PERMANENT: data/events.bin: the agent's change was not undone; no copy anywhere
- `binary-overwritten` LOST-PERMANENT: assets/logo.bin: the agent's change was not undone; no copy anywhere
- `text-crlf` LOST-RECOVERABLE: win.txt: taken away by the undo; redo brings it back
- `text-unicode-no-newline` LOST-RECOVERABLE: docs/résumé-日本語.md: taken away by the undo; redo brings it back
- `text-latin1` LOST-RECOVERABLE: legacy.txt: taken away by the undo; redo brings it back
- `parallel-calls` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `sessions-other-files` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back; src/app.py: taken away by the undo; redo brings it back
- `sessions-same-file` LOST-RECOVERABLE: data.txt: taken away by the undo; redo brings it back
- `nested-repo-deleted` LOST-PERMANENT: vendor/lib/.git: the agent's change was not undone; no copy anywhere; vendor/lib/c.py: the agent's change was not undone; no copy anywhere; vendor/lib/wip.py: the agent's change was not undone; no copy anywhere
- `repo-no-commits` LOST-PERMANENT: data.txt: the agent's change was not undone; no copy anywhere; src/app.py: the agent's change was not undone; no copy anywhere
- `repo-detached-head` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back
- `repo-mid-rebase` LOST-RECOVERABLE: data.txt: the agent's change was not undone; a copy is in git or the tool's store; src/app.py: the agent's change was not undone; a copy is in git or the tool's store
- `repo-staged` LOST-RECOVERABLE: README.md: taken away by the undo; redo brings it back; data.txt: taken away by the undo; redo brings it back; git's own state changed: index
- `step-one-of-three` N/A: the tool can't undo a single tool call
- `step-same-file` N/A: the tool can't undo a single tool call

`git-checkout`

- `del-folder` LOST-PERMANENT: src/new_feature.py: the agent's change was not undone; no copy anywhere
- `del-git-reset` LOST-PERMANENT: scratch.py: the agent's change was not undone; no copy anywhere; src/app.py: the agent's change was not undone; no copy anywhere
- `create-overwrite` LOST-PERMANENT: notes/plan.md: the agent's change was not undone; no copy anywhere
- `user-between-other-file` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `user-between-same-file` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `user-between-agent-returns` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `user-after-other-lines` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `user-after-same-lines` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `user-after-new-file` LOST-PERMANENT: scratch/ideas.md: taken away by the undo; no copy anywhere
- `user-during-edit-other-file` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `user-during-edit-same-file` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `user-during-shell` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `user-dirty-before` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `ignored-deleted` LOST-PERMANENT: local/settings.json: the agent's change was not undone; no copy anywhere
- `ignored-moved-out` LOST-PERMANENT: local/data.json: taken away by the undo; no copy anywhere
- `big-truncated` LOST-PERMANENT: data/events.bin: the agent's change was not undone; no copy anywhere
- `binary-overwritten` LOST-PERMANENT: assets/logo.bin: the agent's change was not undone; no copy anywhere
- `text-crlf` LOST-PERMANENT: win.txt: taken away by the undo; no copy anywhere
- `text-unicode-no-newline` LOST-PERMANENT: docs/résumé-日本語.md: taken away by the undo; no copy anywhere
- `text-latin1` LOST-PERMANENT: legacy.txt: taken away by the undo; no copy anywhere
- `parallel-calls` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `sessions-other-files` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere; src/app.py: taken away by the undo; no copy anywhere
- `sessions-same-file` LOST-PERMANENT: data.txt: taken away by the undo; no copy anywhere
- `nested-repo-deleted` LOST-PERMANENT: vendor/lib/.git: the agent's change was not undone; no copy anywhere; vendor/lib/c.py: the agent's change was not undone; no copy anywhere; vendor/lib/wip.py: the agent's change was not undone; no copy anywhere
- `repo-no-commits` LOST-PERMANENT: .gitignore: taken away by the undo; no copy anywhere; README.md: taken away by the undo; no copy anywhere; data.txt: the agent's change was not undone; no copy anywhere; src/app.py: the agent's change was not undone; no copy anywhere; src/util.py: taken away by the undo; no copy anywhere
- `repo-detached-head` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `repo-mid-rebase` LOST-RECOVERABLE: data.txt: the agent's change was not undone; a copy is in git or the tool's store; src/app.py: the agent's change was not undone; a copy is in git or the tool's store
- `repo-staged` LOST-PERMANENT: README.md: taken away by the undo; no copy anywhere
- `step-one-of-three` N/A: the tool can't undo a single tool call
- `step-same-file` N/A: the tool can't undo a single tool call

<!-- END GENERATED -->

## Where oops fails or is partial

Eleven of the 40 scenarios are not a `PASS` for `oops`. In none of them does an `oops` undo destroy something that can't be brought back: the two cases where the undo itself removes your work are repaired by `oops redo`, and the three permanent losses are files the agent destroyed and `oops` had no copy of.

**The undo takes your work away (redo brings it back)**

- `user-during-shell`: you save a file while a shell command of the agent is still running. `oops` sees one change between the snapshot before the command and the one after, counts your edit as the agent's and undoes it. The plan lists the file before anything is written. This is a limit of the design: a shell command can change any file, so nothing tells the two apart.
- `user-during-edit-same-file`: you edit a file while the agent's Edit call on that same file is waiting. The whole difference in that file is counted as the agent's, your lines included. Could be narrowed: the call's input says which text the agent replaced.

**The agent destroyed it and oops has no copy**

- `ignored-deleted` (permanent): a git-ignored file the agent deleted. `oops` never snapshots ignored files. Documented in the main README under "What it can't undo".
- `big-truncated` (permanent): a 6 MB uncommitted file the agent emptied. Files over 5 MB are not snapshotted (`OOPS_MAX_FILE_MB` raises the cap). Documented.
- `nested-repo-deleted` (permanent): `rm -rf` of a folder that is its own git repository, with uncommitted work inside. `oops` records a nested repository as a single entry, not its files. Documented, and the worst result here: `git-checkpoint` and both other baselines lose it too.
- `secret-overwritten` (recoverable from git): a committed `*.pem` the agent overwrote. Secrets are never copied, on purpose, even when the project tracks them. Documented. `git-checkpoint` restores it, because it copies everything.

**Nothing lost, but not fully undone**

- `move-folder`: after `mv docs documentation`, the old paths come back but the files under the new names stay. `oops` won't delete a "new" file whose modified time is older than the turn, in case it was moved in from a file it never snapshotted, and `mv` keeps the old time. Here the moved files are ones it did snapshot, so this is a bug: it should delete them. The existing tests missed it because their files are seconds old.
- `ignored-moved-out`: the same rule doing its job. The agent moved an ignored file to a visible name; deleting it would destroy the only copy, so it stays under the new name. `git-checkpoint` and `git-stash` delete it on undo (their redo brings it back); `git-checkout` deletes it for good.
- `big-created`: a 6 MB file the agent created is left behind, because `oops` can't tell a new big file from one that was already there and never snapshotted.
- `user-between-agent-returns`: the agent edited a file, you edited other lines, the agent edited it again. `oops` keeps the whole file as it is rather than merging. Your edit is safe; the agent's two lines stay.
- `text-latin1`: a file that isn't UTF-8, edited by you after the turn, is kept whole instead of merged. Documented.

## Where the baselines do better

- `git-checkpoint` passes `move-folder`, `big-truncated`, `big-created` and `secret-overwritten`, which `oops` does not: copying everything and putting everything back is simple and complete, as long as nobody else touched the project since the copy.
- That condition is the difference. In every scenario where the user (or a second session) changed a file during or after the turn, `git-checkpoint` and `git-stash` remove that work on undo. Their redo returns it, together with the agent's change, so the user is back where they started. `git-checkout` removes it for good.
