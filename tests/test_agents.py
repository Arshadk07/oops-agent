"""Cursor, Gemini CLI and Copilot CLI: their hook payloads, shaped as their docs show them.

Payload samples follow the documented examples (field names verbatim), with the paths pointed at
the test project:
  Cursor:  https://docs.grok.com/build/agents-window/hooks (was cursor.com/docs/agent/hooks)
  Gemini:  https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md
  Copilot: https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-hooks-reference
"""
import io
import json
import os
import subprocess
import sys

import pytest

from oops_agent import hook, install, undo
from oops_agent.store import Store, project_root


def turns(project):
    store = Store(project_root(str(project)))
    return store, [t for t in undo.turns(store) if t.agent != undo.OOPS]


def undo_last(project):
    store, ts = turns(project)
    return undo.apply(store, undo.plan(store, ts[-1]))


# ------------------------------------------------------------------------------ Cursor


def cursor_common(project, generation="gen-1"):
    return {"conversation_id": "conv-1", "generation_id": generation, "model": "m", "model_id": "m",
            "model_params": [], "cursor_version": "3.1.0", "workspace_roots": [str(project)],
            "user_email": None, "transcript_path": None}


def cursor_tool(project, event, tid, name="Shell", generation="gen-1", **extra):
    payload = dict(cursor_common(project, generation), hook_event_name=event, tool_name=name,
                   tool_input={"command": "rm -rf src/utils", "working_directory": str(project)},
                   tool_use_id=tid, cwd=str(project), **extra)
    return hook.handle(event, "cursor", payload)


def test_cursor_turn_is_recorded_and_undone(project):
    c = cursor_common(project)
    hook.handle("sessionStart", "cursor", dict(c, hook_event_name="sessionStart", session_id="conv-1",
                                               is_background_agent=False, composer_mode="agent"))
    hook.handle("beforeSubmitPrompt", "cursor", dict(c, hook_event_name="beforeSubmitPrompt",
                                                     prompt="remove the utils", attachments=[]))
    cursor_tool(project, "preToolUse", "abc123", agent_message="Removing...")
    import shutil
    shutil.rmtree(project / "src" / "utils")
    cursor_tool(project, "postToolUse", "abc123", tool_output='{"exitCode":0}', duration=12)
    cursor_tool(project, "preToolUse", "abc124", name="Write")
    (project / "README.md").write_text("half written")
    cursor_tool(project, "postToolUseFailure", "abc124", name="Write", error_message="Command timed out after 30s",
                failure_type="timeout", duration=30000, is_interrupt=False)
    hook.handle("stop", "cursor", dict(c, hook_event_name="stop", status="completed", loop_count=0))

    store, ts = turns(project)
    (t,) = ts
    assert (t.agent, t.session, t.key, t.prompt) == ("cursor", "conv-1", "gen-1", "remove the utils")
    assert [s.step for s in undo.steps(t)] == [1, 2] and undo.step_tool(undo.steps(t)[0]) == "Shell"
    r = undo_last(project)
    assert len(r["restored"]) == 6
    assert (project / "README.md").read_text() == "# demo\n" and (project / "src" / "utils" / "u0.py").exists()


def test_cursor_generations_are_turns(project):
    for gen, name in (("gen-1", "a.txt"), ("gen-2", "b.txt")):
        hook.handle("beforeSubmitPrompt", "cursor", dict(cursor_common(project, gen), prompt=name, attachments=[]))
        cursor_tool(project, "preToolUse", "t-" + gen, generation=gen)
        (project / name).write_text("x")
        cursor_tool(project, "postToolUse", "t-" + gen, generation=gen)
    _, ts = turns(project)
    assert [t.key for t in ts] == ["gen-1", "gen-2"]


@pytest.mark.parametrize("event, expected", [("preToolUse", {"permission": "ask"}), ("beforeSubmitPrompt", {"continue": True}),
                                             ("postToolUse", None), ("stop", None)])
def test_cursor_gets_the_answer_it_needs_even_when_the_snapshot_fails(tmp_path, capsys, monkeypatch, event, expected):
    def boom(*a):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(hook, "handle", boom)
    assert hook.run(event, "cursor", io.StringIO('{"cwd": "%s"}' % tmp_path)) == 0
    out = capsys.readouterr().out
    assert (json.loads(out) if out else None) == expected


def test_cursor_answer_through_the_real_command(project):
    payload = dict(cursor_common(project), tool_name="Shell", tool_input={}, tool_use_id="z", cwd=str(project))
    r = subprocess.run([sys.executable, "-m", "oops_agent", "hook", "preToolUse", "--agent", "cursor"],
                       input=json.dumps(payload), capture_output=True, text=True, cwd=project, env=dict(os.environ))
    assert r.returncode == 0 and json.loads(r.stdout) == {"permission": "ask"}, r.stderr


def test_oops_claude_hooks_run_by_cursor_count_once(project, monkeypatch):
    # Cursor also runs ~/.claude/settings.json hooks; its payloads carry cursor_version
    payload = dict(cursor_common(project), tool_name="Shell", tool_input={}, tool_use_id="q", cwd=str(project))
    monkeypatch.setattr(install, "installed_for", lambda agent: False)
    rec = hook.handle("PreToolUse", "claude", payload)
    assert rec["agent"] == "cursor" and rec["turn"] == "gen-1"
    monkeypatch.setattr(install, "installed_for", lambda agent: agent == "cursor")
    assert hook.handle("PreToolUse", "claude", payload) is None


# ------------------------------------------------------------------------------ Gemini CLI


def gemini(project, event, **extra):
    base = {"session_id": "g-1", "transcript_path": "/tmp/t.json", "cwd": str(project), "hook_event_name": event,
            "timestamp": "2026-12-21T10:00:00Z"}
    return hook.handle(event, "gemini", dict(base, **extra))


def test_gemini_turn_with_parallel_tools_is_recorded_and_undone(project):
    gemini(project, "SessionStart", source="startup")
    gemini(project, "BeforeAgent", prompt="rewrite two files")
    a = {"file_path": "README.md", "content": "A"}
    b = {"command": "rm src/app.py", "description": "remove", "dir_path": "."}
    gemini(project, "BeforeTool", tool_name="write_file", tool_input=a)
    gemini(project, "BeforeTool", tool_name="run_shell_command", tool_input=b)
    (project / "README.md").write_text("A")
    gemini(project, "AfterTool", tool_name="write_file", tool_input=a, tool_response={"llmContent": "ok"})
    (project / "src" / "app.py").unlink()  # the shell call finishes after the write's AfterTool
    gemini(project, "AfterTool", tool_name="run_shell_command", tool_input=b, tool_response={"llmContent": "ok"})
    gemini(project, "AfterAgent", prompt="rewrite two files", prompt_response="done", stop_hook_active=False)

    store, (t,) = turns(project)
    assert (t.agent, t.prompt) == ("gemini", "rewrite two files")
    assert sorted(undo.changes(store, t)) == ["README.md", "src/app.py"]
    assert [undo.step_tool(s) for s in undo.steps(t)] == ["write_file", "run_shell_command"]
    undo_last(project)
    assert (project / "README.md").read_text() == "# demo\n" and (project / "src" / "app.py").exists()


def test_gemini_prompts_are_turns_and_print_nothing(project, capsys):
    for prompt in ("one", "two"):
        payload = {"session_id": "g-2", "cwd": str(project), "hook_event_name": "BeforeAgent", "prompt": prompt}
        assert hook.run("BeforeAgent", "gemini", io.StringIO(json.dumps(payload))) == 0
    assert capsys.readouterr().out == ""
    _, ts = turns(project)
    assert [t.prompt for t in ts] == ["one", "two"]


# ------------------------------------------------------------------------------ Copilot CLI


def copilot(project, event, **extra):
    return hook.handle(event, "copilot", dict({"sessionId": "cp-1", "timestamp": 1767000000000, "cwd": str(project)}, **extra))


def test_copilot_turn_is_recorded_and_undone(project):
    copilot(project, "sessionStart", source="new")
    copilot(project, "userPromptSubmitted", prompt="delete the readme")
    copilot(project, "preToolUse", toolName="bash", toolArgs={"command": "rm README.md"})
    (project / "README.md").unlink()
    copilot(project, "postToolUse", toolName="bash", toolArgs={"command": "rm README.md"},
            toolResult={"resultType": "success", "textResultForLlm": ""})
    copilot(project, "preToolUse", toolName="edit", toolArgs={"path": "src/app.py"})
    (project / "src" / "app.py").write_text("broken")
    copilot(project, "postToolUseFailure", toolName="edit", toolArgs={"path": "src/app.py"}, error="failed")
    copilot(project, "agentStop", transcriptPath="/tmp/t", stopReason="end_turn", stop_hook_active=False)

    store, (t,) = turns(project)
    assert (t.agent, t.session, t.prompt) == ("copilot", "cp-1", "delete the readme")
    assert sorted(undo.changes(store, t)) == ["README.md", "src/app.py"]
    undo_last(project)
    assert (project / "README.md").exists() and (project / "src" / "app.py").read_text() == "import utils\n"


def test_same_arguments_twice_pair_in_order(project):
    copilot(project, "userPromptSubmitted", prompt="touch twice")
    args = {"command": "date >> log.txt"}
    for _ in range(2):
        copilot(project, "preToolUse", toolName="bash", toolArgs=args)
        with open(project / "notes.txt", "a") as f:
            f.write("x\n")
        copilot(project, "postToolUse", toolName="bash", toolArgs=args)
    store, (t,) = turns(project)
    assert [sorted(undo.changes(store, s)) for s in undo.steps(t)] == [["notes.txt"], ["notes.txt"]]


# ------------------------------------------------------------------------------ setup


@pytest.fixture
def agent_homes(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "check_interpreter", lambda: None)
    monkeypatch.setattr(install, "works", lambda cmd: True)
    return tmp_path / "home"


def test_cursor_setup_keeps_your_hooks_and_remove_restores(agent_homes):
    path = agent_homes / ".cursor" / "hooks.json"
    path.parent.mkdir()
    mine = {"version": 1, "hooks": {"stop": [{"command": "./audit.sh"}]}}
    path.write_text(json.dumps(mine, indent=2) + "\n")
    install.setup("cursor")
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["hooks"]["stop"][0] == {"command": "./audit.sh"}
    pre = data["hooks"]["preToolUse"][0]
    assert install.is_ours(pre["command"]) and pre["matcher"] == install.CURSOR_MATCHER and pre["timeout"] == 15
    assert "sessionStart" in data["hooks"] and "matcher" not in data["hooks"]["sessionStart"][0]
    assert install.installed()["cursor"]
    install.setup("cursor")  # again: no duplicates
    assert len(json.loads(path.read_text())["hooks"]["preToolUse"]) == 1
    install.setup("cursor", remove=True)
    assert json.loads(path.read_text()) == mine and list(path.parent.glob("hooks.json.bak-oops-*"))


def test_cursor_remove_after_your_edits_keeps_them(agent_homes):
    install.setup("cursor")
    path = agent_homes / ".cursor" / "hooks.json"
    data = json.loads(path.read_text())
    data["hooks"]["preToolUse"].append({"command": "./mine.sh", "matcher": "Shell"})
    path.write_text(json.dumps(data, indent=2))
    install.setup("cursor", remove=True)
    after = json.loads(path.read_text())
    assert after["hooks"] == {"preToolUse": [{"command": "./mine.sh", "matcher": "Shell"}]}


def test_gemini_setup_and_remove(agent_homes):
    path = agent_homes / ".gemini" / "settings.json"
    path.parent.mkdir()
    original = '{\n  "theme": "dark"\n}\n'
    path.write_text(original)
    install.setup("gemini")
    data = json.loads(path.read_text())
    assert data["theme"] == "dark"
    (group,) = data["hooks"]["BeforeTool"]
    assert group["matcher"] == install.GEMINI_MATCHER and group["hooks"][0]["timeout"] == 15000
    assert group["hooks"][0]["type"] == "command" and install.is_ours(group["hooks"][0]["command"])
    assert "matcher" not in data["hooks"]["BeforeAgent"][0]
    assert set(data["hooks"]) == {"SessionStart", "BeforeAgent", "BeforeTool", "AfterTool", "AfterAgent"}
    install.setup("gemini", remove=True)
    assert path.read_text() == original


def test_gemini_home_override(agent_homes, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "g"))
    install.setup("gemini")
    assert install.is_ours((tmp_path / "g" / ".gemini" / "settings.json").read_text())


def test_copilot_setup_writes_its_own_file_that_never_denies_a_tool(agent_homes):
    install.setup("copilot")
    path = agent_homes / ".copilot" / "hooks" / "oops.json"
    data = json.loads(path.read_text())
    assert data["version"] == 1 and set(data["hooks"]) == set(install.COPILOT_EVENTS)
    (pre,) = data["hooks"]["preToolUse"]
    assert pre["bash"].endswith(" || true") and pre["powershell"].endswith("; exit 0") and pre["timeoutSec"] == 15
    assert "matcher" not in pre
    assert install.installed()["copilot"]
    install.setup("copilot", remove=True)
    assert not path.exists()


def test_copilot_bash_line_succeeds_even_when_oops_is_gone(agent_homes, monkeypatch):
    monkeypatch.setattr(install, "launcher", lambda: ["/nonexistent/oops"])
    (pre,) = install.copilot_hooks()["preToolUse"]
    assert subprocess.run(["bash", "-c", pre["bash"]], input="{}", capture_output=True, text=True).returncode == 0


def test_setup_finds_the_new_agents_by_their_folders(agent_homes, monkeypatch):
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    assert install.detect() == []
    for d in (".cursor", ".gemini", ".copilot"):
        (agent_homes / d).mkdir()
    assert install.detect() == ["cursor", "gemini", "copilot"]


@pytest.mark.parametrize("agent", ["cursor", "gemini", "copilot"])
def test_printed_hooks(agent_homes, agent):
    text = install.printed(agent)
    doc = json.loads(text.split("\n", 1)[1])
    assert "hooks" in doc and install.is_ours(text) and "--agent %s" % agent in text
