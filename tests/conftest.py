import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from oops_agent import hook


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own store and its own (empty) global git config."""
    monkeypatch.setenv("OOPS_HOME", str(tmp_path / "oops-home"))
    gitcfg = tmp_path / "gitconfig"
    gitcfg.write_text("[user]\n\tname = t\n\temail = t@t\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitcfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("NO_COLOR", "1")
    # agents' config folders default to ~/.cursor, ~/.gemini, ~/.copilot: never the real ones
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # where Windows looks
    for var in ("COPILOT_HOME", "GEMINI_CLI_HOME", "CURSOR_PROJECT_DIR"):
        monkeypatch.delenv(var, raising=False)
    # hooks start `oops maintain` as a detached process; in tests it would run beside the test and
    # race the store it checks, so tests call store.maintain() themselves when they need it
    monkeypatch.setattr(hook, "_spawn", lambda args: None)
    yield


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    (p / "src" / "utils").mkdir(parents=True)
    for i in range(5):
        (p / "src" / "utils" / ("u%d.py" % i)).write_text("def f%d():\n    return %d\n" % (i, i))
    (p / "src" / "app.py").write_text("import utils\n")
    (p / "README.md").write_text("# demo\n")
    (p / ".gitignore").write_text("node_modules/\n*.log\n")
    run(["git", "init", "-q"], p)
    run(["git", "add", "-A"], p)
    run(["git", "commit", "-qm", "init"], p)
    return p


class Agent:
    """Drives the hooks the way Codex or Claude Code would."""

    def __init__(self, project: Path, agent="codex", session=None):
        self.project = project
        self.agent = agent
        self.session = session or str(uuid.uuid4())
        self.turn_id = None

    def payload(self, **kw):
        base = {"session_id": self.session, "cwd": str(self.project)}
        if self.agent == "codex" and self.turn_id:
            base["turn_id"] = self.turn_id
        base.update(kw)
        return base

    def start(self):
        return hook.handle("SessionStart", self.agent, self.payload(source="startup"))

    def prompt(self, text):
        self.turn_id = str(uuid.uuid4())
        return hook.handle("UserPromptSubmit", self.agent, self.payload(prompt=text))

    def tool(self, action, name="shell", tool_input=None):
        tid = str(uuid.uuid4())
        tool_input = tool_input or {}
        hook.handle("PreToolUse", self.agent, self.payload(tool_name=name, tool_input=tool_input, tool_use_id=tid))
        action()
        hook.handle("PostToolUse", self.agent, self.payload(tool_name=name, tool_input=tool_input, tool_use_id=tid,
                                                            tool_response={}))

    def stop(self):
        return hook.handle("Stop", self.agent, self.payload(stop_hook_active=False))


def rmtree(p):
    shutil.rmtree(p)


@pytest.fixture
def agent(project):
    a = Agent(project)
    a.start()
    return a


def chdir(p):
    os.chdir(p)
