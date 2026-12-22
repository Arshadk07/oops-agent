# Contributing

Bug reports and pull requests are welcome.

**Reporting a bug.** Please include your OS, Python version, the agent and its version, `oops status`, and the output of `oops list` and `oops diff N` for the turn in question. If oops ever overwrote something you wrote, that is the most important kind of bug: say so in the title.

**Security issues** go through [SECURITY.md](SECURITY.md), not public issues.

**Developing.**

```sh
git clone https://github.com/Arshadk07/oops-agent && cd oops-agent
python -m venv .venv && .venv/bin/pip install -e . pytest ruff
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests bench
```

Tests never touch your real agent configs or snapshot store: `tests/conftest.py` points `HOME` and the store at temporary folders.

**Ground rules for changes.**

- By default nothing a person wrote is ever overwritten. A change that could weaken that needs a test showing it can't.
- Hooks must never break the agent: a hook that fails exits 0 and logs, it doesn't raise.
- No runtime dependencies beyond Python and git.
- Adding an agent: link its official hook documentation in `hook.py`, and add tests that replay the payloads the docs show.

**Undo benchmark.** `python bench/undo/run.py` plays 40 hard undo scenarios against oops; CI fails if one gets worse than `bench/undo/expected/oops.json`. To add a scenario, or an adapter for another undo tool, see [bench/undo/README.md](bench/undo/README.md). Results for other tools are only published from an adapter that anyone can run.
