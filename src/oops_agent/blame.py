"""`oops blame`: which agent turn last wrote each line of a file.

The snapshots already hold every version of the file, in order. Between two snapshots that follow
each other in the log, a change to the file happened either inside one of the agent's tool calls
(the window from its PreToolUse to its PostToolUse snapshot) or outside every one, which means
you did it. Walking the versions in order and diffing each against the one before gives every
line the change that last introduced it, like `git blame` over a history made of snapshots.

Cost: one git call lists the file's blob in every snapshot, one more reads the distinct versions,
then one in-memory line diff per version change. The snapshots themselves are never re-read.
"""
import difflib
import time
from dataclasses import dataclass

from . import undo
from .store import Store, StoreError, git

BEFORE, YOU, AGENT, UNSAVED = "before", "you", "agent", "unsaved"  # AGENT includes oops's own undos (agent "oops")


class NotRecorded(Exception):
    """No snapshot has the file: new since the last one, ignored, a secret or too big."""


@dataclass
class Origin:
    # BEFORE: there when the oldest kept snapshot was taken. YOU: changed outside every tool call of
    # the agent. UNSAVED: changed after the last snapshot (by you, or by a tool call still running).
    kind: str
    ts: float = 0.0
    turn: int = 0
    step: int = 0
    agent: str = ""
    prompt: str = ""

    def as_dict(self) -> dict:
        d = {"source": self.kind}
        if self.kind in (YOU, AGENT):
            d["ts"] = self.ts
        if self.kind == AGENT:
            d.update(turn=self.turn, step=self.step, agent=self.agent, prompt=self.prompt)
        return d


def _versions(store: Store, recs: list, path: str) -> list:
    """The blob sha of path in each snapshot (None where it is absent), in one git call."""
    query = "".join("%s:%s\n" % (r["tree"], path) for r in recs)
    out = git(["cat-file", "--batch-check=%(objectname) %(objecttype)"], env={"GIT_DIR": str(store.gitdir)},
              input=query.encode("utf-8", "surrogateescape")).stdout.decode("utf-8", "surrogateescape")
    shas = []
    for line in out.splitlines():
        parts = line.rsplit(" ", 1)
        if len(parts) == 2 and parts[1] == "blob":
            shas.append(parts[0])
        elif len(parts) == 2 and parts[1] == "tree":
            raise StoreError("%s is a folder" % path)
        else:
            shas.append(None)  # "<tree>:<path> missing"
    if len(shas) != len(recs):
        raise StoreError("could not read the snapshots of %s" % path)
    return shas


def _contents(store: Store, shas: set) -> dict:
    """{sha: bytes} for every sha, in one git call."""
    order = sorted(shas)
    out = git(["cat-file", "--batch"], env={"GIT_DIR": str(store.gitdir)}, input="".join(s + "\n" for s in order).encode()).stdout
    blobs, pos = {}, 0
    for _ in order:
        nl = out.index(b"\n", pos)
        sha, _kind, size = out[pos:nl].decode().split(" ")
        start = nl + 1
        blobs[sha] = out[start:start + int(size)]
        pos = start + int(size) + 1
    return blobs


def _windows(all_turns: list) -> list:
    """(pre_id, end_id, origin) for every tool call of every turn."""
    out = []
    for t in all_turns:
        for k, (a, b, ts, pre, end) in enumerate(undo._windows(t), 1):
            out.append((pre, end, Origin(AGENT, ts, t.number, k, t.agent, t.prompt), undo.window_paths(t, pre), a, b))
    return out


def _counts(store: Store, w: tuple, path: str) -> bool:
    """Does this tool call count for path? Edit tools count only the file they name, unless that file
    didn't change in the call (a symlink, another spelling): then every change counts, as in undo."""
    named = w[3]
    if named is None or undo._same_path(path, named):
        return True
    return not any(undo._same_path(d[0], named) for d in undo._raw_diff(store, w[4], w[5]))


def _origin(windows: list, a: dict, b: dict, path: str = "", store: Store | None = None) -> Origin:
    """Who changed the file between snapshots a and b (consecutive in the log)? The agent if a tool
    call was running across that whole gap (the innermost one, when calls ran in parallel)."""
    inside = [w for w in windows if w[0] <= a["id"] and b["id"] <= w[1] and (store is None or _counts(store, w, path))]
    if inside:
        return max(inside, key=lambda w: w[0])[2]
    return Origin(YOU, b.get("ts", 0.0))


def _carry(old_lines: list, old_origins: list, new_lines: list, origin: Origin) -> list:
    """Lines kept from the old version keep their origin; every other line gets origin."""
    out = [origin] * len(new_lines)
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for i, j, n in sm.get_matching_blocks():
        out[j:j + n] = old_origins[i:i + n]
    return out


def blame(store: Store, path: str, working: bytes | None) -> list:
    """[(line_bytes, Origin)] for the file as it is now (working), or as of the last snapshot when
    working is None. Reads snapshot contents, so it runs under the store lock (see undo.plan)."""
    with store.lock():
        recs = [r for r in store.records() if r.get("tree")]
        all_turns = undo.turns(store)
        shas = _versions(store, recs, path) if recs else []
        blobs = _contents(store, {s for s in shas if s})
    if not any(shas):
        raise NotRecorded(path)
    windows = _windows(all_turns)
    lines, origins = [], []
    prev_sha = None
    for i, sha in enumerate(shas):
        if i and sha == prev_sha:
            continue
        new = blobs[sha].splitlines(keepends=True) if sha else []
        origin = Origin(BEFORE) if i == 0 else _origin(windows, recs[i - 1], recs[i], path, store)
        origins = _carry(lines, origins, new, origin)
        lines, prev_sha = new, sha
    if working is not None:
        now = working.splitlines(keepends=True)
        if now != lines:
            origins = _carry(lines, origins, now, Origin(UNSAVED, time.time()))
            lines = now
    return list(zip(lines, origins, strict=True))
