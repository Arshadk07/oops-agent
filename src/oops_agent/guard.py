"""`oops guard`: make the agent ask you before a shell command oops could not undo.

oops restores files inside the project. It cannot take back a forced push, a dropped table, a
destroyed cloud resource, or a file deleted outside the project. With guard on (it is off by
default), the pre-tool hook answers "ask" for the short list of such commands below, and the
agent shows its own confirmation prompt. Guard never denies anything, and a command it can't
parse gets no opinion: the tool call goes ahead exactly as if guard were off.

The command is read, never run: check() only splits it the way a shell would (quotes, `&&`, `;`,
pipes, `$(...)` and backticks (also inside double quotes), heredocs, `sudo`/`env` prefixes,
`bash -c '...'`) and looks at the words.
"""
import os
import re
import tempfile

SEPARATORS = (";", ";;", "&&", "||", "|", "|&", "&", "\n", "(", ")", "`")
REDIRECTS = (">", ">>", "<", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>")
OPS = sorted({*SEPARATORS, *REDIRECTS, "<<", "<<-"} - {"\n"}, key=len, reverse=True)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
KEYWORDS = ("if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "fi", "done")
# commands that run another command, and their options that take a value
WRAPPERS = {"sudo": ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t"), "doas": ("-u", "-C"),
            "env": ("-u", "-C"), "command": (), "builtin": (), "exec": ("-a",), "nohup": (), "nice": ("-n",),
            "ionice": ("-c", "-n"), "timeout": ("-s", "-k"), "stdbuf": ("-i", "-o", "-e"),
            "xargs": ("-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "-J", "-R")}
SHELLS = ("bash", "sh", "zsh", "dash", "ksh", "fish")
SQL_CLIENTS = ("psql", "mysql", "mariadb", "sqlite3")
DESTRUCTIVE_SQL = re.compile(r"\b(drop\s+(table|database|schema)|truncate)\b", re.I)
DEVICE = re.compile(r"/dev/(r?disk|sd|hd|vd|xvd|nvme|mmcblk|mapper/|dm-)")
MAX_DEPTH = 3


class Unparsed(Exception):
    """The command isn't something this module can split with confidence: no opinion."""


def tokens(text: str) -> list:
    """Split a shell command line into ("w", word), ("op", operator) and ("doc", heredoc body).
    Quotes are removed, so a word is what the command would receive (variables left as written)."""
    out, pending, word, i, n = [], [], None, 0, len(text)

    def end():
        nonlocal word
        if word is not None:
            out.append(("w", word))
            word = None

    while i < n:
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] != "\n":  # backslash-newline joins two lines
                word = (word or "") + text[i + 1:i + 2]
            i += 2
        elif c == "'":
            # $'...': a quoted string where \' doesn't end it (the $ must be a bare one, right before)
            if word is not None and word.endswith("$") and text[i - 1:i] == "$" and text[max(i - 2, 0):i - 1] not in ("\\", "$"):
                j, buf = i + 1, ""
                while j < n and text[j] != "'":
                    if text[j] == "\\" and j + 1 < n:
                        j += 1
                    buf += text[j]
                    j += 1
                if j >= n:
                    raise Unparsed
                word = word[:-1] + buf
            else:
                j = text.find("'", i + 1)
                if j < 0:
                    raise Unparsed
                word = (word or "") + text[i + 1:j]
            i = j + 1
        elif c == '"':
            word = (word or "").removesuffix("$")  # and so is $"..."
            j, buf = i + 1, ""
            while j < n and text[j] != '"':
                if text[j] == "\\" and text[j + 1:j + 2] in ('"', "\\", "$", "`", "\n"):
                    buf += text[j + 1].strip("\n")
                    j += 2
                else:
                    buf += text[j]
                    j += 1
            if j >= n:
                raise Unparsed
            out += [("sub", s) for s in substitutions(text[i + 1:j])]  # "$(cmd)" still runs cmd
            word = (word or "") + buf
            i = j + 1
        elif c in " \t\r":
            end()
            i += 1
        elif c == "#" and word is None:  # a comment runs to the end of the line
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == "\n":
            end()
            out.append(("op", "\n"))
            i += 1
            for delimiter, strip_tabs, slot in pending:  # heredoc bodies start on the next line
                lines = []
                while i < n:
                    j = text.find("\n", i)
                    j = n if j < 0 else j
                    line, i = text[i:j], min(j + 1, n)
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    lines.append(line)
                out[slot] = ("doc", "\n".join(lines))
            pending = []
        elif c == "(" and word is not None and word.endswith("$"):  # $(command)
            word = word[:-1] or None
            end()
            out.append(("op", "("))
            i += 1
        else:
            op = next((o for o in OPS if text.startswith(o, i)), None)
            if op is None:
                word = (word or "") + c
                i += 1
                continue
            if word is not None and word.isdigit() and op[0] in "<>":
                word = None  # the 2 of 2>/dev/null is not an argument
            end()
            i += len(op)
            if op in ("<<", "<<-"):
                m = re.match(r"""[ \t]*(?:'([^'\n]*)'|"([^"\n]*)"|\\?([^\s;&|<>()'"]+))""", text[i:])
                if not m:
                    raise Unparsed
                i += m.end()
                out.append(("doc", ""))
                pending.append((next(g for g in m.groups() if g is not None), op == "<<-", len(out) - 1))
            else:
                out.append(("op", op))
    end()
    return out


def substitutions(quoted: str) -> list:
    """The commands inside the $(...) and `...` of a double-quoted string."""
    out, i = [], 0
    while i < len(quoted):
        if quoted[i] == "\\":
            i += 2
        elif quoted.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(quoted) and depth:
                if quoted[j] == "\\":
                    j += 1
                elif quoted[j] == "'":  # a ) inside quotes doesn't close the substitution
                    k = quoted.find("'", j + 1)
                    j = len(quoted) - 1 if k < 0 else k
                else:
                    depth += {"(": 1, ")": -1}.get(quoted[j], 0)
                j += 1
            out.append(quoted[i + 2:j - 1] if not depth else quoted[i + 2:])
            i = j
        elif quoted[i] == "`":
            j = quoted.find("`", i + 1)
            j = len(quoted) if j < 0 else j
            out.append(quoted[i + 1:j])
            i = j + 1
        else:
            i += 1
    return out


class Command:
    def __init__(self, feed=None):
        self.subs: list = []  # command substitutions found inside its double-quoted words
        self.argv: list = []
        self.input: list = []  # heredocs and here-strings: text the command reads
        self.out: list = []  # files its output is redirected to
        self.feed = feed  # the command piped into this one

    def fed(self) -> list:
        """Text this command reads: its heredocs, and what `echo ... |` sends it."""
        piped = self.feed and self.feed.argv[:1] in (["echo"], ["printf"], ["cat"])
        return self.input + (self.feed.argv[1:] + self.feed.input if piped else [])


def commands(text: str) -> list:
    out, cur = [], Command()
    toks = tokens(text)
    k = 0
    while k < len(toks):
        kind, val = toks[k]
        if kind == "w":
            cur.argv.append(val)
        elif kind == "doc":
            cur.input.append(val)
        elif kind == "sub":
            cur.subs.append(val)
        elif val in REDIRECTS:
            if k + 1 < len(toks) and toks[k + 1][0] == "w":
                k += 1
                (cur.input if val == "<<<" else cur.out if ">" in val else []).append(toks[k][1])
        else:
            out.append(cur)
            cur = Command(feed=cur if val in ("|", "|&") else None)
        k += 1
    out.append(cur)
    return [c for c in out if c.argv or c.out or c.subs]


def unwrap(argv: list) -> list:
    """The command that really runs: assignments, shell keywords, sudo, env and the like taken off."""
    while argv:
        name = os.path.basename(argv[0])
        if ASSIGNMENT.match(argv[0]) or argv[0] in KEYWORDS:
            argv = argv[1:]
        elif name in WRAPPERS:
            i = 1
            while i < len(argv) and (argv[i].startswith("-") or (name == "env" and ASSIGNMENT.match(argv[i]))):
                i += 2 if argv[i] in WRAPPERS[name] else 1
                if argv[i - 1] == "--":
                    break
            argv = argv[i + (name == "timeout"):]  # timeout's first argument is the duration
        else:
            break
    return argv


def operands(args: list, valued: tuple = ()) -> list:
    """The arguments that aren't options (or an option's value)."""
    out, i = [], 0
    while i < len(args):
        if args[i] == "--":
            return out + args[i + 1:]
        if args[i].startswith("-") and len(args[i]) > 1:
            i += 2 if args[i] in valued else 1
        else:
            out.append(args[i])
            i += 1
    return out


def has(args: list, letter: str, *long: str) -> bool:
    """Is a short option (also inside a cluster like -fdx) or one of the long ones given?"""
    for a in args:
        if a == "--":
            return False
        if a.startswith("--"):
            if a.split("=")[0] in long:
                return True
        elif a.startswith("-") and letter and letter in a[1:]:
            return True
    return False


class Context:
    def __init__(self, cwd: str, root: str | None = None):
        self.cwd = os.path.realpath(cwd)  # None after a `cd` to somewhere unknown
        self.home = os.path.realpath(os.path.expanduser("~"))
        self._root = os.path.realpath(root) if root else None
        self.temp = {os.path.realpath(p) for p in (tempfile.gettempdir(), "/tmp", "/var/tmp")}
        self._start = self.cwd

    @property
    def root(self) -> str:
        """The project oops snapshots here (found when a rule first needs it: one git call)."""
        if self._root is None:
            from .store import project_root
            found = project_root(self._start)
            self._root = os.path.realpath(found) if found else self._start
        return self._root

    def locate(self, word: str):
        """The absolute path a word names, or None when only the shell could tell."""
        for var in ("${HOME}", "$HOME"):
            if word == var or word.startswith(var + "/"):
                word = "~" + word[len(var):]
        for var in ("${PWD}", "$PWD"):
            if word == var or word.startswith(var + "/"):
                word = "." + word[len(var):]
        if "$" in word or "`" in word or (word.startswith("~") and word[1:2] not in ("", "/")):
            return None
        if word.startswith("~"):
            word = self.home + word[1:]
        if not os.path.isabs(word):
            if self.cwd is None:
                return None
            word = os.path.join(self.cwd, word)
        return os.path.realpath(word)

    def beyond(self, word: str):
        """Why oops couldn't restore this path, or None when it could (or the path is unknown)."""
        p = self.locate(word)
        if p is None:
            return None
        root = self.root
        if p == root:
            return "%s is the whole project, .git included" % word
        if root.startswith(p.rstrip(os.sep) + os.sep):
            return "%s holds the whole project and more" % word
        if p.startswith(root + os.sep):
            return "%s is git's own data" % word if ".git" in p[len(root):].split(os.sep) else None
        if p == "/dev/null" or any(p == t or p.startswith(t + os.sep) for t in self.temp):
            return None
        return "%s is outside the project" % word


def _files(ctx: Context, cmd: Command, argv: list):
    for target in operands(argv[1:]):
        why = ctx.beyond(target)
        if why:
            return "`%s` here can't be undone by oops: %s" % (argv[0], why)
    return None


def _find(ctx: Context, cmd: Command, argv: list):
    args = argv[1:]
    k = next((i for i, a in enumerate(args) if a.startswith("-") or a in ("(", "!")), len(args))
    deletes = "-delete" in args or any(a in ("-exec", "-execdir", "-ok") and os.path.basename(b) in ("rm", "shred")
                                       for a, b in zip(args, args[1:], strict=False))
    filtered = not set(args[k:]) <= {"-delete", "-depth"}  # `find . -name '*.pyc' -delete` is picky; `find . -delete` isn't
    for start in (args[:k] or ["."]) if deletes else []:
        why = ctx.beyond(start)
        if why and not (filtered and ctx.locate(start) == ctx.root):
            return "`find` deleting here can't be undone by oops: %s" % why
    return None


def _git(ctx: Context, cmd: Command, argv: list):
    args = argv[1:]
    while args and args[0].startswith("-"):
        args = args[2 if args[0] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1:]
    if not args:
        return None
    sub, rest = args[0], args[1:]
    if sub == "push" and not has(rest, "n", "--dry-run"):
        if has(rest, "f", "--force", "--force-with-lease", "--mirror"):
            return "a forced `git push` overwrites commits on the remote"
        if has(rest, "d", "--delete", "--prune") or any(r[:1] in ("+", ":") for r in operands(rest, ("-o", "--push-option"))[1:]):
            return "this `git push` deletes or overwrites a branch on the remote"
    if sub == "clean" and has(rest, "f", "--force") and (has(rest, "x") or has(rest, "X")) and not has(rest, "n", "--dry-run"):
        return "`git clean -x` deletes ignored files, which oops doesn't snapshot (unless you `oops protect` them)"
    if sub == "stash" and rest[:1] in (["drop"], ["clear"]):
        return "`git stash %s` throws stashed work away, and oops doesn't snapshot git's own data" % rest[0]
    return None


def _sql(ctx: Context, cmd: Command, argv: list):
    m = DESTRUCTIVE_SQL.search("\n".join(argv[1:] + cmd.fed()))
    if not m:
        return None
    return "`%s` in %s changes a database, which oops can't restore" % (" ".join(m.group(0).upper().split()), argv[0])


def _dropdb(ctx: Context, cmd: Command, argv: list):
    return "`dropdb` deletes a database"


def _mysqladmin(ctx: Context, cmd: Command, argv: list):
    return "`mysqladmin drop` deletes a database" if "drop" in operands(argv[1:], ("-u", "-h", "-P", "-p", "-S")) else None


def _terraform(ctx: Context, cmd: Command, argv: list):
    args = argv[1:]  # terraform spells long options with one dash
    ops = operands(args)
    destroys = ops[:1] == ["destroy"] or (ops[:1] == ["apply"] and {"-destroy", "--destroy"} & set(args))
    if destroys and not {"-help", "--help", "-h"} & set(args):
        return "`%s destroy` deletes real infrastructure" % argv[0]
    return None


def _pulumi(ctx: Context, cmd: Command, argv: list):
    return "`pulumi destroy` deletes real infrastructure" if operands(argv[1:])[:1] == ["destroy"] else None


def _kubectl(ctx: Context, cmd: Command, argv: list):
    ops = operands(argv[1:], ("-n", "--namespace", "--context", "--kubeconfig", "--cluster", "--user", "-s", "--server", "--as"))
    if ops[:1] == ["delete"] and not has(argv[1:], "", "--dry-run"):  # --dry-run=client and =server change nothing
        return "`kubectl delete` removes resources from a cluster"
    return None


def _helm(ctx: Context, cmd: Command, argv: list):
    ops = operands(argv[1:], ("-n", "--namespace", "--kube-context", "--kubeconfig"))
    if ops[:1] in (["uninstall"], ["delete"], ["del"], ["un"]) and not has(argv[1:], "", "--dry-run"):
        return "`helm %s` removes a release from a cluster" % ops[0]
    return None


def _docker(ctx: Context, cmd: Command, argv: list):
    ops = operands(argv[1:], ("-H", "--host", "--context", "-c", "--config", "-l", "--log-level", "-f", "--file", "-p",
                              "--project-name", "--env-file", "--profile", "--project-directory"))
    if os.path.basename(argv[0]) == "docker-compose":
        ops = ["compose", *ops]
    if ops[:2] in (["volume", "rm"], ["volume", "remove"], ["volume", "prune"], ["system", "prune"]):
        return "`%s %s %s` deletes Docker data that isn't in the project" % (argv[0], ops[0], ops[1])
    if ops[:2] == ["compose", "down"] and has(argv[argv.index("down"):], "v", "--volumes"):
        return "`compose down -v` deletes the services' volumes (their databases)"
    return None


def _dd(ctx: Context, cmd: Command, argv: list):
    for a in argv[1:]:
        if a.startswith("of=") and DEVICE.match(a[3:]):
            return "`dd` writing to %s overwrites a disk" % a[3:]
    return None


def _mkfs(ctx: Context, cmd: Command, argv: list):
    return "`%s` formats a disk" % argv[0]


def _wipefs(ctx: Context, cmd: Command, argv: list):
    return "`wipefs` erases a disk's filesystem signatures" if has(argv[1:], "a", "--all") else None


def _oops(ctx: Context, cmd: Command, argv: list):
    """The agent switching off what you switched on is not its call to make alone."""
    args = argv[1:]
    if os.path.basename(argv[0]) != "oops":  # python -m oops_agent ..., -moops_agent, oops_agent.cli
        k = next((i for i, a in enumerate(args)
                  if a.removeprefix("-m").split(".")[0] == "oops_agent"), None)
        args = args[k + 1:] if k is not None else []
    # the command line accepts shortened options (--rem), so match those too
    removes = any(len(a) > 2 and "--remove".startswith(a.split("=")[0]) for a in args)
    if args[:2] == ["guard", "off"] or (args[:1] == ["setup"] and removes):
        return "`oops %s` turns off oops's own safety net" % " ".join(args)
    return None


RULES = {"rm": _files, "rmdir": _files, "unlink": _files, "shred": _files, "mv": _files, "find": _find, "git": _git,
         **dict.fromkeys(SQL_CLIENTS, _sql), "dropdb": _dropdb, "mysqladmin": _mysqladmin,
         "terraform": _terraform, "tofu": _terraform, "terragrunt": _terraform, "pulumi": _pulumi,
         "kubectl": _kubectl, "helm": _helm, "docker": _docker, "podman": _docker, "docker-compose": _docker,
         "dd": _dd, "mkfs": _mkfs, "wipefs": _wipefs, "oops": _oops}


def _scan(text: str, ctx: Context, depth: int):
    if depth > MAX_DEPTH:
        return "a command nested this deep in `bash -c`, `eval` or `$(...)` can't be checked"
    for cmd in commands(text):
        for target in cmd.out:
            if DEVICE.match(target):
                return "writing to %s overwrites a disk" % target
        for inner in cmd.subs:
            why = _scan(inner, ctx, depth + 1)
            if why:
                return why
        argv = unwrap(cmd.argv)
        if not argv:
            continue
        name = os.path.basename(argv[0])
        if name in ("cd", "pushd", "popd"):
            ops = operands(argv[1:])
            ctx.cwd = None if name == "popd" or ops[:1] == ["-"] else ctx.locate(ops[0]) if ops else ctx.home
            continue
        script = None
        if name in SHELLS:
            k = next((i for i, a in enumerate(argv) if i and a.startswith("-") and not a.startswith("--") and "c" in a), None)
            if k is not None:
                script = next((a for a in argv[k + 1:] if not a.startswith("-")), None)
            elif not operands(argv[1:]):  # no script file: it reads the heredoc or the pipe
                script = "\n".join(cmd.fed())
        elif name == "eval":
            script = " ".join(argv[1:])
        if script is not None:
            why = _scan(script, ctx, depth + 1)
        else:
            rule = RULES.get(name) or (_mkfs if name.startswith("mkfs.") else _oops if name.startswith("python") else None)
            why = rule(ctx, cmd, argv) if rule else None
        if why:
            return why
    return None


def check(command: str, cwd: str, root: str | None = None):
    """Why the agent should ask before running this shell command, or None. Never raises."""
    try:
        return _scan(command, Context(cwd, root), 0)
    except Exception:  # unbalanced quotes, an odd encoding, a bug here: guard has no opinion
        return None
