import json

import pytest

from oops_agent import blame, cli
from oops_agent.store import Store, project_root


def history(project, agent):
    readme = project / "README.md"
    agent.prompt("add a usage section")
    agent.tool(lambda: readme.write_text("# demo\n\n## Usage\nrun it\n"), name="Edit")
    agent.stop()
    readme.write_text(readme.read_text() + "my own note\n")  # between turns: yours
    agent.prompt("rename the project")
    agent.tool(lambda: None, name="Bash")
    agent.tool(lambda: readme.write_text(readme.read_text().replace("# demo", "# demo2")), name="Edit")
    agent.stop()
    return Store(project_root(str(project)))


def test_each_line_gets_the_turn_and_step_that_last_wrote_it(project, agent):
    store = history(project, agent)
    rows = blame.blame(store, "README.md", (project / "README.md").read_bytes())
    got = [(line.decode(), o.kind, o.turn, o.step, o.agent) for line, o in rows]
    t1, t2 = rows[2][1].turn, rows[0][1].turn
    assert t2 > t1 > 0
    assert got == [
        ("# demo2\n", "agent", t2, 2, "codex"),
        ("\n", "agent", t1, 1, "codex"),
        ("## Usage\n", "agent", t1, 1, "codex"),
        ("run it\n", "agent", t1, 1, "codex"),
        ("my own note\n", "you", 0, 0, ""),
    ]
    assert rows[2][1].prompt == "add a usage section"


def test_lines_from_before_oops_and_not_yet_snapshotted(project, agent):
    store = history(project, agent)
    (project / "src" / "app.py").write_text("import utils\nprint('mine, unsaved')\n")
    rows = blame.blame(store, "src/app.py", (project / "src" / "app.py").read_bytes())
    assert [o.kind for _, o in rows] == ["before", "unsaved"]


def test_cli_output_and_json(project, agent, monkeypatch, capsys):
    history(project, agent)
    monkeypatch.chdir(project / "src")
    assert cli.main(["blame", "../README.md"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("#") and "codex" in out[0] and '"rename the project"' in out[0] and out[0].endswith("1) # demo2")
    assert "(you)" in out[4] and out[4].endswith("5) my own note")
    assert cli.main(["blame", "app.py", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["path"] == "src/app.py" and data["lines"] == [{"line": 1, "text": "import utils", "source": "before"}]


def test_an_undo_is_named_as_the_change_that_brought_lines_back(project, agent, monkeypatch, capsys):
    agent.prompt("delete the readme")
    agent.tool(lambda: (project / "README.md").unlink())
    agent.stop()
    monkeypatch.chdir(project)
    assert cli.main(["-y"]) == 0
    capsys.readouterr()
    assert cli.main(["blame", "README.md", "--json"]) == 0
    (line,) = json.loads(capsys.readouterr().out)["lines"]
    assert line["source"] == "agent" and line["agent"] == "oops"


@pytest.mark.parametrize("name, message", [("debug.log", "no snapshot has"), ("src", "not a folder"),
                                           ("gone.txt", "does not exist"), (".env", "secret")])
def test_files_oops_cannot_blame_say_why(project, agent, monkeypatch, name, message):
    (project / "debug.log").write_text("ignored\n")
    (project / ".env").write_text("TOKEN=x\n")
    agent.prompt("x")
    agent.tool(lambda: None)
    agent.stop()
    monkeypatch.chdir(project)
    with pytest.raises(SystemExit) as e:
        cli.main(["blame", name])
    assert message in str(e.value)
