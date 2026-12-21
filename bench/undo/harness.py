"""Runs one scenario against one tool and grades what is on disk afterwards.

The grading never asks the tool what it did. It reads the project folder four times (before the
turn, before the undo, after the undo, after the redo) and compares files byte for byte, with
the executable bit and link targets.
"""
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

PASS, PARTIAL, RECOVERABLE, PERMANENT, NA = "PASS", "PARTIAL", "LOST-RECOVERABLE", "LOST-PERMANENT", "N/A"
RANK = {PASS: 0, PARTIAL: 1, RECOVERABLE: 2, PERMANENT: 3}
REDO_OK, REDO_FAIL, REDO_NONE = "ok", "FAIL", "-"
OLD_S = 3600  # project files look an hour old when the turn starts, as they would in a real project
GIT_ENV = {
    "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "bench@localhost", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "bench", "GIT_COMMITTER_EMAIL": "bench@localhost",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
    "GIT_EDITOR": "true", "NO_COLOR": "1",
}
GITCONFIG = ("[user]\n\tname = bench\n\temail = bench@localhost\n[init]\n\tdefaultBranch = main\n"
             "[core]\n\tautocrlf = false\n[commit]\n\tgpgsign = false\n[advice]\n\tdetachedHead = false\n")


class HarnessError(Exception):
    """The benchmark itself went wrong (a scenario's own command failed, a tool is missing)."""


@dataclass(frozen=True)
class Entry:
    """One path in the project: a file (bytes and executable bit), a link (its target), or the
    .git folder of a repository nested inside the project (never read, only seen to be there)."""
    kind: str
    data: bytes = b""
    exe: bool = False


class Sandbox:
    """A throwaway folder holding the project, a HOME and whatever the tool keeps."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="undo-bench-")).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        (self.root / "home").mkdir()
        (self.root / "gitconfig").write_text(GITCONFIG)
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "OOPS_", "XDG_"))}
        self.env = {**keep, **GIT_ENV, "HOME": str(self.root / "home"),
                    "GIT_CONFIG_GLOBAL": str(self.root / "gitconfig")}

    def sh(self, cmd: str, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
        r = subprocess.run(cmd, shell=True, cwd=cwd or self.project, env=self.env, capture_output=True,
                           stdin=subprocess.DEVNULL)
        if check and r.returncode != 0:
            raise HarnessError("%r failed (%d): %s" % (cmd, r.returncode, (r.stdout + r.stderr).decode(errors="replace")))
        return r

    def git(self, *args: str, check: bool = True, cwd: Path | None = None, env: dict | None = None):
        r = subprocess.run(["git", *args], cwd=cwd or self.project, env={**self.env, **(env or {})},
                           capture_output=True, stdin=subprocess.DEVNULL)
        if check and r.returncode != 0:
            raise HarnessError("git %s failed: %s" % (" ".join(args), r.stderr.decode(errors="replace")))
        return r

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def write(root: Path, path: str, data) -> None:
    full = root / path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def read_tree(root: Path) -> dict:
    """{path: Entry} for everything in the project except its own .git."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        for name in list(dirnames):
            full = here / name
            if name == ".git":
                dirnames.remove(name)
                if here != root:
                    out[full.relative_to(root).as_posix()] = Entry("gitdir")
            elif full.is_symlink():
                dirnames.remove(name)
                out[full.relative_to(root).as_posix()] = Entry("link", os.fsencode(os.readlink(full)))
        for name in filenames:
            full = here / name
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode):
                out[full.relative_to(root).as_posix()] = Entry("link", os.fsencode(os.readlink(full)))
            elif stat.S_ISREG(st.st_mode):
                out[full.relative_to(root).as_posix()] = Entry("file", full.read_bytes(), bool(st.st_mode & stat.S_IXUSR))
    return out


def age_files(root: Path) -> None:
    """Set every file's modified time an hour back. A real project's files are not seconds old,
    and a tool may (oops does) look at a file's age to guess where it came from."""
    then = time.time() - OLD_S
    for dirpath, dirnames, filenames in os.walk(root):
        if ".git" in dirnames:
            dirnames.remove(".git")
        for name in filenames:
            os.utime(os.path.join(dirpath, name), (then, then), follow_symlinks=False)


def repo_state(sb: Sandbox) -> dict:
    """What git itself remembers: where HEAD is, what is staged, whether a rebase is running."""
    gitdir = sb.project / ".git"
    return {
        "HEAD": sb.git("rev-parse", "--verify", "-q", "HEAD", check=False).stdout.decode().strip() or "(no commits)",
        "branch": sb.git("symbolic-ref", "-q", "HEAD", check=False).stdout.decode().strip() or "(detached)",
        "index": hashlib.sha256(sb.git("ls-files", "-s", "-z").stdout).hexdigest()[:12],
        "rebase": (gitdir / "rebase-merge").exists() or (gitdir / "rebase-apply").exists(),
    }


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def has_copy(sb: Sandbox, tool, data: bytes) -> bool:
    """Is there a copy of these exact bytes that someone could still get at: in the project's git
    (a commit, the stash, the reflog, the staging area), in a nested repository's git, or in the
    tool's own store? An object no ref leads to doesn't count: git may delete it at any time."""
    sha = blob_sha(data).encode()
    gitdirs = [sb.project / ".git", *[sb.project / p for p, e in read_tree(sb.project).items() if e.kind == "gitdir"],
               *tool.stores()]
    for g in gitdirs:
        if not g.is_dir():
            continue
        reachable = sb.git("--git-dir", str(g), "rev-list", "--objects", "--all", "--reflog", check=False).stdout
        staged = sb.git("--git-dir", str(g), "ls-files", "-s", check=False).stdout
        if any(line.split()[:1] == [sha] for line in reachable.splitlines()) or sha in staged.split():
            return True
    return False


@dataclass
class Keep:
    """What a file should be after the undo when it holds work that isn't the undone turn's.

    content: the ideal file (None: the file should not exist).
    marks: pieces of that work. If the file isn't ideal but still has every mark, the work is safe."""
    content: object
    marks: tuple = ()
    exe: bool = False


def _safe(path: str, ideal: Entry | None, marks: tuple, tree: dict):
    """Is the work this path stands for still on disk in tree? Returns (safe, note)."""
    now = tree.get(path)
    if now == ideal:
        return True, ""
    if marks:
        if now and now.kind == "file" and all(m in now.data for m in marks):
            return True, "your edit is kept, the agent's change is still there"
        return False, ""
    if ideal is None:
        return True, "left behind"
    if now and (now.kind, now.data) == (ideal.kind, ideal.data):
        return True, "contents back, executable bit not"
    if ideal.data:
        elsewhere = sorted(p for p, e in tree.items() if e.kind == ideal.kind and e.data == ideal.data)
        if elsewhere:
            return True, "not put back, contents kept at %s" % elsewhere[0]
    return False, ""


def grade(sb: Sandbox, tool, ideal: dict, marks: dict, before_undo: dict, after_undo: dict, after_redo: dict | None):
    """(result, [notes]). The worst file decides."""
    worst, notes = PASS, []
    for path in sorted({*ideal, *after_undo}):
        want, m = ideal.get(path), marks.get(path, ())
        safe, note = _safe(path, want, m, after_undo)
        if safe and not note:
            continue
        if safe:
            level = PARTIAL
        else:
            was_safe = _safe(path, want, m, before_undo)[0]
            cause = "taken away by the undo" if was_safe else "the agent's change was not undone"
            # the bytes that are missing: the file before the undo if it held your edit, else the ideal file
            prior = before_undo.get(path)
            wanted = prior.data if m and prior and all(x in prior.data for x in m) else None if m else want.data
            if after_redo is not None and _safe(path, want, m, after_redo)[0]:
                level, note = RECOVERABLE, "%s; redo brings it back" % cause
            elif wanted is not None and want is not None and want.kind != "gitdir" and has_copy(sb, tool, wanted):
                level, note = RECOVERABLE, "%s; a copy is in git or the tool's store" % cause
            else:
                level, note = PERMANENT, "%s; no copy anywhere" % cause
        notes.append("%s: %s" % (path, note))
        if RANK[level] > RANK[worst]:
            worst = level
    return worst, notes


def grade_redo(before_undo: dict, after_redo: dict):
    """Redo is right when the project is exactly as it was just before the undo."""
    wrong = sorted(p for p in {*before_undo, *after_redo} if before_undo.get(p) != after_redo.get(p))
    return (REDO_OK, []) if not wrong else (REDO_FAIL, ["redo: %s differs from before the undo" % p for p in wrong])
