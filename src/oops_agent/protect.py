"""`oops protect`: opt-in snapshots of files oops otherwise skips (ignored files, secrets, big files).

Nothing is protected by default. The patterns live in the project's store folder (protect.json),
never in the project. A protected file goes through the same snapshots, planner and apply as any
other file; its copies sit unencrypted in the private store (folder 0700, files owner-only) and
`forget()` deletes every one of them.

A pattern is written like a .gitignore line, without negation:
  .env, *.db    a name: matches at any depth, but is not searched for inside folders the project
                ignores (node_modules/, data/), so hooks don't walk them on every tool call
  data/         a folder: everything in it, ignored or not
  data/*.db     a path from the project root; this one does look inside an ignored data/
SQLite keeps recent writes beside the database, so X-wal and X-journal are protected with X.
"""
import fnmatch
import json
import os
import re
import tempfile
import time
from pathlib import Path

MAX_FILE_BYTES = int(os.environ.get("OOPS_PROTECT_MAX_FILE_MB", "50")) * 1024 * 1024
SIBLINGS = ("-wal", "-journal")


def clean(pattern: str) -> str:
    """The pattern as stored, or ValueError saying why it can't be protected."""
    p = pattern.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    body = p.strip("/")
    parts = body.split("/")
    if not body or body in ("*", "**", ".") or set(parts) <= {"*", "**"}:
        raise ValueError("%r would protect everything; name the files or folders" % pattern)
    if p.startswith("!"):
        raise ValueError("%r: negated patterns aren't supported" % pattern)
    if ".." in parts or p.startswith("~") or "\n" in p or "\0" in p:
        raise ValueError("%r: patterns are relative to the project root" % pattern)
    if ".git" in parts:
        raise ValueError("%r: a .git folder is never snapshotted" % pattern)
    return p


def _regex(pattern: str):
    dir_only = pattern.endswith("/")
    body = pattern.strip("/")
    out = "" if ("/" in body or pattern.startswith("/")) else "(?:.*/)?"  # a bare name matches at any depth
    i = 0
    while i < len(body):
        c = body[i]
        if body.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if body.startswith("**", i):
            out += ".*"
            i += 2
            continue
        j = body.find("]", i + 2) if c == "[" else -1
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif j > 0:
            inner = body[i + 1:j]
            neg = inner[:1] in ("!", "^")
            out += "[%s%s]" % ("^" if neg else "", inner[neg:].replace("\\", "\\\\").replace("[", "\\["))
            i = j
        else:
            out += re.escape(c)
        i += 1
    return re.compile(out + ("/.*" if dir_only else "(?:/.*)?") + r"\Z", re.S)


class Protect:
    def __init__(self, path: Path):
        self.path = path
        self.patterns: dict = {}  # pattern -> when it was added
        self.paths: set = set()  # every file saved because of a pattern (what forget() must delete)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.patterns = {str(k): float(v) for k, v in data.get("patterns", {}).items()}
            self.paths = set(data.get("paths", []))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        self.max_bytes = MAX_FILE_BYTES
        self._rx = {p: _regex(p) for p in self.patterns}

    def add(self, pattern: str) -> None:
        self.patterns.setdefault(pattern, time.time())
        self._rx[pattern] = _regex(pattern)

    def remove(self, pattern: str) -> None:
        del self.patterns[pattern]
        del self._rx[pattern]

    def save(self) -> None:
        if not self.patterns and not self.paths:
            self.path.unlink(missing_ok=True)  # back to "nothing protected": hooks don't even load this module
            return
        fd, tmp = tempfile.mkstemp(prefix=".protect.", dir=self.path.parent)  # created 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"patterns": self.patterns, "paths": sorted(self.paths)}, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _matching(self, path: str) -> list:
        if ".git" in path.split("/"):
            return []
        names = [path] + [path[: -len(s)] for s in SIBLINGS if path.endswith(s)]
        return [p for p, rx in self._rx.items() if any(rx.match(n) for n in names)]

    def matches(self, path: str) -> bool:
        """Is this project-relative file (or, ending in "/", this folder) protected?"""
        return bool(self._matching(path))

    def since(self, path: str) -> float:
        """When this file became protected (0 if it isn't)."""
        return min((self.patterns[p] for p in self._matching(path)), default=0.0)

    def _reaches_into(self, folder: str) -> bool:
        """Does a pattern written as a path name something inside this folder?"""
        parts = folder.split("/")
        for p in self.patterns:
            body = p.strip("/")
            if "/" not in body and not p.startswith("/"):
                continue
            segs = body.split("/")
            for i, d in enumerate(parts):
                if i >= len(segs):
                    break
                if segs[i] == "**":
                    return True
                if not fnmatch.fnmatchcase(d, segs[i]):
                    break
            else:
                if len(segs) > len(parts):
                    return True
        return False

    def candidates(self, root: Path, skipped: list) -> list:
        """The protected files among what a snapshot skipped. `skipped` is git's list of ignored
        paths, where a wholly ignored folder is one entry ("node_modules/"): it is only walked
        when a pattern protects it or names a path inside it."""
        out = []
        for n in skipped:
            if not n.endswith("/"):
                if self.matches(n):
                    out.append(n)
                continue
            whole = self.matches(n)
            if whole or self._reaches_into(n[:-1]):
                out += [f for f in _walk(root, n[:-1]) if whole or self.matches(f)]
        return [n for n in out if "\n" not in n and "\r" not in n]


def _walk(root: Path, folder: str):
    """Files under a folder, as project paths. Nested git repos are left out, as everywhere in oops."""
    for dirpath, dirnames, filenames in os.walk(root / folder):
        if ".git" in dirnames or ".git" in filenames:
            dirnames[:] = []
            continue
        rel = Path(dirpath).relative_to(root).as_posix()
        links = [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
        for name in [*filenames, *links]:
            yield "%s/%s" % (rel, name)


def forget(store, paths: list) -> tuple:
    """Delete every stored copy of these files: out of the index, out of every snapshot, then out
    of the object database. Call it under the store lock. Returns (versions deleted, versions kept
    because a file that is still snapshotted has the very same content)."""
    from .store import StoreError, git
    paths = [p for p in paths if "\n" not in p]  # candidates() never saves such a name
    if not paths or not store.exists():
        return 0, 0
    env = {"GIT_DIR": str(store.gitdir), "GIT_LITERAL_PATHSPECS": "1"}
    spec = "\0".join(paths).encode("utf-8", "surrogateescape")
    rm = ["update-index", "--force-remove", "-z", "--stdin"]
    git(rm, env=store.env, input=spec, check=False)
    records = store.records()
    trees = sorted({r["tree"] for r in records if r.get("tree")})
    asked = [(t, p) for t in trees for p in paths]
    found = git(["cat-file", "--batch-check=%(objectname) %(objecttype)"], env=env,
                input="".join("%s:%s\n" % a for a in asked).encode("utf-8", "surrogateescape")).stdout.decode().splitlines()
    shas, rewrite = set(), {}
    for (tree, _path), line in zip(asked, found, strict=True):
        sha, _, kind = line.partition(" ")
        if kind == "blob":
            shas.add(sha)
            rewrite[tree] = None
    scratch = store.dir / "forget-index"
    for tree in rewrite:
        tmp_env = dict(env, GIT_INDEX_FILE=str(scratch), GIT_WORK_TREE=str(store.root))
        git(["read-tree", tree], env=tmp_env)
        git(rm, env=tmp_env, input=spec)
        rewrite[tree] = git(["write-tree"], env=tmp_env).stdout.decode().strip()
    scratch.unlink(missing_ok=True)
    if rewrite:
        refs = ""
        for r in records:
            if r.get("tree") in rewrite:
                r["tree"] = rewrite[r["tree"]]
                if "commit" in r:
                    r["commit"] = r["tree"]
                refs += "update refs/oops/%d %s\n" % (r["id"], r["tree"])
        tmp = store.log_path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        os.replace(tmp, store.log_path)
        git(["update-ref", "--stdin"], env=env, input=refs.encode())
    listing = "".join(s + "\n" for s in sorted(shas)).encode()

    def present(where: dict) -> set:
        r = git(["cat-file", "--batch-check=%(objectname) %(objecttype)"], input=listing, check=False, **where)
        return {ln.split(" ")[0] for ln in r.stdout.decode().splitlines() if not ln.endswith(" missing")}

    for attempt in range(5):  # a maintenance gc running right now makes ours step aside: wait for it
        git(["gc", "-q", "--prune=now"], env=env, check=False)
        left = present({"env": env})
        reach = git(["rev-list", "--all", "--objects"], env=env).stdout.decode() if left else ""
        stray = left - {ln.split(" ", 1)[0] for ln in reach.splitlines()}
        if stray and store.borrowing():  # the project's own git holds these bytes (it tracks the file): not our copy
            stray -= present({"cwd": store.root})
        if not stray:
            return len(shas - left), len(left)
        time.sleep(attempt + 1)
    raise StoreError("%d stored copies are out of every snapshot but still on disk in %s; the daily "
                     "maintenance deletes them (or `oops maintain`, an hour from now)" % (len(stray), store.gitdir))
