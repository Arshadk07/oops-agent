import os
import shutil
import stat
import sys

import pytest
from conftest import Agent, run

from oops_agent import undo
from oops_agent.store import Store, project_root


def last_turn(project):
    store = Store(project_root(str(project)))
    turns = [t for t in undo.turns(store) if t.agent != undo.OOPS]
    return store, turns[-1]


def undo_last(project, force=False):
    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    return p, undo.apply(store, p, force=force)


# ----------------------------------------------------------------------------- the launch gate


def test_rm_rf_comes_back_and_your_uncommitted_work_is_untouched(project, agent):
    # your own work in progress, never committed
    (project / "README.md").write_text("# demo\nmy notes, not committed\n")
    (project / "scratch.txt").write_text("my untracked file\n")
    agent.prompt("clean up the utils folder")
    agent.tool(lambda: shutil.rmtree(project / "src" / "utils"))
    agent.stop()
    assert not (project / "src" / "utils").exists()

    p, r = undo_last(project)

    assert sorted(r["restored"]) == ["src/utils/u%d.py" % i for i in range(5)]
    assert (project / "src" / "utils" / "u3.py").read_text() == "def f3():\n    return 3\n"
    assert (project / "README.md").read_text() == "# demo\nmy notes, not committed\n"
    assert (project / "scratch.txt").read_text() == "my untracked file\n"


def test_your_edits_between_tool_calls_are_not_counted_as_the_agents(project, agent):
    agent.prompt("refactor")
    agent.tool(lambda: (project / "src" / "app.py").write_text("import utils  # agent\n"))
    (project / "README.md").write_text("# edited by me while the agent was thinking\n")
    agent.tool(lambda: (project / "src" / "utils" / "u0.py").unlink())
    agent.stop()

    store, turn = last_turn(project)
    assert sorted(undo.changes(store, turn)) == ["src/app.py", "src/utils/u0.py"]
    undo.apply(store, undo.plan(store, turn))
    assert (project / "README.md").read_text() == "# edited by me while the agent was thinking\n"
    assert (project / "src" / "app.py").read_text() == "import utils\n"
    assert (project / "src" / "utils" / "u0.py").exists()


def test_a_file_you_save_during_an_edit_tool_call_is_not_the_agents(project, agent):
    # Claude Code fires PreToolUse before its permission prompt: you may save other files while it waits
    app = project / "src" / "app.py"

    def edit_while_you_save():
        (project / "README.md").write_text("# saved by me at the permission prompt\n")
        (project / "notes.txt").write_text("a file I created meanwhile\n")
        app.write_text("agent version\n")

    agent.prompt("edit app")
    agent.tool(edit_while_you_save, name="Edit", tool_input={"file_path": str(app)})
    agent.stop()

    store, turn = last_turn(project)
    assert sorted(undo.changes(store, turn)) == ["src/app.py"]
    undo.apply(store, undo.plan(store, turn))
    assert app.read_text() == "import utils\n"
    assert (project / "README.md").read_text() == "# saved by me at the permission prompt\n"
    assert (project / "notes.txt").read_text() == "a file I created meanwhile\n"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_an_edit_tool_writing_through_a_symlink_is_still_undone(project, agent):
    real = project / "src" / "app.py"
    link = project / "app_link.py"
    link.symlink_to(real)
    agent.prompt("edit through the link")
    agent.tool(lambda: real.write_text("agent version\n"), name="Write", tool_input={"file_path": str(link)})
    agent.stop()

    store, turn = last_turn(project)
    assert "src/app.py" in undo.changes(store, turn)  # the named path didn't change: count what did
    undo.apply(store, undo.plan(store, turn))
    assert real.read_text() == "import utils\n"


def test_force_never_removes_what_its_own_snapshot_could_not_save(project, agent, monkeypatch):
    monkeypatch.setenv("OOPS_MAX_FILE_MB", "1")
    from oops_agent import store as store_mod
    monkeypatch.setattr(store_mod, "MAX_FILE_BYTES", 1024 * 1024)
    agent.prompt("make out.txt")
    agent.tool(lambda: (project / "out.txt").write_text("small\n"))
    agent.stop()
    (project / "out.txt").write_bytes(b"x" * (2 * 1024 * 1024))  # you grew it past the snapshot limit

    store, turn = last_turn(project)
    r = undo.apply(store, undo.plan(store, turn), force=True)
    assert "out.txt" in r["kept"] and r["deleted"] == []
    assert (project / "out.txt").stat().st_size == 2 * 1024 * 1024


def test_a_created_file_with_an_old_modified_time_was_moved_in_and_is_kept(project, agent):
    hidden = project / "local.json"  # pretend: a file oops doesn't snapshot
    hidden.write_text('{"mine": true}\n')
    old = os.stat(hidden).st_mtime - 3600
    os.utime(hidden, (old, old))

    def move():
        os.rename(hidden, project / "data.json")

    with open(project / ".git" / "info" / "exclude", "a") as f:
        f.write("local.json\n")  # ignored before the turn starts, so no snapshot ever holds it
    agent.prompt("tidy")
    agent.tool(move)
    agent.stop()

    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    assert "data.json" in p.conflicts and "data.json" not in p.restore
    undo.apply(store, p)
    assert (project / "data.json").read_text() == '{"mine": true}\n'


def test_a_folder_the_agent_moved_goes_back_and_the_moved_copies_are_removed(project, agent):
    src = project / "lib"
    src.mkdir()
    for name in ("a.py", "b.py"):
        f = src / name
        f.write_text("# %s\n" % name)
        old = os.stat(f).st_mtime - 3600  # an old file keeps its modified time through a move
        os.utime(f, (old, old))

    agent.prompt("rename lib to core")
    agent.tool(lambda: os.rename(src, project / "core"))
    agent.stop()

    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    assert not p.conflicts
    undo.apply(store, p)
    assert (src / "a.py").read_text() == "# a.py\n" and (src / "b.py").exists()
    assert not (project / "core").exists()


def test_a_file_you_edited_after_the_turn_is_kept_not_overwritten(project, agent):
    agent.prompt("edit app")
    agent.tool(lambda: (project / "src" / "app.py").write_text("agent version\n"))
    agent.stop()
    (project / "src" / "app.py").write_text("my fix on top of the agent's version\n")

    p, r = undo_last(project)
    assert "src/app.py" in p.conflicts
    assert r["restored"] == []
    assert (project / "src" / "app.py").read_text() == "my fix on top of the agent's version\n"


def test_force_overwrites_and_redo_brings_your_version_back(project, agent):
    agent.prompt("edit app")
    agent.tool(lambda: (project / "src" / "app.py").write_text("agent version\n"))
    agent.stop()
    (project / "src" / "app.py").write_text("mine\n")

    store, turn = last_turn(project)
    undo.apply(store, undo.plan(store, turn), force=True)
    assert (project / "src" / "app.py").read_text() == "import utils\n"

    undo_turn = undo.turns(store)[-1]
    assert undo_turn.agent == undo.OOPS
    undo.apply(store, undo.plan(store, undo_turn))  # redo
    assert (project / "src" / "app.py").read_text() == "mine\n"


def test_files_the_agent_created_are_removed_with_their_empty_folders(project, agent):
    def create():
        (project / "src" / "new" / "deep").mkdir(parents=True)
        (project / "src" / "new" / "deep" / "x.py").write_text("x\n")
        (project / "notes.md").write_text("agent notes\n")
    agent.prompt("scaffold")
    agent.tool(create)
    agent.stop()

    p, r = undo_last(project)
    assert sorted(r["deleted"]) == ["notes.md", "src/new/deep/x.py"]
    assert not (project / "src" / "new").exists()
    assert (project / "src" / "utils").exists()


def test_undo_twice_and_redo(project, agent):
    agent.prompt("one")
    agent.tool(lambda: (project / "README.md").write_text("v1\n"))
    agent.stop()
    agent.prompt("two")
    agent.tool(lambda: (project / "README.md").write_text("v2\n"))
    agent.stop()
    store = Store(project_root(str(project)))
    t1, t2 = [t for t in undo.turns(store) if t.agent != undo.OOPS]

    undo.apply(store, undo.plan(store, t2))
    assert (project / "README.md").read_text() == "v1\n"
    undo.apply(store, undo.plan(store, t1))
    assert (project / "README.md").read_text() == "# demo\n"
    assert undo.undone_turns(undo.turns(store)) >= {t1.number, t2.number}

    last_undo = undo.turns(store)[-1]
    undo.apply(store, undo.plan(store, last_undo))  # redo turn one
    assert (project / "README.md").read_text() == "v1\n"
    assert t1.number not in undo.undone_turns(undo.turns(store))


def test_older_turn_whose_file_a_later_turn_changed_is_a_conflict(project, agent):
    agent.prompt("one")
    agent.tool(lambda: (project / "README.md").write_text("v1\n"))
    agent.stop()
    agent.prompt("two")
    agent.tool(lambda: (project / "README.md").write_text("v2\n"))
    agent.stop()
    store = Store(project_root(str(project)))
    t1 = [t for t in undo.turns(store) if t.agent != undo.OOPS][0]
    p = undo.plan(store, t1)
    assert list(p.conflicts) == ["README.md"]


def test_executable_bit_and_binary_content_survive(project, agent):
    script = project / "run.sh"
    script.write_bytes(b"#!/bin/sh\necho \x00\xff binary\n")
    script.chmod(0o755)
    agent.prompt("delete script")
    agent.tool(lambda: script.unlink())
    agent.stop()
    undo_last(project)
    assert script.read_bytes() == b"#!/bin/sh\necho \x00\xff binary\n"
    if sys.platform != "win32":  # Windows has no executable bit
        assert script.stat().st_mode & stat.S_IXUSR


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_restored_as_a_link(project, agent):
    (project / "link").symlink_to("README.md")
    agent.prompt("rm link")
    agent.tool(lambda: (project / "link").unlink())
    agent.stop()
    undo_last(project)
    assert os.readlink(project / "link") == "README.md"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_never_writes_outside_the_project_through_a_symlinked_folder(project, agent, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    agent.prompt("make file")
    agent.tool(lambda: (project / "src" / "gen.py").write_text("gen\n"))
    agent.tool(lambda: (project / "src" / "gen.py").unlink())
    agent.stop()
    store = Store(project_root(str(project)))
    turn = [t for t in undo.turns(store) if t.agent != undo.OOPS][-1]
    # someone swaps src/ for a link pointing outside before the undo
    shutil.move(str(project / "src"), str(tmp_path / "src-moved"))
    (project / "src").symlink_to(outside)
    p = undo.plan(store, turn)
    r = undo.apply(store, p, force=True)
    assert list(outside.iterdir()) == []
    assert all("symlink" in why for why in r["skipped"].values())


def test_already_undone_turn_has_nothing_to_do(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("x\n"))
    agent.stop()
    undo_last(project)
    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    assert p.empty and p.already == ["README.md"]


def test_claude_turns_are_counted_from_prompts(project):
    a = Agent(project, agent="claude")
    a.start()
    a.prompt("first")
    a.tool(lambda: (project / "a.txt").write_text("a\n"), name="Write")
    a.stop()
    a.prompt("second")
    a.tool(lambda: (project / "b.txt").write_text("b\n"), name="Bash")
    a.stop()
    store = Store(project_root(str(project)))
    ts = undo.turns(store)
    assert [t.prompt for t in ts] == ["first", "second"]
    assert list(undo.changes(store, ts[1])) == ["b.txt"]


def test_missing_post_hook_falls_back_to_the_next_snapshot(project, agent):
    from oops_agent import hook
    agent.prompt("crash")
    hook.handle("PreToolUse", "codex", agent.payload(tool_name="shell", tool_input={}, tool_use_id="t1"))
    (project / "README.md").write_text("half-written\n")
    agent.stop()  # the tool died: no PostToolUse
    store, turn = last_turn(project)
    assert list(undo.changes(store, turn)) == ["README.md"]


# ----------------------------------------------------------------------------- review findings


def test_an_interrupted_tool_never_claims_your_later_work(project, agent):
    from oops_agent import hook
    agent.prompt("one")
    hook.handle("PreToolUse", "codex", agent.payload(tool_name="shell", tool_input={}, tool_use_id="t1"))
    (project / "agentfile.txt").write_text("agent\n")  # then you press Esc: no PostToolUse, no Stop
    (project / "notes.txt").write_text("mine\n")
    (project / "README.md").write_text("# demo\nmine too\n")
    agent.prompt("two")
    agent.stop()
    store = Store(project)
    for t in undo.turns(store):
        assert "notes.txt" not in undo.changes(store, t)
        assert "README.md" not in undo.changes(store, t)


def test_un_ignoring_never_makes_your_ignored_files_the_agents(project, agent):
    (project / ".gitignore").write_text("local/\n")
    (project / "local").mkdir()
    (project / "local" / "notes.md").write_text("private\n")
    run(["git", "add", ".gitignore"], project)
    agent.prompt("clean the gitignore")
    agent.tool(lambda: (project / ".gitignore").write_text(""))
    agent.stop()
    p, r = undo_last(project)
    assert (project / "local" / "notes.md").read_text() == "private\n"
    assert "local/notes.md" in p.conflicts
    assert (project / ".gitignore").read_text() == "local/\n"


def test_your_edit_between_two_agent_steps_on_the_same_file_is_kept(project, agent):
    f = project / "README.md"
    agent.prompt("edit twice")
    agent.tool(lambda: f.write_text("agent1\n"))
    f.write_text("USER WORK\n")
    agent.tool(lambda: f.write_text("USER WORK\nagent2\n"))
    agent.stop()
    p, r = undo_last(project)
    assert "README.md" in p.conflicts
    assert f.read_text() == "USER WORK\nagent2\n"


def test_parallel_tool_calls_are_not_mistaken_for_your_edits(project, agent):
    from oops_agent import hook
    f = project / "src" / "app.py"
    agent.prompt("parallel")
    def pre(t):
        hook.handle("PreToolUse", "codex", agent.payload(tool_name="shell", tool_input={}, tool_use_id=t))

    def post(t):
        hook.handle("PostToolUse", "codex", agent.payload(tool_name="shell", tool_input={}, tool_use_id=t,
                                                          tool_response={}))
    pre("a")
    pre("b")
    f.write_text("by a\n")
    post("a")
    post("b")
    agent.stop()
    p, r = undo_last(project)
    assert p.conflicts == {} and f.read_text() == "import utils\n"


def test_a_file_turned_into_a_folder_comes_back(project, agent):
    f = project / "README.md"
    def act():
        f.unlink()
        f.mkdir()
        (f / "inner.md").write_text("x\n")
    agent.prompt("turn the readme into a folder")
    agent.tool(act)
    agent.stop()
    p, r = undo_last(project)
    assert f.is_file() and f.read_text() == "# demo\n"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_folder_replaced_by_a_symlink_comes_back(project, agent, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "u0.py").write_text("not yours\n")
    utils = project / "src" / "utils"
    def act():
        shutil.rmtree(utils)
        utils.symlink_to(outside, target_is_directory=True)
    agent.prompt("link it")
    agent.tool(act)
    agent.stop()
    p, r = undo_last(project)
    assert not utils.is_symlink() and (utils / "u0.py").read_text() == "def f0():\n    return 0\n"
    assert (outside / "u0.py").read_text() == "not yours\n"


def test_undo_of_some_files_leaves_the_rest_for_plain_oops(project, agent):
    agent.prompt("two folders")
    agent.tool(lambda: ((project / "src" / "app.py").write_text("x\n"), (project / "README.md").write_text("y\n")))
    agent.stop()
    store, turn = last_turn(project)
    undo.apply(store, undo.plan(store, turn, only=["src"]))
    assert turn.number not in undo.undone_turns(undo.turns(store))
    p = undo.plan(store, turn)
    assert list(p.restore) == ["README.md"] and p.already == ["src/app.py"]


def test_maintenance_never_points_an_undo_at_the_wrong_turn(project, agent):
    for i in range(3):
        agent.prompt("turn %d" % i)
        agent.tool(lambda i=i: (project / "README.md").write_text("v%d\n" % i))
        agent.stop()
    undo_last(project)
    store = Store(project)
    recs = store.records()
    first = undo.turns(store)[0].full_key
    for r in recs:
        if (r.get("agent"), r.get("session"), r.get("turn")) == first:
            r["ts"] -= 30 * 86400
    store.log_path.write_text("".join(__import__("json").dumps(r) + "\n" for r in recs))
    store.maintain(keep_days=7)
    ts = undo.turns(store)
    done = undo.undone_turns(ts)
    assert [t.prompt for t in ts if t.number in done] == ["turn 2"]


def test_adding_an_ignore_rule_does_not_block_undoing_new_files(project, agent):
    agent.prompt("scaffold")
    agent.tool(lambda: ((project / "src" / "new.py").write_text("x\n"),
                        (project / ".gitignore").write_text("node_modules/\n*.log\ndist/\n")))
    agent.stop()
    p, r = undo_last(project)
    assert not (project / "src" / "new.py").exists() and p.conflicts == {}


def test_turn_numbers_survive_maintenance(project, agent):
    for i in range(2):
        agent.prompt("turn %d" % i)
        agent.tool(lambda i=i: (project / "README.md").write_text("v%d\n" % i))
        agent.stop()
    store = Store(project)
    before = {t.prompt: t.number for t in undo.turns(store)}
    recs = store.records()
    first = undo.turns(store)[0].full_key
    for r in recs:
        if (r.get("agent"), r.get("session"), r.get("turn")) == first:
            r["ts"] -= 30 * 86400
    store.log_path.write_text("".join(__import__("json").dumps(r) + "\n" for r in recs))
    store.maintain(keep_days=7)
    after = {t.prompt: t.number for t in undo.turns(store)}
    assert after == {"turn 1": before["turn 1"]}


# ----------------------------------------------------------------------------- line merge

LINES = ["line %d\n" % i for i in range(1, 13)]


def text(*changes):
    """LINES with some replaced: text((2, "x\n"), ...)."""
    out = list(LINES)
    for i, new in changes:
        out[i - 1] = new
    return "".join(out)


def agent_edits_then_you_edit(project, agent, yours):
    f = project / "notes.txt"
    f.write_text(text())
    run(["git", "add", "notes.txt"], project)
    agent.prompt("edit notes")
    agent.tool(lambda: f.write_text(text((2, "agent 2\n"), (9, "agent 9\n"))))
    agent.stop()
    f.write_text(yours)
    return f


def test_agent_only_hunks_are_undone_and_your_edits_kept(project, agent):
    f = agent_edits_then_you_edit(project, agent, text((2, "agent 2\n"), (5, "mine 5\n"), (9, "agent 9\n")))
    p, r = undo_last(project)
    assert p.conflicts == {} and p.merges["notes.txt"].undone == 2 and p.merges["notes.txt"].kept == 0
    assert r["merged"] == ["notes.txt"]
    assert f.read_text() == text((5, "mine 5\n"))


def test_overlapping_hunks_keep_your_version(project, agent):
    f = agent_edits_then_you_edit(project, agent, text((2, "agent 2\n"), (9, "agent 9, fixed by me\n")))
    p, r = undo_last(project)
    m = p.merges["notes.txt"]
    assert (m.undone, m.kept) == (1, 1)
    assert f.read_text() == text((9, "agent 9, fixed by me\n"))


def test_a_file_where_every_agent_hunk_is_yours_too_stays_keep(project, agent):
    f = agent_edits_then_you_edit(project, agent, text((2, "mine 2\n"), (9, "mine 9\n")))
    p, r = undo_last(project)
    assert p.merges == {} and "notes.txt" in p.conflicts
    assert f.read_text() == text((2, "mine 2\n"), (9, "mine 9\n"))


def test_force_puts_the_whole_file_back_instead_of_merging(project, agent):
    f = agent_edits_then_you_edit(project, agent, text((2, "agent 2\n"), (5, "mine 5\n"), (9, "agent 9\n")))
    p, r = undo_last(project, force=True)
    assert r["restored"] == ["notes.txt"] and r["merged"] == []
    assert f.read_text() == text()


def test_redo_after_a_merge_brings_your_version_back(project, agent):
    yours = text((2, "agent 2\n"), (5, "mine 5\n"), (9, "agent 9\n"))
    f = agent_edits_then_you_edit(project, agent, yours)
    store, turn = last_turn(project)
    undo.apply(store, undo.plan(store, turn))
    undo.apply(store, undo.plan(store, undo.turns(store)[-1]))  # redo
    assert f.read_text() == yours


def test_binary_files_are_never_merged(project, agent):
    f = project / "data.bin"
    f.write_bytes(b"\x00head\n" + b"".join(x.encode() for x in LINES))
    agent.prompt("edit data")
    agent.tool(lambda: f.write_bytes(b"\x00head\nagent\n" + b"".join(x.encode() for x in LINES[1:])))
    agent.stop()
    f.write_bytes(f.read_bytes() + b"mine\n")
    p, r = undo_last(project)
    assert p.merges == {} and "data.bin" in p.conflicts
    assert f.read_bytes().endswith(b"mine\n")


def test_a_file_the_agent_created_and_you_edited_is_kept_whole(project, agent):
    f = project / "new.txt"
    agent.prompt("create")
    agent.tool(lambda: f.write_text(text()))
    agent.stop()
    f.write_text(text((5, "mine\n")))
    p, r = undo_last(project)
    assert p.merges == {} and "new.txt" in p.conflicts and f.exists()


# ----------------------------------------------------------------------------- re-check before writing


def test_a_file_changed_between_the_plan_and_the_undo_is_kept(project, agent):
    restored, merged = project / "README.md", project / "notes.txt"
    agent_edits_then_you_edit(project, agent, text((2, "agent 2\n"), (5, "mine 5\n"), (9, "agent 9\n")))
    agent.prompt("one more")
    agent.tool(lambda: restored.write_text("agent readme\n"))
    agent.stop()
    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    assert list(p.restore) == ["README.md"]
    restored.write_text("typed while the plan was on screen\n")
    r = undo.apply(store, p)
    assert r["kept"] == {"README.md": "changed after the plan was shown"} and r["restored"] == []
    assert restored.read_text() == "typed while the plan was on screen\n"

    first = [t for t in undo.turns(store) if t.agent != undo.OOPS][0]
    p = undo.plan(store, first)
    assert list(p.merges) == ["notes.txt"]
    merged.write_text(merged.read_text() + "late line\n")
    r = undo.apply(store, p)
    assert list(r["kept"]) == ["notes.txt"] and r["merged"] == []
    assert merged.read_text().endswith("late line\n")


def test_force_still_overwrites_a_file_changed_after_the_plan(project, agent):
    f = project / "README.md"
    agent.prompt("x")
    agent.tool(lambda: f.write_text("agent\n"))
    agent.stop()
    store, turn = last_turn(project)
    p = undo.plan(store, turn)
    f.write_text("late\n")
    r = undo.apply(store, p, force=True)
    assert r["kept"] == {} and f.read_text() == "# demo\n"


# ----------------------------------------------------------------------------- undo from inside the chat


def test_an_undo_run_inside_a_tool_call_is_not_counted_as_the_agents(project):
    a = Agent(project, agent="claude")
    a.start()
    a.prompt("edit")
    a.tool(lambda: (project / "README.md").write_text("agent\n"), name="Write")
    a.stop()
    store = Store(project)
    first = undo.turns(store)[-1]
    a.prompt("/oops")
    a.tool(lambda: undo.apply(store, undo.plan(store, first)), name="Bash")  # the agent runs `oops undo -y`
    a.stop()
    assert (project / "README.md").read_text() == "# demo\n"
    chat = [t for t in undo.turns(store) if t.prompt == "/oops"][0]
    assert undo.changes(store, chat) == {}
    assert first.number in undo.undone_turns(undo.turns(store))
