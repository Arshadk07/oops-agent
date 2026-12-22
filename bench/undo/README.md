# Undo benchmark

Forty scripted situations where undoing an AI agent's turn is hard, and a runner that plays each one against an undo tool and grades the files left on disk. It answers three questions per scenario: is the agent's change gone, is the user's own work still there, and does redo bring back what the undo took.

```sh
pip install -e .
python bench/undo/run.py                      # oops
python bench/undo/run.py --tool git-stash     # or git-checkpoint, git-checkout, all
python bench/undo/run.py --only user-during-shell --verbose   # one scenario, with the tool's output
```

It needs Python 3.10+, git and a POSIX shell (macOS, Linux). Everything happens in temporary folders with their own `HOME` and git config; your real projects, agent configs and snapshot store are not touched. A run takes under a minute.

Results: [RESULTS.md](RESULTS.md). The scenarios in words: [SCENARIOS.md](SCENARIOS.md).

## What a scenario is

A scenario (in [`scenarios.py`](scenarios.py)) is data, and knows nothing about the tool under test:

1. **A small git project**: committed files, plus files written after the commit (uncommitted work), links, a nested repository or a stopped rebase where the scenario needs one. Every file's modified time is set an hour back, because real project files are not seconds old and a tool may look at a file's age.
2. **What the user does before the prompt** (uncommitted edits, staging).
3. **The agent's turn**: tool calls in order, each with the tool name and input the agent would report and what it does to the files. Shell calls run the real command (`rm -rf src`, `mv`, `git reset --hard`). The user can save files between two calls, while a call is open, or while several parallel calls are open.
4. **What the user does after the turn**, before running undo.
5. **The expected result.** By default every file must be byte for byte what it was just before the turn. A scenario lists the exceptions: files holding the user's own work (or another session's), with the ideal contents and the pieces of text that prove that work survived.

The harness reads the whole project four times (before the turn, before the undo, after the undo, after the redo) and compares contents, executable bits and link targets. It never asks the tool what it did.

## Grades

| Grade | Meaning |
|---|---|
| `PASS` | Every file is exactly what a correct undo leaves. |
| `PARTIAL` | Nothing is lost, but the agent's change is not fully undone: a file the agent created is still there, the agent's lines are still in a file you also edited, or contents survive under another name. Also used when the files are right but git's own state (HEAD, staged files, a rebase) changed, in the scenarios that check it. |
| `LOST-RECOVERABLE` | Work is missing from the project after the undo, and a copy exists: redo brings it back, or the exact bytes are in a commit, the stash, the reflog, the staging area or the tool's own store. |
| `LOST-PERMANENT` | Work is missing and no copy exists anywhere. |
| `N/A` | The tool has no such feature (undoing a single tool call). |

"Work is missing" covers two different failures, and the notes say which: *taken away by the undo* (the file was fine until the tool ran) and *the agent's change was not undone* (the agent destroyed it and the tool could not bring it back). The worst file decides a scenario's grade.

**Redo** is graded separately: `ok` when the project after redo is exactly what it was just before the undo. When an undo changed nothing, redo has nothing to do and is `ok`.

## What the benchmark does not measure

- Real agents. The turn is scripted, so results don't depend on a model. The hook payloads are Claude Code's.
- Speed (see [`bench/speed.py`](../speed.py)), or changes outside the project folder.
- Timing races. Hooks and edits run one after another in a fixed order; "parallel" tool calls overlap, but nothing runs at the same instant.
- Whether a tool's stored copies are private. `oops` never copies secrets and ignored files; the three git baselines copy whatever git doesn't ignore. That choice costs `oops` two scenarios here and is not credited anywhere.

The scenarios were written by the authors of `oops`, with its known weak spots included on purpose. If a scenario is unfair to a tool, or a case is missing, please open an issue.

## The tools

| `--tool` | What it is |
|---|---|
| `oops` | The real `oops hook` command fed Claude Code's hook payloads, then `oops undo -y` and `oops redo -y`. |
| `git-checkpoint` | A copy of every non-ignored file when the turn starts, put back whole on undo. The usual design of a checkpoint or rewind feature, written with plain git; it is not any product. |
| `git-stash` | `git stash push -u`; redo is `git stash pop`. No knowledge of the turn. |
| `git-checkout` | `git checkout -- . && git clean -fd`. No knowledge of the turn, no redo. |

## Adding a tool

An adapter is one class in [`tools/`](tools/) with these hook points ([`tools/base.py`](tools/base.py)):

```python
class MyTool(Tool):
    name = "my-tool"
    supports_redo = True
    supports_step = False          # can it undo one tool call of a turn?

    def prepare(self, sb): ...                                    # sb.project, sb.env, sb.root
    def session_start(self, session): ...
    def turn_start(self, session, prompt): ...
    def pre_tool(self, session, call_id, tool, tool_input): ...
    def post_tool(self, session, call_id, tool, tool_input): ...
    def turn_end(self, session): ...
    def undo(self, step=None): ...                                # the last turn
    def redo(self): ...
    def stores(self): return []                                   # git folders holding the tool's copies
```

Add the class to `TOOLS` in [`tools/__init__.py`](tools/__init__.py), then `python bench/undo/run.py --tool my-tool --verbose`. [`tools/stubs.py`](tools/stubs.py) has empty adapters for agent-vcr and rewindagents; nobody has written or run them yet, so RESULTS.md says nothing about those tools.

Rules for a fair adapter:

- Use the tool the way its documentation says an agent or a user would: its real commands, default settings, no flags that skip its safety checks.
- Keep it in the sandbox: every command runs with `sb.env` (its `HOME` is a temporary folder) and the tool's state goes under `sb.root`.
- The adapter must not read the scenario or the expected result.
- If the tool keeps copies of files somewhere other than a git folder, say so in the pull request: `stores()` is how the harness tells a loss that can be repaired from one that can't, and it would otherwise grade the tool too harshly.
- Send the full output of `run.py --tool NAME --json`, with the tool's version, so the numbers can be reproduced.

## Changing scenarios or results

`expected/oops.json` is what CI compares against (`run.py --check`): a scenario that gets worse fails the build. After a real improvement, run `python bench/undo/run.py --update-expected bench/undo/expected/oops.json`, then `python bench/undo/run.py --tool all --results bench/undo/RESULTS.md` and `python bench/undo/run.py --list` for SCENARIOS.md. A new scenario also needs to pass `tests/test_undo_bench.py`, which checks that a perfect undo gets `PASS` and that doing nothing does not.
