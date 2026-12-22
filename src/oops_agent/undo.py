"""Turns, what each one changed, and putting it back.

A turn is one prompt and everything the agent did for it. What the agent changed is measured
only inside its tool calls: the snapshot just before a tool runs against the one just after.
Edits you make between tool calls, or after the turn, are not counted as the agent's.

Undoing a turn restores each file it changed, but only if the file still looks exactly as the
agent left it. If you (or a later turn) edited a text file since, only the agent's own hunks are
taken back and every hunk you also touched stays yours; anything else is left alone and reported.
"""
import contextlib
import hashlib
import os
import re
import stat
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .store import Store, git, remove_file

ABSENT = ("", "")  # (mode, sha) of a path that does not exist
OOPS = "oops"


@dataclass
class Turn:
    number: int
    agent: str
    session: str
    key: str
    records: list = field(default_factory=list)
    step: int = 0  # set on the one-tool-call turns steps() returns

    @property
    def prompt(self) -> str:
        for r in self.records:
            if r.get("prompt"):
                return r["prompt"]
        return ""

    @property
    def started(self) -> float:
        return self.records[0]["ts"]

    @property
    def undoes(self):
        """The key of the turn this undo turn took back (None for agent turns)."""
        k = self.records[0].get("undoes_key")
        return tuple(k) if k else None

    @property
    def partial(self) -> bool:
        return bool(self.records[0].get("partial"))

    @property
    def full_key(self) -> tuple:
        return (self.agent, self.session, self.key)


def turns(store: Store) -> list:
    """All turns in the order they started."""
    order, by_key = [], {}
    for r in store.records():
        if r.get("event") == "start":
            continue
        k = (r.get("agent"), r.get("session"), r.get("turn"))
        if k not in by_key:  # numbered by its first snapshot, so maintenance never renumbers a turn
            by_key[k] = Turn(r["id"], r.get("agent", "?"), r.get("session", ""), r.get("turn", ""))
            order.append(by_key[k])
        by_key[k].records.append(r)
    return order


def _undo_spans(all_records: list) -> list:
    """(pre_record, post_record) of every undo, in order."""
    spans = {}
    for r in all_records:
        if r.get("agent") == OOPS and r.get("event") in ("pre", "post"):
            spans.setdefault(r.get("turn"), {})[r["event"]] = r
    return sorted(((s["pre"], s["post"]) for s in spans.values() if "pre" in s and "post" in s),
                  key=lambda s: s[0]["id"])


def _windows(turn: Turn, all_records: list | None = None) -> list:
    """(before_commit, after_commit, started_ts, before_id, after_id) for every tool call in the turn.

    A tool call without its PostToolUse (it failed, or you pressed Esc) ends at the turn's next
    snapshot. If the turn has none, the call is dropped: ending it at a later turn's snapshot
    would count everything you did in between as the agent's.

    An undo that ran inside a tool call (`/oops` from the chat, or `oops` in a terminal while a
    long command runs) is cut out of it: what the undo changed is the undo's, not the agent's."""
    spans = _undo_spans(all_records or []) if turn.agent != OOPS else []
    out, used = [], set()
    recs = turn.records
    for i, r in enumerate(recs):
        if r.get("event") != "pre":
            continue
        end = None
        tid = r.get("tool_use_id")
        for j in range(i + 1, len(recs)):
            if recs[j].get("event") == "post" and tid and recs[j].get("tool_use_id") == tid and j not in used:
                end = recs[j]
                used.add(j)
                break
        if end is None:
            later = [x for x in recs[i + 1:] if x.get("event") in ("pre", "post", "stop")]
            end = later[0] if later else None
        if end is None:
            continue
        start = r
        for pre, post in spans:
            if start["id"] < pre["id"] and post["id"] < end["id"]:
                out.append((start["commit"], pre["commit"], r.get("ts", 0), start["id"], pre["id"]))
                start = post
        out.append((start["commit"], end["commit"], r.get("ts", 0), start["id"], end["id"]))
    return out


def window_paths(turn: Turn, start_id: int):
    """The files a tool call said it would change (edit tools only), or None for "any file"."""
    for r in turn.records:
        if r.get("id") == start_id:
            return set(r["paths"]) if r.get("event") == "pre" and r.get("paths") else None
    return None


def _same_path(path: str, named: set) -> bool:
    if sys.platform in ("darwin", "win32"):  # case-insensitive by default there
        return path.casefold() in {n.casefold() for n in named}
    return path in named


def steps(turn: Turn) -> list:
    """Each tool call of the turn as a turn of its own, numbered from 1 in the order the calls
    started (the order `oops diff` lists them). The planner and `apply` work on it unchanged, so
    undoing one step gets the same safety checks as undoing a whole turn."""
    by_id = {r["id"]: r for r in turn.records}
    head = [r for r in turn.records if r.get("event") == "prompt"][:1]  # keeps the prompt and start time
    return [Turn(turn.number, turn.agent, turn.session, turn.key, head + [by_id[pre], by_id[end]], step=k)
            for k, (_a, _b, _ts, pre, end) in enumerate(_windows(turn), 1)]


def step_tool(step: Turn) -> str:
    return next((r.get("tool") or "?" for r in step.records if r.get("event") == "pre"), "?")


def _raw_diff(store: Store, a: str, b: str) -> list:
    """[(path, (old_mode, old_sha), (new_mode, new_sha))] between two snapshots."""
    if a == b:
        return []
    r = git(["diff-tree", "-r", "-z", "--no-renames", "--raw", "--no-abbrev", a, b],
            env={"GIT_DIR": str(store.gitdir)})
    parts = r.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    out = []
    i = 0
    while i < len(parts) - 1:
        meta = parts[i]
        if not meta.startswith(":"):
            i += 1
            continue
        old_mode, new_mode, old_sha, new_sha, _status = meta[1:].split(" ")
        path = parts[i + 1]
        old = ABSENT if old_mode == "000000" else (old_mode, old_sha)
        new = ABSENT if new_mode == "000000" else (new_mode, new_sha)
        out.append((path, old, new))
        i += 2
    return out


@dataclass
class Change:
    before: tuple
    after: tuple
    since: float  # when the first tool call that touched it started
    interleaved: bool = False  # someone else changed it between two of the agent's tool calls


def details(store: Store, turn: Turn, all_records: list | None = None) -> dict:
    """{path: Change} for everything the agent changed during the turn's tool calls."""
    if all_records is None:
        all_records = store.records()
    result, ended = {}, {}
    for a, b, ts, start_id, end_id in _windows(turn, all_records):
        diffs = _raw_diff(store, a, b)
        named = window_paths(turn, start_id)
        if named is not None:
            # an edit tool changes only the file it names; other changes then were someone else's. If no
            # change matches the name (a symlink, another spelling), trust the snapshots: count them all.
            hits = [d for d in diffs if _same_path(d[0], named)]
            diffs = hits or diffs
        for path, old, new in diffs:
            ch = result.get(path)
            if ch is None:
                result[path] = Change(old, new, ts)
            else:
                # Changed between two of the agent's tool calls, by someone else. Tool calls that
                # ran in parallel overlap, so a difference there proves nothing.
                if old != ch.after and start_id > ended[path]:
                    ch.interleaved = True
                ch.after = new  # keep the earliest before, the latest after
            ended[path] = max(ended.get(path, 0), end_id)
    return {p: ch for p, ch in result.items() if ch.before != ch.after or ch.interleaved}


def changes(store: Store, turn: Turn, all_records: list | None = None) -> dict:
    """{path: (before, after)}: what the agent changed during the turn's tool calls."""
    return {p: (ch.before, ch.after) for p, ch in details(store, turn, all_records).items()}


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def current(root: Path, path: str):
    """(mode, sha) of a path in the working tree right now, the way the snapshots record it.
    A path under a symlinked folder doesn't exist as far as git is concerned (git records the
    link, not what it points to), so it is ABSENT here too."""
    full = root / path
    d = full.parent
    while d != root and root in d.parents:
        if d.is_symlink():
            return ABSENT
        d = d.parent
    try:
        st = os.lstat(full)
    except (FileNotFoundError, NotADirectoryError):
        return ABSENT
    if stat.S_ISLNK(st.st_mode):
        return ("120000", blob_sha(os.fsencode(os.readlink(full))))
    if stat.S_ISDIR(st.st_mode):
        return ("040000", "dir")
    with open(full, "rb") as f:
        data = f.read()
    return (_file_mode(st.st_mode), blob_sha(data))


def _file_mode(st_mode: int) -> str:
    if sys.platform == "win32":  # Windows has no executable bit; git records 100644 there
        return "100644"
    return "100755" if st_mode & stat.S_IXUSR else "100644"


@dataclass
class Merge:
    """A text file you edited after the turn: the agent's hunks taken back, yours kept."""
    mode: str
    data: bytes  # the merged file
    undone: int  # agent hunks taken back
    kept: int  # agent hunks left in place because you edited the same lines


@dataclass
class Plan:
    turn: Turn
    restore: dict = field(default_factory=dict)  # path -> (mode, sha) to put back; ABSENT means delete
    conflicts: dict = field(default_factory=dict)  # path -> reason
    merges: dict = field(default_factory=dict)  # path -> Merge
    already: list = field(default_factory=list)
    partial: bool = False  # only some files were asked for (--file)
    force_targets: dict = field(default_factory=dict)  # conflicts and merges -> what --force puts back
    expected: dict = field(default_factory=dict)  # path -> (mode, sha) it had when the plan was made

    @property
    def empty(self) -> bool:
        return not self.restore and not self.conflicts and not self.merges


def plan(store: Store, turn: Turn, only: list | None = None) -> Plan:
    """Work out what undoing turn would do. Reads snapshot contents, so it runs under the store
    lock: maintain() briefly stops borrowing the project's objects while it checks the store is
    self-contained, and a read during that moment would miss an object."""
    with store.lock():
        return _plan(store, turn, only)


def _plan(store: Store, turn: Turn, only: list | None = None) -> Plan:
    if only and "" in only:
        only = None  # the whole project
    p = Plan(turn, partial=bool(only))
    all_details = details(store, turn)
    changed_ignores = {path for path, ch in all_details.items()
                       if (path == ".gitignore" or path.endswith("/.gitignore")) and _unignores(store, ch)}
    # content the turn removed from one path: a created file with the same content was moved, not made
    moved_from = {ch.before[1] for ch in all_details.values() if ch.after == ABSENT and ch.before != ABSENT}
    prot = store.protected()
    nows, premerged, todo = {}, {}, []
    # merges are independent git calls: run them side by side
    for path, ch in all_details.items():
        if only and not any(path == o or path.startswith(o.rstrip("/") + "/") for o in only):
            continue
        nows[path] = now = current(store.root, path)
        if not ch.interleaved and now not in (ch.before, ch.after, ABSENT):
            todo.append((path, ch, now))
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as ex:
        for (path, _c, _n), m in zip(todo, ex.map(lambda a: _merge(store, *a), todo), strict=True):
            premerged[path] = m
    for path, ch in sorted(all_details.items()):
        if only and not any(path == o or path.startswith(o.rstrip("/") + "/") for o in only):
            continue
        if ch.after[0] == "160000" or ch.before[0] == "160000":
            continue  # submodules are not ours to change
        p.force_targets[path] = ch.before
        now = nows[path] if path in nows else current(store.root, path)
        p.expected[path] = now
        if ch.interleaved:
            p.conflicts[path] = "also edited between the agent's steps; putting it back would lose that edit"
        elif now == ch.before:
            p.already.append(path)
        elif now == ch.after:
            why = _unsafe_delete(store, path, ch, changed_ignores, moved_from, prot) if ch.before == ABSENT else None
            if why:
                p.conflicts[path] = why
            else:
                p.restore[path] = ch.before
        elif now == ABSENT:
            p.conflicts[path] = "deleted since this turn"
        else:
            m = premerged[path] if path in premerged else _merge(store, path, ch, now)
            if m:
                p.merges[path] = m
            else:
                p.conflicts[path] = "changed since this turn"
    _folders_in_the_way(store.root, p)
    return p


REGULAR = ("100644", "100755")


def _merge(store: Store, path: str, ch: Change, now: tuple):
    """Three-way merge of a text file you edited after the turn: base is the agent's version,
    ours is the file now, theirs is the file before the turn. Hunks only the agent touched go
    back; where your edits overlap or touch the agent's, your lines win. None when it can't be
    done cleanly (binary, not UTF-8, a link, or nothing of the agent's left to take back)."""
    if ch.before[0] not in REGULAR or ch.after[0] not in REGULAR or now[0] not in REGULAR:
        return None
    try:
        ours = (store.root / path).read_bytes()
    except OSError:
        return None
    if blob_sha(ours) != now[1]:
        return None  # changed while we were looking
    blobs = _blobs(store, [ch.before[1], ch.after[1]])
    theirs, base = blobs[ch.before[1]], blobs[ch.after[1]]
    if not all(_is_text(x) for x in (ours, base, theirs)):
        return None
    env = {"GIT_DIR": str(store.gitdir)}
    with tempfile.TemporaryDirectory(prefix="merge-", dir=store.dir) as tmp:
        files = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            f = os.path.join(tmp, name)
            with open(f, "wb") as out:
                out.write(data)
            files.append(f)
        # without --ours the exit code counts the overlapping hunks (up to 127; more is an error)
        counted = git(["merge-file", "-p", *files], env=env, check=False)
        merged = git(["merge-file", "-p", "--ours", *files], env=env, check=False)
        if not 0 <= counted.returncode <= 127 or merged.returncode != 0:
            return None
        result = os.path.join(tmp, "result")
        with open(result, "wb") as out:
            out.write(merged.stdout)
        diff = git(["diff", "--no-index", "--no-color", "--no-ext-diff", "-U0", files[0], result], env=env, check=False)
    if diff.returncode not in (0, 1):
        return None
    undone = len(re.findall(rb"^@@ ", diff.stdout, flags=re.M))
    if not undone:
        return None  # every agent hunk overlaps your edits: the whole file stays yours
    mode = ch.before[0] if now[0] == ch.after[0] else now[0]  # a mode change you made yourself stays
    return Merge(mode, merged.stdout, undone, counted.returncode)


def _is_text(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _unignores(store: Store, ch: Change) -> bool:
    """Could this .gitignore change have made hidden files visible? Only if a rule went away or a
    `!` rule arrived; a turn that only adds ignore rules (dist/, .venv/) hides more, never less."""
    def lines(side):
        if side == ABSENT:
            return set()
        data = git(["cat-file", "blob", side[1]], env={"GIT_DIR": str(store.gitdir)}).stdout
        return {ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if ln.strip() and not ln.startswith("#")}
    old, new = lines(ch.before), lines(ch.after)
    return bool(old - new) or any(ln.startswith("!") for ln in new - old)


def _unsafe_delete(store: Store, path: str, ch: Change, changed_ignores: set, moved_from: frozenset | set = frozenset(),
                   prot=None):
    """Reasons not to delete a file the snapshots say the agent created. Snapshots skip ignored
    and oversized files, so "absent before" can also mean "there, but not captured"."""
    if store.was_too_big(path):
        return "was too big to snapshot, so its earlier version wasn't saved"
    if prot and path in prot.paths and prot.since(path) > ch.since:  # in a snapshot only because it is protected
        return "became protected (`oops protect`) during this turn, so its earlier version wasn't saved"
    try:
        st = os.lstat(store.root / path)
    except OSError:
        return None
    if st.st_ctime < ch.since - 1:
        return "was here before this turn (hidden from snapshots then)"
    # a move keeps the old modified time; a file the agent wrote has a new one
    if st.st_mtime < ch.since - 1 and ch.after[1] not in moved_from:
        return "looks moved in from a file oops doesn't snapshot (ignored or secret), so deleting it could lose it"
    for ig in changed_ignores:
        folder = ig[: -len(".gitignore")]
        if path.startswith(folder):
            return "the agent also changed %s, so this file may have been here before" % ig
    return None


def _folders_in_the_way(root: Path, p: Plan) -> None:
    """The agent turned a file into a folder (f -> f/x). Once the files it created inside are
    removed, the folder is gone and the file can come back."""
    deleting = {path for path, target in p.restore.items() if target == ABSENT}
    for path in list(p.conflicts):
        full = root / path
        if not (full.is_dir() and not full.is_symlink()) or p.force_targets.get(path) == ABSENT:
            continue
        inside = []
        for dirpath, dirnames, filenames in os.walk(full):
            rel = Path(dirpath).relative_to(root).as_posix()
            inside += ["%s/%s" % (rel, n) for n in filenames]
            inside += ["%s/%s" % (rel, n) for n in dirnames if (Path(dirpath) / n).is_symlink()]
        if all(x in deleting for x in inside):
            p.restore[path] = p.force_targets[path]
            del p.conflicts[path]


def _inside(root: Path, target: Path) -> bool:
    """Is target inside root once every existing symlink on the way is followed?"""
    parent = target.parent
    try:
        resolved = parent.resolve()
    except OSError:
        return False
    return resolved == root or root in resolved.parents


def _blobs(store: Store, shas: list) -> dict:
    out = {}
    for sha in set(shas):
        out[sha] = git(["cat-file", "blob", sha], env={"GIT_DIR": str(store.gitdir)}).stdout
    return out


def apply(store: Store, p: Plan, force: bool = False) -> dict:
    """Put the files back. Takes a snapshot before and after, so this undo can itself be undone
    (`oops redo`). Returns {"restored": [...], "merged": [...], "deleted": [...], "skipped": {...},
    "kept": {...}}: kept files changed after the plan was made, so they were left alone."""
    targets, merges = dict(p.restore), dict(p.merges)
    if force:  # whole files back, whatever is there now
        for path in [*p.conflicts, *p.merges]:
            targets[path] = p.force_targets[path]
        merges = {}
    root = store.root
    key = "undo-%d-%d" % (p.turn.number, int(time.time() * 1000))
    base = {"agent": OOPS, "session": OOPS, "turn": key, "undoes_key": list(p.turn.full_key),
            "partial": p.partial or bool(p.turn.step), "tool": "undo", "tool_use_id": key}
    if p.turn.step:
        base["undoes_step"] = p.turn.step
    result = {"restored": [], "merged": [], "deleted": [], "skipped": {}, "kept": {}}
    prot = store.protected()
    private = (lambda path: prot.matches(path)) if prot else (lambda path: False)
    with store.lock():
        # read the old contents under the lock: maintain() briefly stops borrowing the project's
        # objects while it checks the store is self-contained, and does that under this lock
        blobs = _blobs(store, [sha for path, (mode, sha) in targets.items() if mode])
        pre = store.snapshot(dict(base, event="pre"))
        # every file this undo deletes or overwrites must be in its own "pre" snapshot, or redo couldn't
        # bring it back (too big, ignored or secret files are left out of snapshots). Holds with --force too.
        saved = _tree_entries(store, pre["tree"], sorted({*targets, *merges}))
        for path in sorted({*targets, *merges}):
            now = current(root, path)
            if now != ABSENT and now[0] != "040000" and (saved.get(path) or ("", ""))[1] != now[1]:
                result["kept"][path] = ("not in the snapshot this undo takes first (too big, ignored or secret), "
                                        "so redo couldn't bring it back")
                targets.pop(path, None)
                merges.pop(path, None)
        if not force:  # edited while you read the plan: what it showed for that file no longer holds
            for path in sorted({*targets, *merges}):
                if path in p.expected and current(root, path) != p.expected[path]:
                    result["kept"][path] = "changed after the plan was shown"
                    targets.pop(path, None)
                    merges.pop(path, None)
        # deletions first: a file may sit where a folder has to come back
        for path in sorted((x for x, v in targets.items() if v == ABSENT), key=lambda x: -x.count("/")):
            full = root / path
            if not _inside(root, full):
                result["skipped"][path] = "outside the project through a symlink"
                continue
            try:
                if full.is_dir() and not full.is_symlink():
                    result["skipped"][path] = "is now a folder"
                    continue
                remove_file(full)
                result["deleted"].append(path)
                _prune_empty_dirs(root, full.parent)
            except FileNotFoundError:
                result["deleted"].append(path)
            except OSError as e:
                result["skipped"][path] = str(e)
        for path, (mode, sha) in sorted(targets.items()):
            if mode == "":
                continue
            if not _inside(root, root / path):  # checked now: the deletions above may have removed a link
                result["skipped"][path] = "outside the project through a symlink"
                continue
            try:
                _write(root / path, mode, blobs[sha], private(path))
                result["restored"].append(path)
            except OSError as e:
                result["skipped"][path] = str(e)
        for path, m in sorted(merges.items()):
            if not _inside(root, root / path):
                result["skipped"][path] = "outside the project through a symlink"
                continue
            try:
                _write(root / path, m.mode, m.data, private(path))
                result["merged"].append(path)
            except OSError as e:
                result["skipped"][path] = str(e)
        store.snapshot(dict(base, event="post"))
    return result


def _tree_entries(store: Store, tree: str, paths: list) -> dict:
    """{path: (mode, sha)} for the given paths in a snapshot tree; paths not in it are left out."""
    if not paths:
        return {}
    r = git(["ls-tree", "-r", "-z", "--full-tree", tree, "--", *paths], env=store.env, check=False)
    out = {}
    for entry in r.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, _type, sha = meta.split()
            out[path] = (mode, sha)
    return out


def _write(full: Path, mode: str, data: bytes, private: bool = False) -> None:
    """private: a file under `oops protect` (a secret, a database) comes back readable by you only."""
    full.parent.mkdir(parents=True, exist_ok=True)
    if full.is_symlink() or (full.exists() and not full.is_dir()):
        remove_file(full)
    elif full.is_dir():
        raise OSError("a folder is in the way")
    if mode == "120000":
        os.symlink(os.fsdecode(data), full)
        return
    # a fresh, randomly named temp file (O_EXCL: never follows a link planted at a guessable name)
    fd, tmp = tempfile.mkstemp(prefix=".%s." % full.name, suffix=".oops-tmp", dir=full.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            if sys.platform != "win32":  # no executable bit there (and no os.fchmod before Python 3.13)
                umask = os.umask(0)
                os.umask(umask)
                umask |= 0o077 if private else 0
                os.fchmod(f.fileno(), (0o777 if mode == "100755" else 0o666) & ~umask)
        os.replace(tmp, full)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _prune_empty_dirs(root: Path, d: Path) -> None:
    while d != root and root in d.parents:
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def undone_turns(all_turns: list) -> set:
    """Numbers of the turns whose changes are currently undone.

    An undo is itself a turn, so it can be undone too (that's `oops redo`). A turn is undone when
    at least one full undo of it is still in effect, i.e. has not been undone itself. An undo of
    only some files (--file) leaves the turn open, so plain `oops` finishes it."""
    by_key = {t.full_key: t for t in all_turns}
    undoers = {}
    for t in all_turns:
        if t.agent == OOPS and t.undoes and not t.partial:
            undoers.setdefault(t.undoes, []).append(t.full_key)
    memo = {}

    def is_undone(k):
        if k not in memo:
            memo[k] = False  # a cycle can only come from a damaged log: treat it as not undone
            memo[k] = any(not is_undone(u) for u in undoers.get(k, []))
        return memo[k]

    return {by_key[k].number for k in by_key if is_undone(k)}
