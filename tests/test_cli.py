import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import Agent, run

from oops_agent import cli, install, undo
from oops_agent.store import Store


def oops(args, cwd, env_extra=None, input=None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run([sys.executable, "-m", "oops_agent", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, input=input)


def test_oops_y_undoes_the_last_turn_and_redo_puts_it_back(project, agent):
    agent.prompt("clean up the utils folder")
    agent.tool(lambda: shutil.rmtree(project / "src" / "utils"))
    agent.stop()

    r = oops(["list"], project)
    assert "clean up the utils folder" in r.stdout and "5" in r.stdout

    r = oops(["diff"], project)
    assert "deleted file mode" in r.stdout

    r = oops(["-y"], project)
    assert r.returncode == 0, r.stderr
    assert "5 restored" in r.stdout and (project / "src" / "utils" / "u4.py").exists()

    r = oops(["list"], project)
    assert "(undone)" in r.stdout

    r = oops(["redo", "-y"], project)
    assert r.returncode == 0, r.stderr
    assert not (project / "src" / "utils").exists()


def test_without_a_terminal_it_asks_for_y_and_changes_nothing(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").unlink())
    agent.stop()
    r = oops([], project, input="")
    assert r.returncode == 1 and "add -y" in r.stderr
    assert not (project / "README.md").exists()


def test_undo_skips_turns_that_changed_nothing(project, agent):
    agent.prompt("edit readme")
    agent.tool(lambda: (project / "README.md").write_text("x\n"))
    agent.stop()
    agent.prompt("just a question, no edits")
    agent.tool(lambda: None)
    agent.stop()
    r = oops(["-y"], project)
    assert "edit readme" in r.stdout
    assert (project / "README.md").read_text() == "# demo\n"


def test_only_one_file(project, agent):
    agent.prompt("x")
    agent.tool(lambda: [(project / "README.md").unlink(), (project / "src" / "app.py").unlink()])
    agent.stop()
    r = oops(["undo", "--file", "README.md", "-y"], project)
    assert r.returncode == 0
    assert (project / "README.md").exists() and not (project / "src" / "app.py").exists()


def test_outside_a_project(tmp_path):
    r = oops(["list"], tmp_path)
    assert r.returncode != 0 and "git project" in r.stderr


def test_status(project, agent):
    r = oops(["status"], project)
    assert "store" in r.stdout and "hooks" in r.stdout


# ------------------------------------------------------------------------------ setup


@pytest.fixture
def homes(tmp_path, monkeypatch):
    codex, claude = tmp_path / "codex", tmp_path / "claude"
    codex.mkdir()
    claude.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setattr(install, "check_interpreter", lambda: None)
    monkeypatch.setattr(install, "works", lambda cmd: True)
    return codex, claude


@pytest.mark.skipif(sys.version_info < (3, 11), reason="TOML validation needs tomllib")
def test_codex_setup_and_remove_restore_the_file_exactly(homes):
    codex, _ = homes
    original = 'model = "x"\n\n[hooks]\n\n[[hooks.Stop]]\n[[hooks.Stop.hooks]]\ntype = "command"\ncommand = "mine"\n'
    (codex / "config.toml").write_text(original)
    install.setup("codex")
    import tomllib
    cfg = tomllib.loads((codex / "config.toml").read_text())
    assert len(cfg["hooks"]["PreToolUse"]) == 1
    assert [h["command"] for g in cfg["hooks"]["Stop"] for h in g["hooks"]][0] == "mine"
    install.setup("codex")  # idempotent
    assert (codex / "config.toml").read_text().count(install.BLOCK_BEGIN) == 1
    install.setup("codex", remove=True)
    assert (codex / "config.toml").read_text() == original
    assert list(codex.glob("config.toml.bak-oops-*"))


def test_claude_setup_keeps_your_hooks_and_remove_restores(homes):
    _, claude = homes
    mine = {"model": "x", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]}}
    (claude / "settings.json").write_text(json.dumps(mine, indent=2) + "\n")
    install.setup("claude")
    data = json.loads((claude / "settings.json").read_text())
    pre = data["hooks"]["PreToolUse"]
    assert pre[0]["hooks"][0]["command"] == "mine" and install.is_ours(pre[1]["hooks"][0]["command"])
    assert pre[1]["matcher"] == install.CLAUDE_MATCHER
    install.setup("claude", remove=True)
    assert json.loads((claude / "settings.json").read_text()) == mine


def test_broken_settings_are_left_alone(homes):
    _, claude = homes
    (claude / "settings.json").write_text("{not json")
    with pytest.raises(install.SetupError):
        install.setup("claude")
    assert (claude / "settings.json").read_text() == "{not json"


def test_printed_hooks_for_manual_setup(homes):
    assert "[[hooks.PreToolUse]]" in install.printed("codex")
    assert '"PostToolUse"' in install.printed("claude")


def test_file_paths_are_relative_to_where_you_are(project, agent, monkeypatch):
    agent.prompt("x")
    agent.tool(lambda: ((project / "src" / "app.py").write_text("x\n"), (project / "README.md").write_text("y\n")))
    agent.stop()
    monkeypatch.chdir(project / "src")
    assert cli.main(["undo", "--file", "app.py", "-y"]) == 0
    assert (project / "src" / "app.py").read_text() == "import utils\n"
    assert (project / "README.md").read_text() == "y\n"


def test_store_errors_are_a_message_not_a_traceback(project, agent, monkeypatch, capsys):
    from oops_agent.store import StoreError
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("y\n"))
    monkeypatch.chdir(project)
    def boom(*a, **k):
        raise StoreError("git cat-file failed: bad file")
    monkeypatch.setattr(undo, "apply", boom)
    assert cli.main(["-y"]) == 2
    assert "oops: git cat-file failed" in capsys.readouterr().err


def test_claude_remove_restores_byte_for_byte(homes):
    _, claude = homes
    original = '{\n    "model": "caf\\u00e9",\n    "hooks": {\n        "Stop": []\n    }\n}'
    (claude / "settings.json").write_text(original)
    install.setup("claude")
    install.setup("claude", remove=True)
    assert (claude / "settings.json").read_text() == original


def test_claude_remove_after_your_own_edits_keeps_them_and_your_shared_group(homes):
    _, claude = homes
    (claude / "settings.json").write_text('{\n  "hooks": {\n    "Stop": []\n  }\n}\n')
    install.setup("claude")
    data = json.loads((claude / "settings.json").read_text())
    data["hooks"]["PreToolUse"][0]["hooks"].append({"type": "command", "command": "mine"})
    data["theme"] = "dark"
    (claude / "settings.json").write_text(json.dumps(data, indent=2) + "\n")
    install.setup("claude", remove=True)
    after = json.loads((claude / "settings.json").read_text())
    assert after["theme"] == "dark" and after["hooks"]["Stop"] == []
    assert [h["command"] for h in after["hooks"]["PreToolUse"][0]["hooks"]] == ["mine"]
    assert not install.is_ours((claude / "settings.json").read_text())


@pytest.mark.skipif(sys.version_info < (3, 11), reason="TOML validation needs tomllib")
def test_codex_remove_of_a_file_oops_created_deletes_it(homes):
    codex, _ = homes
    install.setup("codex")
    install.setup("codex", remove=True)
    assert not (codex / "config.toml").exists()


@pytest.mark.skipif(sys.version_info < (3, 11), reason="TOML validation needs tomllib")
def test_codex_remove_keeps_a_missing_final_newline(homes):
    codex, _ = homes
    (codex / "config.toml").write_text('model = "x"')
    install.setup("codex")
    install.setup("codex", remove=True)
    assert (codex / "config.toml").read_text() == 'model = "x"'


@pytest.mark.skipif(sys.platform == "win32", reason="Windows guards files with ACLs, not mode bits")
def test_the_saved_config_copies_are_private(tmp_path, monkeypatch):
    monkeypatch.setenv("OOPS_HOME", str(tmp_path / "home"))
    install._save_state({"x": {"before": "token = abc", "after": "0"}})
    f = install._state_file()
    assert f.stat().st_mode & 0o077 == 0 and f.parent.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("script", ["/home/me/.local/bin/oops", "C:\\Users\\me\\pipx\\venvs\\oops-agent\\Scripts\\oops.exe"])
def test_status_sees_hooks_that_start_the_installed_script(homes, monkeypatch, script):
    # pipx and uv installs start oops through its script, which the configs store with escaped quotes
    monkeypatch.setattr(install, "launcher", lambda: [script])
    assert not any(install.installed().values())
    install.setup("claude")
    assert install.installed()["claude"]
    if sys.version_info >= (3, 11):
        install.setup("codex")
        assert install.installed()["codex"] and install.installed()["claude"]
        install.setup("codex")  # setting up again replaces its own block, it doesn't refuse or duplicate
        codex, _ = homes
        assert (codex / "config.toml").read_text().count(install.BLOCK_BEGIN) == 1
    install.setup("claude", remove=True)
    assert not install.installed()["claude"]


def test_setup_with_no_agent_connects_every_agent_found(homes, monkeypatch, capsys):
    from oops_agent.cli import main
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    codex, claude = homes
    if sys.version_info < (3, 11):
        codex.rmdir()  # editing config.toml needs tomllib; on 3.10 only Claude is set up here
    assert main(["setup"]) == 0
    out = capsys.readouterr().out
    assert "New Claude Code sessions use it" in out
    assert install.installed()["claude"]
    assert install.installed()["codex"] == (sys.version_info >= (3, 11))
    assert main(["setup", "--remove"]) == 0
    assert not any(install.installed().values())


def test_setup_with_no_agent_and_none_installed_says_so(tmp_path, monkeypatch, capsys):
    from oops_agent.cli import main
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "no-claude"))
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    assert main(["setup"]) == 1
    assert "found no supported agent" in capsys.readouterr().err


def test_nothing_recorded_yet_says_start_a_session_once_hooks_are_in(project, monkeypatch, capsys):
    from oops_agent.cli import main
    monkeypatch.chdir(project)
    monkeypatch.setattr(install, "installed", lambda: {"codex": False, "claude": True})
    with pytest.raises(SystemExit) as e:
        main(["list"])
    assert "Start a new Codex or Claude Code session here" in str(e.value)
    monkeypatch.setattr(install, "installed", lambda: {"codex": False, "claude": False})
    with pytest.raises(SystemExit) as e:
        main(["list"])
    assert "Run `oops setup` first" in str(e.value)


def test_redo_says_your_undo_made_the_change(project, agent, monkeypatch, capsys):
    from oops_agent.cli import main
    monkeypatch.chdir(project)
    agent.prompt("add a file")
    agent.tool(lambda: (project / "new.txt").write_text("x\n"))
    agent.stop()
    assert main(["undo", "-y"]) == 0
    assert "(created by the agent)" in capsys.readouterr().out
    assert main(["redo", "-y"]) == 0
    assert "(deleted by your undo)" in capsys.readouterr().out
    assert (project / "new.txt").exists()


def test_dry_run_shows_the_plan_and_changes_nothing(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").unlink())
    agent.stop()
    r = oops(["undo", "--dry-run"], project, input="")
    assert r.returncode == 0, r.stderr
    assert "restore  README.md" in r.stdout and "Dry run: nothing was changed." in r.stdout
    assert not (project / "README.md").exists()


def test_the_plan_shows_merged_files_with_their_hunks(project, agent, monkeypatch, capsys):
    f = project / "notes.txt"
    lines = ["line %d\n" % i for i in range(1, 13)]
    f.write_text("".join(lines))
    agent.prompt("edit notes")
    agent.tool(lambda: f.write_text("".join(["agent\n", *lines[1:]])))
    agent.stop()
    f.write_text("".join(["agent\n", *lines[1:-1], "mine\n"]))
    monkeypatch.chdir(project)
    assert cli.main(["--dry-run"]) == 0
    assert "merge    notes.txt  (undid 1 agent hunk; your edits stay)" in capsys.readouterr().out
    assert cli.main(["-y"]) == 0
    out = capsys.readouterr().out
    assert "0 restored, 1 merged, 0 removed" in out
    assert f.read_text() == "".join([*lines[:-1], "mine\n"])


def test_a_file_edited_while_you_confirm_is_kept_and_reported(project, agent, monkeypatch, capsys):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("agent\n"))
    agent.stop()
    monkeypatch.chdir(project)

    def you_type_then_confirm(question, yes):
        (project / "README.md").write_text("typed meanwhile\n")
        return True
    monkeypatch.setattr(cli, "confirm", you_type_then_confirm)
    assert cli.main([]) == 1
    assert "kept README.md (changed after the plan was shown; left as it is)" in capsys.readouterr().out
    assert (project / "README.md").read_text() == "typed meanwhile\n"


# ------------------------------------------------------------------------------ /oops in the chat


def test_slash_command_is_opt_in_and_remove_takes_it_out(homes):
    _, claude = homes
    command = claude / "commands" / "oops.md"
    install.setup("claude")
    assert not command.exists()
    messages = install.setup("claude", slash_command=True)
    text = command.read_text()
    assert text.startswith("---\ndescription: ") and "\ndisable-model-invocation: true\n---\n" in text
    assert "undo --dry-run $ARGUMENTS`" in text and "undo N -y`" in text
    assert any("/oops" in m for m in messages) and install.command_installed()
    install.setup("claude", slash_command=True)  # idempotent
    install.setup("claude", remove=True)
    assert not command.exists() and not install.command_installed()
    assert not (claude / "settings.json").exists()  # oops had created it


def test_slash_command_never_replaces_your_own_oops_command(homes):
    _, claude = homes
    command = claude / "commands" / "oops.md"
    command.parent.mkdir()
    command.write_text("my own /oops\n")
    messages = install.setup("claude", slash_command=True)
    assert command.read_text() == "my own /oops\n" and any("left it alone" in m for m in messages)
    install.setup("claude", remove=True)
    assert command.read_text() == "my own /oops\n"


def test_slash_command_you_edited_is_removed_with_a_backup(homes):
    _, claude = homes
    command = claude / "commands" / "oops.md"
    install.setup("claude", slash_command=True)
    command.write_text(command.read_text() + "\nAlways answer in French.\n")
    install.setup("claude", remove=True)
    assert not command.exists()
    assert "French" in next(command.parent.glob("oops.md.bak-oops-*")).read_text()


@pytest.mark.skipif(sys.version_info < (3, 11), reason="TOML validation needs tomllib")
def test_codex_gets_no_slash_command(homes):
    codex, _ = homes
    messages = install.setup("codex", slash_command=True)
    assert any("No /oops command for Codex" in m for m in messages)
    assert not (codex / "prompts").exists()


def test_setup_slash_command_from_the_cli(homes, monkeypatch, capsys):
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    codex, claude = homes
    codex.rmdir()
    assert cli.main(["setup", "--slash-command"]) == 0
    assert (claude / "commands" / "oops.md").exists()
    assert cli.main(["status"]) == 0
    assert "/oops command installed" in capsys.readouterr().out
    assert cli.main(["setup", "--remove"]) == 0
    assert not (claude / "commands" / "oops.md").exists()


def test_status_warns_about_versions_lost_before_the_copy(project):
    a = Agent(project)
    a.start()
    (project / "README.md").write_text("changed since\n")
    sha = run(["git", "rev-parse", "HEAD:README.md"], project).stdout.strip()
    (project / ".git" / "objects" / sha[:2] / sha[2:]).unlink()
    Store(project).maintain()
    out = oops(["status"], project).stdout
    assert "README.md" in out and "can't restore" in out
