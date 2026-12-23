import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from conftest import Agent, run

from oops_agent import hook, undo
from oops_agent.store import Store, project_root


def tree_files(store, commit):
    r = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit], env={**os.environ, "GIT_DIR": str(store.gitdir)},
                       capture_output=True, text=True, check=True)
    return set(r.stdout.split())


def test_project_git_is_never_touched(project, agent):
    before = run(["git", "status", "--porcelain=v2", "--branch"], project).stdout
    head = run(["git", "rev-parse", "HEAD"], project).stdout
    index = (project / ".git" / "index").read_bytes()
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("changed\n"))
    agent.stop()
    store = Store(project)
    undo.apply(store, undo.plan(store, undo.turns(store)[-1]))
    assert run(["git", "rev-parse", "HEAD"], project).stdout == head
    assert (project / ".git" / "index").read_bytes() == index
    assert run(["git", "status", "--porcelain=v2", "--branch"], project).stdout == before
    assert run(["git", "stash", "list"], project).stdout == ""


def test_store_lives_outside_the_project_and_is_private(project, agent):
    store = Store(project)
    assert project not in store.dir.parents
    if os.name == "posix":
        assert (store.dir.stat().st_mode & 0o777) == 0o700


def test_secrets_ignored_and_big_files_are_not_copied(project, agent, monkeypatch):
    (project / ".env").write_text("API_KEY=sk-live-123\n")
    (project / "id_ed25519").write_text("PRIVATE\n")
    (project / "server.pem").write_text("CERT\n")
    (project / ".env.example").write_text("API_KEY=\n")
    (project / "node_modules").mkdir()
    (project / "node_modules" / "x.js").write_text("x\n")
    (project / "debug.log").write_text("log\n")
    (project / "huge.bin").write_bytes(b"0" * (6 * 1024 * 1024))
    (project / ".envrc").write_text("export TOKEN=x\n")
    (project / "credentials.json").write_text("{}\n")
    (project / "gcp-service-account.json").write_text("{}\n")
    (project / "infra").mkdir()
    (project / "infra" / "terraform.tfstate").write_text("{}\n")
    (project / "infra" / "prod.tfvars").write_text("x=1\n")
    agent.prompt("x")
    agent.tool(lambda: None)
    store = Store(project)
    files = tree_files(store, store.last()["commit"])
    for secret in (".env", "id_ed25519", "server.pem", "node_modules/x.js", "debug.log", "huge.bin", ".envrc",
                   "credentials.json", "gcp-service-account.json", "infra/terraform.tfstate", "infra/prod.tfvars"):
        assert secret not in files
    assert ".env.example" in files and "README.md" in files


def test_clean_filters_from_the_users_git_config_are_not_applied(project, agent, tmp_path):
    # a global filter (like Git LFS) must not turn file contents into pointers in snapshots
    cfg = os.environ["GIT_CONFIG_GLOBAL"]
    with open(cfg, "a") as f:
        f.write('[filter "fake"]\n\tclean = sed s/secret/POINTER/\n\tsmudge = cat\n\trequired = true\n')
    (project / ".gitattributes").write_text("*.dat filter=fake\n")
    agent.prompt("x")
    agent.tool(lambda: (project / "a.dat").write_text("secret payload\n"))
    agent.tool(lambda: (project / "a.dat").unlink())
    agent.stop()
    store = Store(project)
    turn = undo.turns(store)[-1]
    undo.apply(store, undo.plan(store, turn), force=True)
    # the turn created then deleted a.dat: net change is none, so check the raw blob instead
    blob = subprocess.run(["git", "show", "%s:a.dat" % turn.records[2]["commit"]],
                          env={**os.environ, "GIT_DIR": str(store.gitdir)}, capture_output=True, text=True).stdout
    assert blob == "secret payload\n"


def test_not_a_git_project_is_skipped(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert hook.handle("PreToolUse", "codex", {"cwd": str(d), "session_id": "s", "tool_name": "x"}) is None


def test_hook_never_fails_or_prints(project, capsys):
    assert hook.run("PreToolUse", "codex", io.StringIO("not json")) == 0
    assert hook.run("Nonsense", "codex", io.StringIO("{}")) == 0
    assert hook.run("PreToolUse", "codex", io.StringIO(json.dumps({"cwd": "/does/not/exist"}))) == 0
    assert capsys.readouterr().out == ""


def test_remote_or_review_only_tool_calls_are_skipped(project, agent):
    p = agent.payload(tool_name="apply_patch", tool_use_id="t", tool_target_is_remote=True)
    assert hook.handle("PreToolUse", "codex", p) is None
    p = agent.payload(tool_name="apply_patch", tool_use_id="t", review_only=True)
    assert hook.handle("PreToolUse", "codex", p) is None


def test_parallel_hooks_do_not_corrupt_the_store(project, agent):
    agent.prompt("parallel")
    errors = []

    def fire(i):
        try:
            hook.handle("PreToolUse", "codex", agent.payload(tool_name="shell", tool_use_id="p%d" % i))
            (project / ("f%d.txt" % i)).write_text(str(i))
            hook.handle("PostToolUse", "codex", agent.payload(tool_name="shell", tool_use_id="p%d" % i))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=fire, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    agent.stop()
    assert not errors
    store = Store(project)
    ids = [r["id"] for r in store.records()]
    assert ids == sorted(set(ids))
    assert set(undo.changes(store, undo.turns(store)[-1])) == {"f%d.txt" % i for i in range(8)}


def test_first_snapshot_is_seeded_then_made_self_contained(project):
    a = Agent(project)
    a.start()
    store = Store(project)
    assert store.borrowing()
    note = store.maintain()
    assert "self-contained" in note and not store.borrowing()
    a.prompt("x")
    a.tool(lambda: (project / "README.md").unlink())
    a.stop()
    run(["git", "gc", "-q", "--prune=now", "--aggressive"], project)  # the project's own git can't break us now
    undo.apply(store, undo.plan(store, undo.turns(store)[-1]))
    assert (project / "README.md").read_text() == "# demo\n"


def test_maintain_drops_old_snapshots(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("x\n"))
    store = Store(project)
    newest = store.last()
    store.maintain(keep_days=0)
    assert store.records() == [newest]  # the newest is always kept: the store's index points at its objects
    agent.tool(lambda: None)  # and snapshots keep working after maintenance
    assert store.last()["id"] > newest["id"] and store.last()["tree"] == newest["tree"]


def test_root_is_the_repo_top_even_from_a_subfolder(project, agent):
    assert project_root(str(project / "src" / "utils")) == project.resolve()


def test_worktree_project(project, tmp_path):
    wt = tmp_path / "wt"
    run(["git", "worktree", "add", "-q", str(wt)], project)
    a = Agent(wt)
    a.start()
    a.prompt("x")
    a.tool(lambda: (wt / "README.md").unlink())
    a.stop()
    store = Store(wt)
    undo.apply(store, undo.plan(store, undo.turns(store)[-1]))
    assert (wt / "README.md").read_text() == "# demo\n"


# ------------------------------------------------------------------------------ review findings


def test_tracked_secrets_are_dropped_from_the_seeded_index(project):
    (project / ".env").write_text("API_KEY=old\n")
    (project / "server.key").write_text("KEY\n")
    run(["git", "add", "-f", ".env", "server.key"], project)
    run(["git", "commit", "-qm", "oops, secrets"], project)
    a = Agent(project)
    a.start()
    a.prompt("x")
    a.tool(lambda: (project / ".env").write_text("API_KEY=new-secret\n"))
    store = Store(project)
    for r in store.records():
        files = tree_files(store, r["commit"])
        assert ".env" not in files and "server.key" not in files


def test_assume_unchanged_files_are_still_watched(project):
    run(["git", "update-index", "--assume-unchanged", "README.md"], project)
    a = Agent(project)
    a.start()
    a.prompt("x")
    a.tool(lambda: (project / "README.md").write_text("agent\n"))
    a.stop()
    store = Store(project)
    assert list(undo.changes(store, undo.turns(store)[-1])) == ["README.md"]


def test_borrowing_ends_soon_after_the_first_snapshot(project, monkeypatch):
    spawned = []
    monkeypatch.setattr(hook, "_spawn", lambda args: spawned.append(args))
    a = Agent(project)
    a.prompt("first thing this session is a prompt, not a session start")
    assert ["maintain", "--cwd", str(project.resolve())] in spawned
    spawned.clear()
    a.tool(lambda: None)
    assert spawned == []  # not again on every hook


def test_old_snapshots_really_free_their_space(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "big.dat").write_bytes(os.urandom(300_000)))
    agent.tool(lambda: (project / "big.dat").unlink())
    agent.stop()
    store = Store(project)
    newest = store.last()["commit"]
    old = {r["commit"] for r in store.records()} - {newest}
    store.maintain(keep_days=0)
    reachable = run(["git", "--git-dir", str(store.gitdir), "rev-list", "--all", "--objects"], project).stdout
    assert not old & set(reachable.split()) and "big.dat" not in reachable


def test_whole_turns_are_kept_or_dropped_together(project, agent):
    agent.prompt("x")
    agent.tool(lambda: (project / "README.md").write_text("x\n"))
    store = Store(project)
    recs = store.records()
    for r in recs[:-1]:  # everything but the last record of the turn is old
        r["ts"] -= 30 * 86400
    store.log_path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    store.maintain(keep_days=7)
    assert len(store.records()) == len(recs) - 1  # only the session-start record went; the turn is whole


def test_a_stale_git_index_lock_does_not_block_snapshots(project, agent):
    store = Store(project)
    lock = store.dir / "index.lock"
    lock.write_text("")
    os.utime(lock, (time.time() - 60, time.time() - 60))
    agent.prompt("x")
    assert store.last()["event"] == "prompt"


def test_a_crashed_holder_never_blocks_the_lock(project, agent):
    store = Store(project)
    code = "import sys; sys.path.insert(0, %r); from oops_agent.store import Store; " \
           "from pathlib import Path; l = Store(Path(%r)).lock(); l.__enter__(); import os; os._exit(0)" \
           % (str(Path(hook.__file__).parents[1]), str(project))
    subprocess.run([sys.executable, "-c", code], check=True)
    with store.lock():  # the kernel released it when that process died
        pass


def test_info_exclude_of_the_main_repo_applies_in_a_worktree(project, tmp_path):
    (project / ".git" / "info").mkdir(exist_ok=True)
    (project / ".git" / "info" / "exclude").write_text("mylocal.txt\n")
    wt = tmp_path / "wt2"
    run(["git", "worktree", "add", "-q", str(wt)], project)
    (wt / "mylocal.txt").write_text("private\n")
    a = Agent(wt)
    a.start()
    a.prompt("x")
    a.tool(lambda: None)
    store = Store(wt)
    assert "mylocal.txt" not in tree_files(store, store.last()["commit"])


def test_a_big_file_that_shrinks_is_watched_again(project, agent, monkeypatch):
    from oops_agent import store as store_mod
    monkeypatch.setattr(store_mod, "MAX_FILE_BYTES", 1000)
    (project / "data.csv").write_text("x" * 2000)
    agent.prompt("one")
    agent.tool(lambda: None)
    (project / "data.csv").write_text("small\n")
    agent.prompt("two")
    agent.tool(lambda: (project / "data.csv").write_text("agent\n"))
    agent.stop()
    store = Store(project)
    t = undo.turns(store)[-1]
    assert undo.changes(store, t)["data.csv"][1] != undo.ABSENT
    p = undo.plan(store, t)
    assert p.restore["data.csv"] != undo.ABSENT  # put back the user's small version, never delete it


def test_secrets_a_gitignore_re_includes_are_still_dropped(project, agent):
    (project / ".gitignore").write_text("!.env\n!*.key\n")
    (project / ".env").write_text("API_KEY=x\n")
    (project / "server.key").write_text("KEY\n")
    agent.prompt("x")
    agent.tool(lambda: (project / ".env").write_text("API_KEY=y\n"))
    store = Store(project)
    for r in store.records():
        files = tree_files(store, r["commit"])
        assert ".env" not in files and "server.key" not in files


def test_skip_worktree_files_are_still_watched(project):
    run(["git", "update-index", "--skip-worktree", "README.md"], project)
    a = Agent(project)
    a.start()
    a.prompt("x")
    a.tool(lambda: (project / "README.md").write_text("agent\n"))
    a.stop()
    store = Store(project)
    assert list(undo.changes(store, undo.turns(store)[-1])) == ["README.md"]


def test_a_re_included_secret_leaves_no_copy_in_the_store(project, agent):
    (project / ".gitignore").write_text("!.env\n")
    (project / ".env").write_text("API_KEY=sk-very-secret-value\n")
    agent.prompt("x")
    agent.tool(lambda: None)
    store = Store(project)
    sha = run(["git", "hash-object", ".env"], project).stdout.strip()
    assert not (store.gitdir / "objects" / sha[:2] / sha[2:]).exists()


def _prune_from_project(project, path):
    """Do what `git prune` in the project could do before oops has copied its objects in."""
    sha = run(["git", "rev-parse", "HEAD:" + path], project).stdout.strip()
    obj = project / ".git" / "objects" / sha[:2] / sha[2:]
    obj.chmod(0o600)
    obj.unlink()
    return sha


def test_object_pruned_before_the_copy_is_reported(project):
    a = Agent(project)
    a.start()
    store = Store(project)
    (project / "README.md").write_text("changed since\n")  # the old contents now live only in git
    sha = _prune_from_project(project, "README.md")
    note = store.maintain()
    assert "README.md" in note and store.borrowing()
    assert store.lost() == {sha: "README.md"}
    assert store.maintain() and store.lost() == {sha: "README.md"}  # a retry keeps saying so


def test_pruned_object_is_rebuilt_from_the_file_when_it_still_matches(project):
    a = Agent(project)
    a.start()
    store = Store(project)
    _prune_from_project(project, "README.md")  # README.md on disk still has those contents
    note = store.maintain()
    assert "self-contained" in note and not store.borrowing() and store.lost() == {}
    a.prompt("x")
    a.tool(lambda: (project / "README.md").unlink())
    a.stop()
    undo.apply(store, undo.plan(store, undo.turns(store)[-1]))
    assert (project / "README.md").read_text() == "# demo\n"


def test_lost_report_clears_once_the_snapshot_that_needed_it_is_gone(project):
    a = Agent(project)
    a.start()
    store = Store(project)
    (project / "README.md").write_text("changed since\n")
    _prune_from_project(project, "README.md")
    store.maintain()
    assert store.lost()
    a.prompt("x")
    a.stop()
    store.maintain(keep_days=-1)  # drops every finished turn, the first snapshot with it
    store.maintain(keep_days=-1)
    assert store.lost() == {}


def test_pruned_symlink_is_rebuilt_from_the_link(project):
    if os.name == "nt":
        return
    (project / "latest").symlink_to("README.md")
    run(["git", "add", "-A"], project)
    run(["git", "commit", "-qm", "link"], project)
    Agent(project).start()
    store = Store(project)
    _prune_from_project(project, "latest")
    assert "self-contained" in store.maintain() and store.lost() == {}


def test_pruned_file_is_rebuilt_with_the_projects_line_endings(project):
    run(["git", "config", "core.autocrlf", "true"], project)
    (project / "win.txt").write_bytes(b"one\r\ntwo\r\n")  # git stores this as LF
    time.sleep(1.1)  # older than the index, so the borrowed index trusts its entry and keeps the LF version
    run(["git", "add", "-A"], project)
    run(["git", "commit", "-qm", "crlf"], project)
    Agent(project).start()
    store = Store(project)
    sha = _prune_from_project(project, "win.txt")
    assert sha in subprocess.run(["git", "ls-tree", "-r", store.records()[0]["tree"]], capture_output=True, text=True,
                                 env={**os.environ, "GIT_DIR": str(store.gitdir)}).stdout  # the snapshot needs it
    assert "self-contained" in store.maintain() and store.lost() == {}
    blob = subprocess.run(["git", "cat-file", "blob", sha], env={**os.environ, "GIT_DIR": str(store.gitdir)},
                          capture_output=True, check=True).stdout
    assert blob == b"one\ntwo\n"


def test_pruned_object_is_rebuilt_from_any_file_that_still_has_it(project):
    (project / "a.txt").write_text("same\n")
    (project / "b.txt").write_text("same\n")
    run(["git", "add", "-A"], project)
    run(["git", "commit", "-qm", "twins"], project)
    Agent(project).start()
    store = Store(project)
    (project / "a.txt").write_text("changed since\n")  # b.txt still holds the lost contents
    _prune_from_project(project, "a.txt")
    assert "self-contained" in store.maintain() and store.lost() == {}
