import json
import os
import shutil
import stat
import sys

import pytest
from conftest import run
from test_cli import oops
from test_undo import last_turn, undo_last

from oops_agent import protect, undo
from oops_agent import store as store_mod
from oops_agent.store import Store, git, project_root

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="no owner-only file modes on Windows")


@pytest.fixture
def secrets(project):
    """A project with the files oops skips: an ignored .env and database, an ignored data folder."""
    (project / ".gitignore").write_text("node_modules/\n*.log\n.env\n*.db\ndata/\n")
    run(["git", "commit", "-qam", "ignore"], project)
    (project / ".env").write_text("API_KEY=sk-live-0123456789\nDEBUG=1\nREGION=eu\n")
    (project / "app.db").write_bytes(b"SQLite format 3\0" + b"rows" * 50)
    (project / "data").mkdir()
    (project / "data" / "cache.db").write_bytes(b"cache")
    (project / "node_modules" / "pkg").mkdir(parents=True)
    (project / "node_modules" / "pkg" / "index.js").write_text("x\n")
    return project


def the_store(project) -> Store:
    return Store(project_root(str(project)))


def snapshot_files(project) -> set:
    s = the_store(project)
    out = git(["ls-tree", "-r", "--name-only", s.last()["tree"]], env={"GIT_DIR": str(s.gitdir)}).stdout.decode()
    return set(out.split())


def all_stored_bytes(store: Store) -> bytes:
    return git(["cat-file", "--batch-all-objects", "--batch"], env={"GIT_DIR": str(store.gitdir)}).stdout


# ----------------------------------------------------------------------------- off by default


def test_nothing_is_protected_until_you_ask(secrets, agent):
    agent.prompt("x")
    agent.tool(lambda: (secrets / "src" / "app.py").write_text("changed\n"))
    agent.stop()
    assert the_store(secrets).protected() is None
    assert not {".env", "app.db", "data/cache.db"} & snapshot_files(secrets)
    assert "Nothing is protected" in oops(["protect", "--list"], secrets).stdout


# ----------------------------------------------------------------------------- the reason it exists


def test_rm_rf_of_env_and_database_comes_back_and_redo_works(secrets, agent):
    r = oops(["protect", ".env", "*.db"], secrets)
    assert r.returncode == 0, r.stderr
    assert "saved: .env, app.db" in r.stdout and "unencrypted" in r.stdout
    env_before, db_before = (secrets / ".env").read_bytes(), (secrets / "app.db").read_bytes()

    agent.prompt("clean the workspace")
    agent.tool(lambda: [(secrets / ".env").unlink(), (secrets / "app.db").unlink(),
                        shutil.rmtree(secrets / "node_modules"), shutil.rmtree(secrets / "src" / "utils")])
    agent.stop()

    p, r = undo_last(secrets)
    assert not p.conflicts and {".env", "app.db"} <= set(r["restored"])
    assert (secrets / ".env").read_bytes() == env_before and (secrets / "app.db").read_bytes() == db_before
    assert (secrets / "src" / "utils" / "u0.py").exists()
    assert not (secrets / "node_modules").exists()  # ignored and not protected: still not oops's to restore

    r = oops(["redo", "-y"], secrets)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (secrets / ".env").exists() and not (secrets / "app.db").exists()
    r = oops(["redo", "-y"], secrets)  # and the redo can be taken back too
    assert (secrets / ".env").read_bytes() == env_before


def test_an_agents_edit_to_a_protected_file_is_undone_and_yours_is_merged(secrets, agent):
    oops(["protect", ".env"], secrets)
    agent.prompt("turn debug off")
    agent.tool(lambda: (secrets / ".env").write_text("API_KEY=sk-live-0123456789\nDEBUG=0\nREGION=eu\n"))
    agent.stop()
    (secrets / ".env").write_text("API_KEY=sk-live-0123456789\nDEBUG=0\nREGION=eu\nMINE=1\n")  # you, afterwards

    p, r = undo_last(secrets)
    assert r["merged"] == [".env"]
    assert (secrets / ".env").read_text() == "API_KEY=sk-live-0123456789\nDEBUG=1\nREGION=eu\nMINE=1\n"


def test_a_protected_file_the_agent_created_is_removed_by_undo(secrets, agent):
    oops(["protect", ".env*"], secrets)
    agent.prompt("add a local env")
    agent.tool(lambda: (secrets / ".env.local").write_text("TOKEN=abc\n"))
    agent.stop()
    assert ".env.local" in snapshot_files(secrets)
    p, r = undo_last(secrets)
    assert r["deleted"] == [".env.local"] and not (secrets / ".env.local").exists()
    assert (secrets / ".env").exists()


@posix_only
def test_a_restored_secret_and_its_stored_copies_are_readable_by_you_only(secrets, agent):
    oops(["protect", ".env"], secrets)
    agent.prompt("x")
    agent.tool(lambda: (secrets / ".env").unlink())
    agent.stop()
    undo_last(secrets)
    assert stat.S_IMODE(os.stat(secrets / ".env").st_mode) == 0o600
    s = the_store(secrets)
    assert stat.S_IMODE(os.stat(s.dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(s.protect_path).st_mode) == 0o600
    objects = [p for p in (s.gitdir / "objects").rglob("*") if p.is_file() and p.parent.name != "info"]
    assert objects and all(stat.S_IMODE(os.stat(p).st_mode) & 0o077 == 0 for p in objects)


# ----------------------------------------------------------------------------- safety


def test_protecting_during_a_tool_call_never_lets_undo_delete_the_file(secrets, agent, monkeypatch):
    """The call's "before" snapshot was taken without .env, so the snapshots say the agent created
    it. Its earlier content was never saved: undo must keep it, however new the file looks."""
    def step():
        assert oops(["protect", ".env"], secrets).returncode == 0
        (secrets / ".env").unlink()  # rewritten from scratch: a brand new file as far as timestamps go
        (secrets / ".env").write_text("API_KEY=rewritten-by-agent\n")
    agent.prompt("x")
    agent.tool(step)
    agent.stop()
    store, turn = last_turn(secrets)
    monkeypatch.setattr(undo.os, "lstat", lambda p: os.stat_result((0o100644, 0, 0, 1, 0, 0, 1, 9e9, 9e9, 9e9)))
    p = undo.plan(store, turn)
    assert ".env" not in p.restore and "became protected" in p.conflicts[".env"]
    undo.apply(store, p)
    assert (secrets / ".env").read_text() == "API_KEY=rewritten-by-agent\n"


def test_undo_keeps_a_protected_file_that_is_over_the_cap(secrets, agent, monkeypatch):
    monkeypatch.setattr(store_mod, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(protect, "MAX_FILE_BYTES", 5000)
    (secrets / "app.db").write_bytes(b"m" * 3000)  # over the normal cap, under the protected one
    (secrets / "huge.db").write_bytes(b"h" * 9000)  # over both
    r = oops(["protect", "*.db"], secrets, env_extra={"OOPS_MAX_FILE_MB": "0", "OOPS_PROTECT_MAX_FILE_MB": "0"})
    assert "huge.db" in r.stdout and "too big" in r.stdout
    agent.prompt("x")
    agent.tool(lambda: [(secrets / "app.db").write_bytes(b"n" * 3000), (secrets / "huge.db").write_bytes(b"i" * 9000)])
    agent.stop()
    assert "app.db" in snapshot_files(secrets) and "huge.db" not in snapshot_files(secrets)
    p, r = undo_last(secrets)
    assert r["restored"] == ["app.db"] and (secrets / "app.db").read_bytes() == b"m" * 3000
    assert (secrets / "huge.db").read_bytes() == b"i" * 9000  # never saved, so never touched


def test_a_file_that_shrinks_under_the_protected_cap_is_saved_again(secrets, agent, monkeypatch):
    monkeypatch.setattr(store_mod, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(protect, "MAX_FILE_BYTES", 5000)
    (secrets / "app.db").write_bytes(b"h" * 9000)
    s = the_store(secrets)
    s.dir.mkdir(parents=True, exist_ok=True)
    prot = protect.Protect(s.protect_path)
    prot.add("*.db")
    prot.save()
    agent.prompt("x")
    agent.tool(lambda: None)
    assert "app.db" not in snapshot_files(secrets) and s.was_too_big("app.db")
    (secrets / "app.db").write_bytes(b"h" * 3000)  # still over the normal cap
    agent.tool(lambda: None)
    assert "app.db" in snapshot_files(secrets)


def test_sqlite_wal_and_journal_travel_with_the_database(secrets, agent):
    (secrets / ".gitignore").write_text("*.sqlite*\n")
    for name in ("app.sqlite", "app.sqlite-wal", "app.sqlite-shm", "app.sqlite-journal"):
        (secrets / name).write_bytes(name.encode())
    oops(["protect", "*.sqlite"], secrets)
    assert {"app.sqlite", "app.sqlite-wal", "app.sqlite-journal"} <= snapshot_files(secrets)
    assert "app.sqlite-shm" not in snapshot_files(secrets)  # rebuilt by SQLite from the WAL
    agent.prompt("migrate")
    agent.tool(lambda: [(secrets / "app.sqlite").write_bytes(b"migrated"), (secrets / "app.sqlite-wal").unlink()])
    agent.stop()
    undo_last(secrets)
    assert (secrets / "app.sqlite").read_bytes() == b"app.sqlite"
    assert (secrets / "app.sqlite-wal").read_bytes() == b"app.sqlite-wal"


def test_a_secret_the_project_tracks_is_saved_once_protected(project, agent):
    (project / ".env").write_text("API_KEY=tracked\n")
    run(["git", "add", "-f", ".env"], project)
    run(["git", "commit", "-qm", "env"], project)
    fresh = project.parent / "fresh"  # no store yet: protect makes the first snapshot itself
    run(["git", "clone", "-q", str(project), str(fresh)], project.parent)
    assert oops(["protect", ".env"], fresh).returncode == 0
    assert ".env" in snapshot_files(fresh) and "src/app.py" in snapshot_files(fresh)
    # its bytes are in the project's own git, which the new store still reads from: removing is not an error
    r = oops(["protect", "--remove", ".env"], fresh)
    assert r.returncode == 0 and "project's own git" in r.stdout and ".env" not in snapshot_files(fresh)


# ----------------------------------------------------------------------------- patterns


@pytest.mark.parametrize("pattern,path,expected", [
    (".env", ".env", True), (".env", "services/api/.env", True), (".env", ".env.local", False),
    (".env*", ".env.local", True), ("*.db", "app.db", True), ("*.db", "a/b/app.db", True), ("*.db", "app.dbx", False),
    ("*.db", "app.db-wal", True), ("*.db", "app.db-journal", True), ("*.db", "app.db-shm", False),
    ("data/", "data/x/y.bin", True), ("data/", "src/data/y.bin", True), ("data/", "data", False),
    ("/data/", "src/data/y.bin", False), ("data/*.db", "data/a.db", True), ("data/*.db", "data/x/a.db", False),
    ("data/**/*.db", "data/x/y/a.db", True), ("data/**/*.db", "data/a.db", True), ("**/secrets.yml", "a/secrets.yml", True),
    ("/secrets.yml", "a/secrets.yml", False), ("/secrets.yml", "secrets.yml", True),
    ("config/secrets.yml", "config/secrets.yml", True), ("config/secrets.yml", "a/config/secrets.yml", False),
    ("cert[0-9].pem", "cert7.pem", True), ("cert[!0-9].pem", "cert7.pem", False), ("a?c", "abc", True), ("a?c", "a/c", False),
    ("build", "build/out/x.o", True), ("*.db", ".git/x.db", False), ("data/", "data/.git/config", False),
    ("a+b.txt", "a+b.txt", True), ("a+b.txt", "aab.txt", False),
])
def test_patterns_match_like_gitignore_lines(tmp_path, pattern, path, expected):
    prot = protect.Protect(tmp_path / "protect.json")
    prot.add(protect.clean(pattern))
    assert prot.matches(path) is expected


@pytest.mark.parametrize("bad", ["", "*", "**", ".", "/", "!keep.env", "../outside", "~/x", ".git/", "a/.git/config", "*/*"])
def test_patterns_that_are_refused(bad, secrets):
    with pytest.raises(ValueError):
        protect.clean(bad)
    r = oops(["protect", bad], secrets) if bad else None
    if r is not None:
        assert r.returncode != 0 and not the_store(secrets).protect_path.exists()


def test_ignored_folders_are_only_walked_when_a_pattern_names_them(secrets, agent, monkeypatch):
    walked = []
    real = protect._walk
    monkeypatch.setattr(protect, "_walk", lambda root, folder: walked.append(folder) or real(root, folder))
    s = the_store(secrets)
    s.dir.mkdir(parents=True, exist_ok=True)
    prot = protect.Protect(s.protect_path)
    prot.add("*.db")
    prot.save()
    agent.prompt("x")
    agent.tool(lambda: None)
    assert walked == [] and "app.db" in snapshot_files(secrets) and "data/cache.db" not in snapshot_files(secrets)

    prot.add("data/*.db")
    prot.save()
    (secrets / "data" / "notes.txt").write_text("not protected\n")
    agent.tool(lambda: None)
    assert walked == ["data"]
    assert "data/cache.db" in snapshot_files(secrets) and "data/notes.txt" not in snapshot_files(secrets)

    prot.add("node_modules/pkg/")
    prot.save()
    agent.tool(lambda: None)
    assert "node_modules/pkg/index.js" in snapshot_files(secrets)


def test_a_protected_folder_skips_nested_git_repos(secrets, agent):
    (secrets / "data" / "vendored").mkdir()
    run(["git", "init", "-q"], secrets / "data" / "vendored")
    (secrets / "data" / "vendored" / "lib.c").write_text("int x;\n")
    oops(["protect", "data/"], secrets)
    files = snapshot_files(secrets)
    assert "data/cache.db" in files and not [f for f in files if f.startswith("data/vendored")]


# ----------------------------------------------------------------------------- remove = purge


def test_remove_deletes_every_stored_copy(secrets, agent):
    oops(["protect", ".env", "*.db"], secrets)
    agent.prompt("rotate the key")
    agent.tool(lambda: (secrets / ".env").write_text("API_KEY=sk-live-ROTATED-999\n"))
    agent.tool(lambda: (secrets / "src" / "app.py").write_text("import utils  # agent\n"))
    agent.stop()
    s = the_store(secrets)
    s.maintain()  # packs the objects, like the daily maintenance does
    assert b"sk-live-0123456789" in all_stored_bytes(s) and b"sk-live-ROTATED-999" in all_stored_bytes(s)

    r = oops(["protect", "--remove", ".env"], secrets)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 file (2 versions)" in r.stdout
    stored = all_stored_bytes(s)
    assert b"sk-live-0123456789" not in stored and b"sk-live-ROTATED-999" not in stored
    for rec in s.records():  # no snapshot names it any more, and every snapshot is still intact
        names = git(["ls-tree", "-r", "--name-only", rec["tree"]], env={"GIT_DIR": str(s.gitdir)}).stdout.decode().split()
        assert ".env" not in names and "README.md" in names
        ref = git(["rev-parse", "refs/oops/%d" % rec["id"]], env={"GIT_DIR": str(s.gitdir)}).stdout.decode().strip()
        assert ref == rec["tree"]
    assert git(["fsck", "--connectivity-only"], env={"GIT_DIR": str(s.gitdir)}, check=False).returncode == 0
    assert "app.db" in snapshot_files(secrets)  # the other pattern is untouched
    assert list(s.protected().patterns) == ["*.db"] and ".env" not in s.protected().paths
    assert (secrets / ".env").read_text() == "API_KEY=sk-live-ROTATED-999\n"  # your file is never touched

    p, r = undo_last(secrets)  # the rest of the turn still undoes
    assert r["restored"] == ["src/app.py"] and (secrets / ".env").read_text() == "API_KEY=sk-live-ROTATED-999\n"

    agent.prompt("again")
    agent.tool(lambda: (secrets / ".env").write_text("API_KEY=after-remove\n"))
    agent.stop()
    assert b"after-remove" not in all_stored_bytes(s)  # and it is skipped again from now on

    assert oops(["protect", "--remove", "*.db"], secrets).returncode == 0
    assert not s.protect_path.exists() and s.protected() is None
    assert b"SQLite format 3" not in all_stored_bytes(s)


def test_remove_also_deletes_a_protected_file_the_project_does_not_ignore(project, agent):
    """A .gitignore that re-includes .env makes `git add -A` take it without the protect pass."""
    (project / ".gitignore").write_text("!.env\n")
    (project / "settings.db").write_bytes(b"plain-file-nobody-ignores")
    (project / ".env").write_text("API_KEY=sk-live-REINCLUDED-1\n")
    assert oops(["protect", ".env", "*.db"], project).returncode == 0
    agent.prompt("rotate")
    agent.tool(lambda: [(project / ".env").write_text("API_KEY=sk-live-REINCLUDED-2\n"),
                        (project / "settings.db").write_bytes(b"plain-file-changed")])
    agent.stop()
    s = the_store(project)
    assert {".env", "settings.db"} <= s.protected().paths
    assert b"sk-live-REINCLUDED-1" in all_stored_bytes(s) and b"sk-live-REINCLUDED-2" in all_stored_bytes(s)
    env = {"GIT_DIR": str(s.gitdir)}
    blobs = {git(["rev-parse", "-q", "--verify", "%s:.env" % r["tree"]], env=env, check=False).stdout.decode().strip()
             for r in s.records()} - {""}
    assert len(blobs) == 2

    r = oops(["protect", "--remove", ".env", "*.db"], project)
    assert r.returncode == 0, r.stdout + r.stderr
    stored = all_stored_bytes(s)
    assert b"sk-live-REINCLUDED" not in stored and b"plain-file-" not in stored
    reachable = git(["rev-list", "--all", "--objects"], env=env).stdout.decode()
    for sha in blobs:
        assert sha not in reachable
        assert git(["cat-file", "-e", sha], env=env, check=False).returncode != 0
        assert not (s.gitdir / "objects" / sha[:2] / sha[2:]).exists()


def test_remove_keeps_content_another_snapshotted_file_shares(secrets, agent):
    (secrets / ".env").write_text("# demo\n")  # the same bytes as README.md
    oops(["protect", ".env"], secrets)
    r = oops(["protect", "--remove", ".env"], secrets)
    assert r.returncode == 0 and "same content" in r.stdout
    assert ".env" not in snapshot_files(secrets) and "README.md" in snapshot_files(secrets)


def test_remove_needs_a_pattern_that_is_protected(secrets):
    oops(["protect", ".env"], secrets)
    for args in (["protect", "--remove"], ["protect", "--remove", "*.db"]):
        r = oops(args, secrets)
        assert r.returncode != 0 and "protect --list" in r.stderr
    assert list(the_store(secrets).protected().patterns) == [".env"]


# ----------------------------------------------------------------------------- what you see


def test_status_and_list_show_what_is_protected(secrets):
    oops(["protect", ".env", "data/"], secrets)
    r = oops(["protect", "--list"], secrets)
    assert ".env, data/" in r.stdout and "saved: .env, data/cache.db" in r.stdout
    assert "protect  .env, data/" in oops(["status"], secrets).stdout
    data = json.loads(the_store(secrets).protect_path.read_text())
    assert sorted(data["patterns"]) == [".env", "data/"] and data["paths"] == [".env", "data/cache.db"]
    assert not (secrets / "protect.json").exists() and "protect" not in (secrets / ".gitignore").read_text()


def test_protected_contents_are_never_printed(secrets, agent):
    oops(["protect", ".env"], secrets)
    agent.prompt("x")
    agent.tool(lambda: [(secrets / ".env").write_text("API_KEY=sk-live-CHANGED\n"),
                        (secrets / "README.md").write_text("# changed\n")])
    agent.stop()
    r = oops(["diff"], secrets)
    assert "# changed" in r.stdout and ".env: changed by the agent (protected file: contents not shown)" in r.stdout
    assert "sk-live" not in r.stdout
    r = oops(["blame", ".env"], secrets)
    assert r.returncode != 0 and "protected file" in r.stderr and "sk-live" not in r.stdout + r.stderr
    r = oops(["undo", "--dry-run"], secrets)
    assert ".env" in r.stdout and "sk-live" not in r.stdout
