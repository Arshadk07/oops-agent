"""The snapshot store: a private git database per project, outside the project.

Every snapshot runs git with three variables pointing at our own folder:
GIT_DIR (the object database), GIT_INDEX_FILE (the staging file) and GIT_WORK_TREE (the
project). The project's own .git, index, branches and stash are never read for writing and
never changed.
"""
import contextlib
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Never captured, even when a project tracks them. Keys and credentials must not end up in a
# second, unencrypted copy of the project.
SECRET_PATTERNS = (
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    ".env", ".env.*", "!.env.example", "!.env.sample", "!.env.template",
    ".aws/", ".ssh/", ".gnupg/", ".kube/", ".netrc", ".npmrc", ".pypirc", ".envrc",
    "credentials*.json", "*service-account*.json", "kubeconfig", "*.tfstate", "*.tfstate.*", "*.tfvars",
    "*.sqlite-wal", "*.sqlite-shm",
)
# Store bytes exactly as they are on disk: no LFS or other clean filters, no line-ending changes.
RAW_ATTRIBUTES = "* -text -filter -ident -working-tree-encoding\n"
MAX_FILE_BYTES = int(os.environ.get("OOPS_MAX_FILE_MB", "5")) * 1024 * 1024
LOCK_WAIT_S = float(os.environ.get("OOPS_LOCK_WAIT", "8"))
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
IDENTITY = {"GIT_AUTHOR_NAME": "oops", "GIT_AUTHOR_EMAIL": "oops@localhost",
            "GIT_COMMITTER_NAME": "oops", "GIT_COMMITTER_EMAIL": "oops@localhost"}


def remove_file(path) -> None:
    """Delete a file. Windows refuses to delete a read-only one (git's objects are), so clear that first."""
    try:
        os.unlink(path)
    except PermissionError:
        if sys.platform != "win32" or os.path.islink(path):  # never change permissions through a link
            raise
        os.chmod(path, 0o600)
        os.unlink(path)


class StoreError(Exception):
    pass


def home() -> Path:
    """Where every project's snapshots live."""
    if os.environ.get("OOPS_HOME"):
        return Path(os.environ["OOPS_HOME"])
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "oops-agent"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "oops-agent"


def _git_exe() -> str:
    """/usr/bin/git on macOS is an xcrun shim that costs ~4 ms per call; call the real binary."""
    if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
        try:
            dev = os.environ.get("DEVELOPER_DIR") or os.readlink("/var/db/xcode_select_link")
            real = os.path.join(dev, "usr", "bin", "git")
            if os.access(real, os.X_OK):
                return real
        except OSError:
            pass
    return "git"


GIT = _git_exe()


def git(args, env=None, cwd=None, input=None, check=True) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CEILING_DIRECTORIES"):
        full.pop(k, None)  # a hook inherits the agent's environment: start clean
    full.update(env or {})
    r = subprocess.run([GIT, *args], env=full, cwd=cwd, input=input, capture_output=True)
    if check and r.returncode != 0:
        raise StoreError("git %s failed: %s" % (args[0], r.stderr.decode(errors="replace").strip()))
    return r


_EXCLUDE: dict = {}  # root -> the project's info/exclude, learnt by the same rev-parse


def project_root(cwd: str) -> Path | None:
    """The git work tree containing cwd. Only git projects are snapshotted: a folder like ~ could
    hold anything, and copying it is never what someone wants."""
    r = git(["rev-parse", "--show-toplevel", "--path-format=absolute", "--git-path", "info/exclude"],
            cwd=cwd, check=False)
    if r.returncode != 0:
        return None
    top, _, exclude = r.stdout.decode().strip().partition("\n")
    root = Path(top).resolve()
    _EXCLUDE[root] = Path(exclude)
    if root == Path.home().resolve() or root.parent == root:
        return None
    return root


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        key = hashlib.sha256(str(self.root).encode()).hexdigest()[:16]
        self.dir = home() / ("%s-%s" % (self.root.name[:40], key))
        self.gitdir = self.dir / "git"
        self.index = self.dir / "index"
        self.log_path = self.dir / "log.jsonl"
        self.state_dir = self.dir / "sessions"
        self.big_path = self.dir / "too-big.json"
        self.protect_path = self.dir / "protect.json"

    # ------------------------------------------------------------------ setup

    @property
    def env(self) -> dict:
        return {"GIT_DIR": str(self.gitdir), "GIT_WORK_TREE": str(self.root),
                "GIT_INDEX_FILE": str(self.index), "GIT_LITERAL_PATHSPECS": "1", **IDENTITY}

    def exists(self) -> bool:
        return (self.gitdir / "HEAD").exists()

    def ensure(self) -> bool:
        """Create the store if needed. Returns True when it was just created."""
        if self.exists():
            return False
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        git(["init", "-q", "--bare", str(self.gitdir)])
        for k, v in (("core.autocrlf", "false"), ("core.safecrlf", "false"), ("core.fileMode", "true"),
                     ("core.symlinks", "true"), ("core.untrackedCache", "true"), ("gc.auto", "0"),
                     ("core.bigFileThreshold", "1m"), ("index.skipHash", "true"), ("advice.addEmbeddedRepo", "false"),
                     ("core.sharedRepository", "0600")):  # objects readable by their owner only
            git(["config", k, v], env={"GIT_DIR": str(self.gitdir)})
        info = self.gitdir / "info"
        info.mkdir(exist_ok=True)
        (info / "attributes").write_text(RAW_ATTRIBUTES, newline="\n")
        (self.dir / "meta.json").write_text(json.dumps({"root": str(self.root), "created": time.time()}))
        self.state_dir.mkdir(exist_ok=True)
        return True

    def _sync_excludes(self) -> None:
        """Ignore what the project ignores (.gitignore files are read from the tree by git itself;
        .git/info/exclude lives in the project's git folder, so copy it), plus secrets, plus files
        we skipped for size."""
        parts = ["# managed by oops", *SECRET_PATTERNS]
        exclude = self._project_exclude()
        if exclude and exclude.exists():
            parts.append(exclude.read_text(errors="replace"))
        parts += ["/" + _glob_escape(n) for n in sorted(self._big()["now"]) if "\n" not in n and "\r" not in n]
        text = "\n".join(parts) + "\n"
        path = self.gitdir / "info" / "exclude"
        if not path.exists() or path.read_text() != text:
            path.write_text(text, newline="\n")

    def _project_gitdir(self) -> Path | None:
        r = git(["rev-parse", "--absolute-git-dir"], cwd=self.root, check=False)
        return Path(r.stdout.decode().strip()) if r.returncode == 0 else None

    def _project_exclude(self) -> Path | None:
        """The project's info/exclude. In a linked worktree it lives in the main repo's git folder."""
        if self.root in _EXCLUDE:
            return _EXCLUDE[self.root]
        r = git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], cwd=self.root, check=False)
        return Path(r.stdout.decode().strip()) if r.returncode == 0 else None

    def seed(self) -> bool:
        """Make the first snapshot fast: borrow the project's index (its file-timestamp cache) and
        read the blobs it names from the project's object database. `maintain()` copies those
        blobs in afterwards, so later changes to the project's own git can't break a snapshot."""
        own = self._project_gitdir()
        if not own or self.index.exists():
            return False
        common = Path(git(["rev-parse", "--path-format=absolute", "--git-common-dir"],
                          cwd=self.root).stdout.decode().strip())
        for key in ("extensions.partialclone", "core.sparseCheckout", "index.sparse"):
            cfg = git(["config", "--bool", "--get", key], cwd=self.root, check=False)
            if cfg.returncode == 0 and cfg.stdout.decode().strip() != "false":
                return False  # partial clones have missing blobs; sparse indexes hold folders, not files
        if not (own / "index").exists() or list(own.glob("sharedindex.*")):
            return False  # split indexes don't copy cleanly
        (self.gitdir / "objects" / "info").mkdir(parents=True, exist_ok=True)
        (self.gitdir / "objects" / "info" / "alternates").write_text(str(common / "objects") + "\n", newline="\n")
        shutil.copyfile(own / "index", self.index)
        self._clean_seeded_index()
        return True

    def _clean_seeded_index(self) -> None:
        """The borrowed index carries the project's own choices, which must not leak into ours:
        files marked assume-unchanged or skip-worktree would never be re-read (so an agent's edit
        to them would go unseen), and tracked secrets would be copied despite SECRET_PATTERNS."""
        listed = git(["ls-files", "-v", "-z"], env=self.env).stdout.decode("utf-8", "surrogateescape")
        flagged = [e[2:] for e in listed.split("\0") if len(e) > 2 and (e[0].islower() or e[0] == "S")]
        if flagged:
            paths = "\0".join(flagged).encode("utf-8", "surrogateescape")
            for flag in ("--no-assume-unchanged", "--no-skip-worktree"):  # git applies only one per call
                git(["update-index", flag, "-z", "--stdin"], env=self.env, input=paths)
        patterns = self.dir / "secret-patterns"
        patterns.write_text("\n".join(SECRET_PATTERNS) + "\n", newline="\n")
        secret = git(["ls-files", "-c", "-i", "-z", "--exclude-from=%s" % patterns], env=self.env).stdout
        if secret.strip(b"\0"):
            git(["rm", "-q", "--cached", "--ignore-unmatch", "--pathspec-from-file=-", "--pathspec-file-nul"],
                env=self.env, input=secret)

    def borrowing(self) -> bool:
        return (self.gitdir / "objects" / "info" / "alternates").exists()

    # ------------------------------------------------------------------ lock

    def lock(self):
        return _Lock(self.dir / "lock")

    # ------------------------------------------------------------------ snapshots

    def snapshot(self, record: dict) -> dict:
        """Record the project as it is now. Returns the log record with its commit."""
        start = time.monotonic()
        created = self.ensure()
        if created:
            self.seed()
        self._clear_stale_git_lock()
        prot = self.protected()
        self._recheck_big_files(prot)
        self._sync_excludes()
        git(["add", "-A", "--ignore-errors", "."], env=self.env, cwd=self.root, check=False)
        self._drop_unwanted(prot)
        if prot:
            self._add_protected(prot)
        tree = git(["write-tree"], env=self.env).stdout.decode().strip()
        # the ref points at the tree itself: diff-tree, cat-file and rev-list take a tree as well as a
        # commit, and dropping the ref still frees it. "commit" stays in the record for old readers.
        rec = dict(record, id=self._next_id(), ts=time.time(), tree=tree, commit=tree,
                   ms=round((time.monotonic() - start) * 1000))
        self._set_ref(rec["id"], tree)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def _set_ref(self, n: int, sha: str) -> None:
        refs = self.gitdir / "refs" / "oops"
        if (self.gitdir / "reftable").exists():  # not the files backend: let git write it
            git(["update-ref", "refs/oops/%d" % n, sha], env=self.env)
            return
        refs.mkdir(parents=True, exist_ok=True)
        tmp = refs / ("%d.lock" % n)
        tmp.write_text(sha + "\n", newline="\n")
        os.replace(tmp, refs / str(n))

    def _clear_stale_git_lock(self) -> None:
        """A snapshot killed half-way (the agent's hook timeout) leaves git's index.lock behind, and
        every later snapshot would fail on it. We hold our own lock, so no other writer is running."""
        lock = self.dir / "index.lock"
        try:
            if time.time() - lock.stat().st_mtime > 2:
                lock.unlink()
        except FileNotFoundError:
            pass

    # Files over the size cap are left out. "now" holds the ones currently too big (excluded, so
    # they aren't hashed on every snapshot); "ever" remembers every path that was too big at some
    # point, because its earlier content was never captured and can't be put back.
    def _big(self) -> dict:
        try:
            data = json.loads(self.big_path.read_text())
            return {"now": set(data.get("now", [])), "ever": set(data.get("ever", []))}
        except (OSError, ValueError):
            return {"now": set(), "ever": set()}

    def _save_big(self, big: dict) -> None:
        self.big_path.write_text(json.dumps({k: sorted(v) for k, v in big.items()}))

    def was_too_big(self, path: str) -> bool:
        return path in self._big()["ever"]

    def _recheck_big_files(self, prot=None) -> None:
        big = self._big()
        shrunk = set()
        for n in big["now"]:
            try:
                if (self.root / n).stat().st_size <= (prot.max_bytes if prot and prot.matches(n) else MAX_FILE_BYTES):
                    shrunk.add(n)
            except OSError:
                shrunk.add(n)
        if shrunk:
            big["now"] -= shrunk
            self._save_big(big)

    def protected(self):
        """The project's `oops protect` settings, or None when nothing is protected (the usual case:
        then a snapshot pays one failed stat for the feature)."""
        if not self.protect_path.exists():
            return None
        from .protect import Protect
        return Protect(self.protect_path)

    def _add_protected(self, prot) -> None:
        """Put the protected files this snapshot skipped (ignored, secret) into it after all. Once in
        our index they are tracked: `git add -A` picks up their later changes and deletions itself."""
        r = git(["ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"], env=self.env, cwd=self.root, check=False)
        skipped = [n for n in r.stdout.decode("utf-8", "surrogateescape").split("\0") if n]
        big = self._big()
        add, too_big = [], []
        for n in prot.candidates(self.root, skipped):
            try:
                size = os.lstat(self.root / n).st_size
            except OSError:
                continue
            (too_big if size > prot.max_bytes else add).append(n)
        if set(too_big) - big["now"]:
            big["now"].update(too_big)
            big["ever"].update(too_big)
            self._save_big(big)
        if add:
            git(["add", "-f", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul"], env=self.env,
                cwd=self.root, input="\0".join(add).encode("utf-8", "surrogateescape"), check=False)
            if not set(add) <= prot.paths:
                prot.paths.update(add)
                prot.save()

    def _drop_unwanted(self, prot=None) -> None:
        """Take out of this snapshot what must not be in it: secrets (a project's .gitignore can
        re-include them with `!`, overriding our exclude file) and files over the size cap. Files
        under `oops protect` stay, up to their own larger cap."""
        last = self.last()
        base = last["tree"] if last else EMPTY_TREE
        r = git(["diff-index", "--cached", "--name-only", "-z", "--diff-filter=AM", "--no-renames", base],
                env=self.env, check=False)
        names = [n for n in r.stdout.decode(errors="surrogateescape").split("\0") if n]
        kept = {n for n in names if prot and prot.matches(n)}
        if not kept <= (prot.paths if prot else kept):  # `git add -A` took these itself (not ignored, or
            prot.paths.update(kept)  # re-included by the project): `oops protect --remove` must find them too
            prot.save()
        secrets = [n for n in names if is_secret(n) and n not in kept]
        if secrets:
            staged = git(["ls-files", "-s", "-z", "--", *secrets], env=self.env, check=False).stdout
            shas = {e.split()[1].decode() for e in staged.split(b"\0") if e}
            git(["rm", "-q", "--cached", "--ignore-unmatch", "--", *secrets], env=self.env, check=False)
            self._purge_blobs(shas)
        found = []
        for n in names:
            if n in secrets:
                continue
            try:
                if (self.root / n).stat().st_size > (prot.max_bytes if n in kept else MAX_FILE_BYTES):
                    found.append(n)
            except OSError:
                pass
        if found:
            git(["rm", "-q", "--cached", "--ignore-unmatch", "--", *found], env=self.env, check=False)
            big = self._big()
            big["now"].update(found)
            big["ever"].update(found)
            self._save_big(big)

    def _purge_blobs(self, shas: set) -> None:
        """`git add` already wrote these secrets' contents into the store; delete those objects now,
        unless the same bytes are also a file we keep (the empty file's blob is everyone's)."""
        if not shas:
            return
        kept = git(["ls-files", "-s", "-z"], env=self.env, check=False).stdout
        used = {e.split()[1].decode() for e in kept.split(b"\0") if e}
        reach = git(["rev-list", "--all", "--objects"], env={"GIT_DIR": str(self.gitdir)}, check=False).stdout.decode()
        used |= {ln.split(" ", 1)[0] for ln in reach.splitlines()}
        for sha in shas - used:
            loose = self.gitdir / "objects" / sha[:2] / sha[2:]
            with contextlib.suppress(OSError):
                remove_file(loose)

    def _next_id(self) -> int:
        last = self.last()
        return (last["id"] + 1) if last else 1

    # ------------------------------------------------------------------ log

    def records(self) -> list:
        if not self.log_path.exists():
            return []
        out = []
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        return out

    def last(self) -> dict | None:
        if not self.log_path.exists():
            return None
        with open(self.log_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            lines = f.read().decode("utf-8", errors="replace").strip().splitlines()
        for line in reversed(lines):
            try:
                return json.loads(line)
            except ValueError:
                continue
        return None

    # ------------------------------------------------------------------ maintenance

    def maintain(self, keep_days: float = 7.0) -> str:
        """Copy borrowed objects in, drop turns older than keep_days, compact.

        Call it without holding the lock: the slow parts (repack, gc) run beside the hooks, which
        git allows, and only the short edits to the log and refs take the lock."""
        notes = []
        env = {"GIT_DIR": str(self.gitdir)}
        alt = self.gitdir / "objects" / "info" / "alternates"
        lost = {}
        if alt.exists():
            # the project's own git may have pruned a borrowed object before we copied it. repack
            # can't run past a missing object, so find those first and say so instead of retrying
            # in silence until an undo trips over it
            lost = self._rebuild_lost(self._missing(env))
        if alt.exists() and not lost:
            # -A keeps unreachable packed objects (loose) instead of dropping them, so an object a
            # snapshot running right now is about to reference can't vanish under it
            git(["repack", "-A", "-d", "-q"], env=env)
        with self.lock():
            self._write_lost(lost)
            if lost:
                names = sorted(set(lost.values()) - {""})
                notes.append("%d file version(s) were removed from the project's git before they were copied "
                             "and can't be restored: %s" % (len(lost), ", ".join(names) or "(unnamed)"))
            elif alt.exists():
                saved = alt.read_text()
                alt.unlink()
                ok = git(["fsck", "--connectivity-only", "--no-dangling"], env=env, check=False)
                if ok.returncode != 0:
                    alt.write_text(saved, newline="\n")  # something still needs the project's objects; keep borrowing
                    notes.append("still reading some objects from the project's git")
                else:
                    notes.append("snapshots are self-contained")
            dropped = self._drop_old_turns(time.time() - keep_days * 86400)
            if dropped:
                notes.append("removed %d snapshots older than %g days" % (dropped, keep_days))
        git(["gc", "-q", "--prune=1.hour.ago"], env=env, check=False)
        (self.dir / "maintained").write_text(str(time.time()))
        return "; ".join(notes) or "nothing to do"

    def lost(self) -> dict:
        """{object id: path} of file versions a snapshot needs that no longer exist anywhere: the
        project's git removed them before the first maintenance copied them in."""
        try:
            data = json.loads((self.dir / "lost-objects.json").read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_lost(self, lost: dict) -> None:
        path = self.dir / "lost-objects.json"
        if lost:
            path.write_text(json.dumps(lost, ensure_ascii=False, sort_keys=True))
        else:
            path.unlink(missing_ok=True)

    def _missing(self, env: dict) -> dict:
        """Objects the snapshots reach that are in neither our store nor the project's git, as
        {object id: [paths]}: every path in one snapshot that held it, or [] when it isn't a file
        or can't be named."""
        out = git(["fsck", "--connectivity-only", "--no-dangling"], env=env, check=False)
        ids = set()
        for line in (out.stdout + out.stderr).decode(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[0] == "missing":
                ids.add(parts[2])
        found = {i: [] for i in ids}
        left = set(ids)
        for tree in dict.fromkeys(r.get("tree") or r.get("commit") for r in self.records()):
            if not left:
                break
            if not tree:
                continue
            listed = git(["ls-tree", "-r", "-z", "--full-tree", tree], env=env, check=False)
            if listed.returncode != 0:
                continue  # a tree object itself is among the missing
            here = set()
            for entry in listed.stdout.decode("utf-8", "surrogateescape").split("\0"):
                meta, _, name = entry.partition("\t")
                sha = meta.split()[-1] if meta else ""
                if sha in left:  # the same contents can sit at several paths (empty files, copies)
                    found[sha].append(name)
                    here.add(sha)
            left -= here
        return found

    def _rebuild_lost(self, lost: dict) -> dict:
        """Write back any lost version that a file on disk still has the exact contents of.
        Returns what is still lost, as {object id: first path}."""
        still = {}
        for sha, names in lost.items():
            if not any(self._rewrite(sha, name) for name in names):
                still[sha] = names[0] if names else ""
        return still

    def _rewrite(self, sha: str, name: str) -> bool:
        """Store the file's present contents if they are the lost version `sha`."""
        target = self.root / name
        if target.is_symlink():  # git keeps a link as a blob holding its target
            data = os.fsencode(os.readlink(target)).replace(os.sep.encode(), b"/")
            return self._hash_matches(sha, ["--stdin"], self.env, data)
        if not target.is_file():
            return False
        args = ["--path=" + name, "--", str(target)]
        if self._hash_matches(sha, args, self.env):
            return True
        # the borrowed version was written by the project's git, which may store CRLF files as LF
        # (core.autocrlf, text attributes); ours stores files raw. Convert here instead of asking
        # git to under the project's settings: those can name filter commands, and nothing from
        # the project's config may run in this background pass.
        try:
            if target.stat().st_size > 64 * 1024 * 1024:
                return False
            data = target.read_bytes()
        except OSError:
            return False
        return b"\r\n" in data and self._hash_matches(sha, ["--stdin"], self.env, data.replace(b"\r\n", b"\n"))

    def _hash_matches(self, sha: str, args: list, env: dict, data: bytes = None) -> bool:
        same = git(["hash-object", *args], env=env, cwd=self.root, input=data, check=False)
        if same.returncode != 0 or same.stdout.decode().strip() != sha:
            return False
        return git(["hash-object", "-w", *args], env=env, cwd=self.root, input=data, check=False).returncode == 0

    def _drop_old_turns(self, cutoff: float) -> int:
        """Drop whole turns that ended before cutoff (half a turn can't be undone). Under the lock."""
        recs = self.records()
        last_ts = {}
        for r in recs:
            k = (r.get("agent"), r.get("session"), r.get("turn"), r.get("event") == "start" and r.get("id"))
            last_ts[k] = max(last_ts.get(k, 0), r.get("ts", 0))
        keep = [r for r in recs if last_ts[(r.get("agent"), r.get("session"), r.get("turn"),
                                           r.get("event") == "start" and r.get("id"))] >= cutoff
                or r is recs[-1]]  # the newest snapshot holds the objects our index points to
        if len(keep) == len(recs):
            return 0
        kept_ids = {r["id"] for r in keep}
        gone = "".join("delete refs/oops/%d\n" % r["id"] for r in recs if r["id"] not in kept_ids)
        git(["update-ref", "--stdin"], env={"GIT_DIR": str(self.gitdir)}, input=gone.encode(), check=False)
        tmp = self.log_path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep), encoding="utf-8")
        os.replace(tmp, self.log_path)
        return len(recs) - len(keep)

    def size_bytes(self) -> int:
        total = 0
        for p in self.dir.rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
        return total


_SECRET_DIRS = {p.rstrip("/") for p in SECRET_PATTERNS if p.endswith("/")}
_SECRET_FILES = [p for p in SECRET_PATTERNS if not p.endswith("/") and not p.startswith("!")]
_SECRET_OK = {p[1:] for p in SECRET_PATTERNS if p.startswith("!")}


def is_secret(path: str) -> bool:
    parts = path.split("/")
    if any(d in _SECRET_DIRS for d in parts[:-1]):
        return True
    name = parts[-1]
    return name not in _SECRET_OK and any(fnmatch.fnmatchcase(name, p) for p in _SECRET_FILES)


def _glob_escape(name: str) -> str:
    return "".join("\\" + c if c in "*?[]!#\\ " else c for c in name)


class _Lock:
    """One writer per store at a time (parallel tool calls fire hooks at the same moment).

    An OS file lock, not a lock file: the kernel releases it when the holder exits or is killed,
    so there is no stale lock to detect and nothing a waiter could wrongly take over."""

    def __init__(self, path: Path):
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                _lock_fd(self.fd)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    os.close(self.fd)
                    self.fd = None
                    raise StoreError("another snapshot is still running (lock %s)" % self.path) from None
                time.sleep(0.02)

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                _unlock_fd(self.fd)
            finally:
                os.close(self.fd)
                self.fd = None


if sys.platform == "win32":
    import msvcrt

    def _lock_fd(fd):
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fd):
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_fd(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_fd(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)
