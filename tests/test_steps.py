import pytest

from oops_agent import cli, undo
from oops_agent.store import Store, project_root


def three_steps(project, agent):
    agent.prompt("refactor the app")
    agent.tool(lambda: (project / "src" / "app.py").write_text("import utils  # step 1\n"), name="Edit")
    agent.tool(lambda: (project / "src" / "utils" / "u0.py").unlink(), name="Bash")
    agent.tool(lambda: None, name="Bash")  # a read-only call: still a step, changes nothing
    agent.tool(lambda: (project / "new.txt").write_text("made in step 4\n"), name="Write")
    agent.stop()
    store = Store(project_root(str(project)))
    return store, [t for t in undo.turns(store) if t.agent != undo.OOPS][-1]


def test_steps_are_the_turns_tool_calls_in_order(project, agent):
    store, turn = three_steps(project, agent)
    st = undo.steps(turn)
    assert [s.step for s in st] == [1, 2, 3, 4]
    assert [undo.step_tool(s) for s in st] == ["Edit", "Bash", "Bash", "Write"]
    assert [sorted(undo.changes(store, s)) for s in st] == [["src/app.py"], ["src/utils/u0.py"], [], ["new.txt"]]
    assert all(s.number == turn.number and s.prompt == "refactor the app" for s in st)


def test_undo_one_step_leaves_the_others_and_redo_brings_it_back(project, agent, monkeypatch, capsys):
    store, turn = three_steps(project, agent)
    monkeypatch.chdir(project)
    assert cli.main(["undo", str(turn.number), "--step", "2", "-y"]) == 0
    out = capsys.readouterr().out
    assert "step 2 (Bash)" in out and "restore  src/utils/u0.py" in out
    assert (project / "src" / "utils" / "u0.py").exists()
    assert (project / "src" / "app.py").read_text() == "import utils  # step 1\n"
    assert (project / "new.txt").exists()

    all_turns = undo.turns(store)
    assert turn.number not in undo.undone_turns(all_turns)  # one step is not the whole turn
    assert all_turns[-1].records[0]["undoes_step"] == 2
    assert cli.main(["list", "--all"]) == 0
    assert "undo of turn %d step 2" % turn.number in capsys.readouterr().out

    assert cli.main(["redo", "-y"]) == 0
    assert not (project / "src" / "utils" / "u0.py").exists()


def test_a_step_whose_file_a_later_step_changed_is_kept(project, agent, monkeypatch, capsys):
    agent.prompt("two edits")
    agent.tool(lambda: (project / "src" / "app.py").write_text("first\n"), name="Edit")
    agent.tool(lambda: (project / "src" / "app.py").write_text("second\n"), name="Edit")
    agent.stop()
    monkeypatch.chdir(project)
    assert cli.main(["undo", "--step", "1", "-y"]) == 1
    out = capsys.readouterr().out
    assert "keep" in out and "changed since this turn" in out and "Every file this step changed" in out
    assert (project / "src" / "app.py").read_text() == "second\n"
    # the last step is still exactly as it left the file, so it can be taken back
    assert cli.main(["undo", "--step", "2", "-y"]) == 0
    assert (project / "src" / "app.py").read_text() == "first\n"


def test_a_step_never_overwrites_your_edit(project, agent, monkeypatch):
    store, turn = three_steps(project, agent)
    (project / "new.txt").write_text("I edited this\n")
    monkeypatch.chdir(project)
    assert cli.main(["undo", "--step", "4", "-y"]) == 1
    assert (project / "new.txt").read_text() == "I edited this\n"


def test_after_undoing_a_step_plain_oops_finishes_the_turn(project, agent, monkeypatch):
    store, turn = three_steps(project, agent)
    monkeypatch.chdir(project)
    assert cli.main(["undo", "--step", "2", "-y"]) == 0
    assert cli.main(["-y"]) == 0
    assert (project / "src" / "app.py").read_text() == "import utils\n"
    assert not (project / "new.txt").exists()
    assert turn.number in undo.undone_turns(undo.turns(store))


def test_diff_lists_the_steps_and_shows_one(project, agent, monkeypatch, capsys):
    store, turn = three_steps(project, agent)
    monkeypatch.chdir(project)
    assert cli.main(["diff", str(turn.number)]) == 0
    out = capsys.readouterr().out
    assert "step 1  Edit         src/app.py" in out
    assert "step 2  Bash         src/utils/u0.py" in out
    assert "step 4  Write        new.txt" in out
    assert "step 3" not in out and "1 other tool call changed no files" in out
    assert cli.main(["diff", str(turn.number), "--step", "4"]) == 0
    out = capsys.readouterr().out
    assert "+made in step 4" in out and "src/app.py" not in out


def test_a_step_that_does_not_exist_is_an_error(project, agent, monkeypatch):
    store, turn = three_steps(project, agent)
    monkeypatch.chdir(project)
    with pytest.raises(SystemExit) as e:
        cli.main(["undo", "--step", "9", "-y"])
    assert "has 4 steps" in str(e.value)
