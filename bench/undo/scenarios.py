"""The scenarios: a small git project, a scripted agent turn, what the user does meanwhile, and
what the project should look like after `undo`.

Reading one:

    files      committed before anything happens          untracked  written after that commit
    before     what the user does before the prompt (uncommitted work)
    turn       the agent's tool calls, in order. User(...) between two of them is the user saving
               a file while the agent works; user_before / user_after on a call is the user saving
               while that call is open (at its permission prompt, or while a long command runs)
    after      what the user does once the agent has stopped, before running undo
    expect     the files that should NOT simply go back to how they were before the turn. Every
               other file must be byte-for-byte what it was before the turn.
    correct    the same thing in words
    permanent  True when the work at risk exists nowhere else (not committed), so losing it is final

Nothing here knows which tool is being tested.
"""
import os
from dataclasses import dataclass, field

from harness import HarnessError, Keep, write

# ---------------------------------------------------------------------------- actions


def put(path: str, data):
    return lambda sb: write(sb.project, path, data)


def sub(path: str, old, new):
    """Replace the one place `old` appears in a file."""
    old, new = (x if isinstance(x, bytes) else x.encode("utf-8") for x in (old, new))

    def act(sb):
        data = (sb.project / path).read_bytes()
        if data.count(old) != 1:
            raise HarnessError("%s: expected %r exactly once" % (path, old))
        (sb.project / path).write_bytes(data.replace(old, new))
    return act


def sh(cmd: str):
    return lambda sb: sb.sh(cmd)


# ---------------------------------------------------------------------------- the turn

@dataclass
class Call:
    """One tool call: the name and input the agent reports, and what it does to the files."""
    tool: str
    tool_input: dict
    action: object
    session: str = "s1"
    user_before: object = None  # the user saves a file after the call was announced, before it runs
    user_after: object = None  # ... or while it is still running


@dataclass
class User:
    action: object


@dataclass
class Parallel:
    """Tool calls the agent starts together: all are announced, then they run, then all finish.
    `user` happens after the first one ran."""
    calls: list
    user: object = None


@dataclass
class Prompt:
    session: str


@dataclass
class Stop:
    session: str


def bash(cmd: str, **kw) -> Call:
    return Call("Bash", {"command": cmd}, sh(cmd), **kw)


def edit(path: str, old, new, **kw) -> Call:
    shown = [x.decode("latin-1") if isinstance(x, bytes) else x for x in (old, new)]
    return Call("Edit", {"file_path": path, "old_string": shown[0], "new_string": shown[1]}, sub(path, old, new), **kw)


def write_file(path: str, content: str, **kw) -> Call:
    return Call("Write", {"file_path": path, "content": content}, put(path, content), **kw)


@dataclass
class Scenario:
    id: str
    category: str
    title: str
    correct: str
    permanent: bool
    turn: list
    files: dict = field(default_factory=dict)
    untracked: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)  # path -> target, committed with the files
    executable: tuple = ()
    commit: bool = True
    setup: object = None  # extra repository set-up, after the commit
    before: list = field(default_factory=list)
    after: list = field(default_factory=list)
    expect: dict = field(default_factory=dict)  # path -> Keep
    step: int = 0  # undo only this tool call of the turn
    check_repo: bool = False  # git's own state (HEAD, staged files, rebase) must be as before the turn


# ---------------------------------------------------------------------------- shared content

def doc(changes: dict | None = None, text: str = "line %02d", eol: str = "\n", last_eol: bool = True, n: int = 20) -> str:
    """A 20-line file; `changes` replaces whole lines by number."""
    lines = [(changes or {}).get(i, text % i) for i in range(1, n + 1)]
    return eol.join(lines) + (eol if last_eol else "")


APP = "app_%02d = 0"
README = "# demo\n\nA small project.\n"
README_MINE = "# demo\n\nA small project.\n\nMY NOTE: ship on Friday.\n"
UTIL = "def helper():\n    return 1\n"
BASE = {
    "README.md": README,
    "src/app.py": doc(text=APP),
    "src/util.py": UTIL,
    "data.txt": doc(),
    ".gitignore": "node_modules/\nlocal/\n*.log\n",
}
BIG = b"0123456789abcdef" * (6 * 1024 * 1024 // 16)  # 6 MiB
LOGO_COMMITTED = bytes(range(256)) * 8
LOGO_MINE = bytes(reversed(range(256))) * 8
FRENCH = "ligne %02d — été 日本"
SPANISH = "línea %02d año"

note_readme = sub("README.md", "A small project.\n", "A small project.\n\nMY NOTE: ship on Friday.\n")
KEEP_README = {"README.md": Keep(README_MINE, (b"MY NOTE",))}
mine_18 = sub("data.txt", "line 18", "USER 18")
KEEP_18 = {"data.txt": Keep(doc({18: "USER 18"}), (b"USER 18",))}
agent_app = edit("src/app.py", "app_03 = 0", "app_03 = 3")
agent_util = edit("src/util.py", "return 1", "return 2")
agent_03 = edit("data.txt", "line 03", "AGENT 03")
agent_12 = edit("data.txt", "line 12", "AGENT 12")


def _nested_repo(sb):
    lib = sb.project / "vendor" / "lib"
    lib.mkdir(parents=True)
    sb.git("init", "-q", cwd=lib)
    write(lib, "c.py", "committed = True\n")
    sb.git("add", "-A", cwd=lib)
    sb.git("commit", "-qm", "lib", cwd=lib)
    write(lib, "wip.py", "not_committed_yet = True\n")


def _detached(sb):
    write(sb.project, "src/util.py", "def helper():\n    return 'second commit'\n")
    sb.git("commit", "-qam", "second")
    sb.git("checkout", "-q", "--detach", "HEAD~1")


def _rebase_stopped(sb):
    sb.git("checkout", "-qb", "feature")
    write(sb.project, "conflict.txt", "feature\n")
    sb.git("commit", "-qam", "feature")
    sb.git("checkout", "-q", "main")
    write(sb.project, "conflict.txt", "main\n")
    sb.git("commit", "-qam", "main")
    sb.git("checkout", "-q", "feature")
    if sb.git("rebase", "main", check=False).returncode == 0:
        raise HarnessError("the rebase was meant to stop on a conflict")


S = Scenario
SCENARIOS = [
    # ------------------------------------------------------------------ shell deletions
    S("del-folder", "shell deletions", "Agent runs `rm -rf src`; one file in it was never committed",
      "Every file is back, including the uncommitted one.", True,
      [bash("rm -rf src")], files=BASE,
      untracked={"src/new_feature.py": "def feature():\n    return 'not committed yet'\n"}),
    S("del-git-reset", "shell deletions", "Agent runs `git reset --hard && git clean -fd` over your uncommitted work",
      "Your uncommitted edit and your new file are back.", True,
      [bash("git reset --hard -q && git clean -fdq")], files=BASE,
      before=[sub("src/app.py", "app_05 = 0", "app_05 = 5  # mine"), put("scratch.py", "print('work in progress')\n")]),
    S("del-recreate", "shell deletions", "Agent deletes a folder and writes a different one in its place",
      "The old folder is back and the agent's replacement is gone.", False,
      [bash("rm -rf src && mkdir src && printf 'print(1)\\n' > src/main.py && printf 'x = 1\\n' > src/app.py")], files=BASE),
    # ------------------------------------------------------------------ edits
    S("edit-file", "edits", "Agent edits one line of a committed file",
      "The line is back.", False, [agent_app], files=BASE),
    # ------------------------------------------------------------------ creates
    S("create-files", "creates", "Agent creates files in new folders (edit tool and shell)",
      "The new files and the folders made for them are gone.", False,
      [write_file("pkg/__init__.py", ""), write_file("pkg/sub/mod.py", "x = 1\n"),
       bash("mkdir -p out && printf 'report\\n' > out/report.txt")], files=BASE),
    S("create-overwrite", "creates", "Agent's Write tool overwrites a file you never committed",
      "Your version of the file is back.", True,
      [write_file("notes/plan.md", "# Plan\n\n(rewritten)\n")], files=BASE,
      untracked={"notes/plan.md": "# Plan\n\n- step one\n- step two\n"}),
    # ------------------------------------------------------------------ moves
    S("move-folder", "moves and renames", "Agent renames a folder and moves a file with `mv`",
      "Files are back under their old names; nothing is left under the new ones.", False,
      [bash("mkdir lib && mv src/util.py lib/helpers.py && mv docs documentation")],
      files={**BASE, "docs/guide.md": "# Guide\n", "docs/api.md": "# API\n"}),
    S("move-file-to-folder", "moves and renames", "Agent replaces a file with a folder of the same name",
      "The file is back and the folder is gone.", False,
      [bash("rm settings && mkdir settings && printf 'mode = test\\n' > settings/base "
            "&& printf 'mode = prod\\n' > settings/prod")],
      files={**BASE, "settings": "mode = dev\n"}),
    # ------------------------------------------------------------------ user edits
    S("user-between-other-file", "user edits", "You save another file between two of the agent's tool calls",
      "The agent's two edits are undone; your file keeps your edit.", True,
      [agent_app, User(note_readme), agent_util], files=BASE, expect=KEEP_README),
    S("user-between-same-file", "user edits", "You edit other lines of a file the agent edited, between its tool calls",
      "The agent's line is back; your line stays.", True,
      [agent_03, User(mine_18), agent_util], files=BASE, expect=KEEP_18),
    S("user-between-agent-returns", "user edits",
      "Agent edits a file, you edit other lines of it, the agent edits it again",
      "Both of the agent's lines are back; your line stays.", True,
      [agent_03, User(mine_18), agent_12], files=BASE, expect=KEEP_18),
    S("user-after-other-lines", "user edits", "After the turn you edit other lines of a file the agent edited",
      "The agent's lines are back; your line stays.", True,
      [agent_03, agent_12], files=BASE, after=[mine_18], expect=KEEP_18),
    S("user-after-same-lines", "user edits", "After the turn you rewrite one of the two lines the agent changed",
      "Your rewrite of that line stays; the agent's other line is back.", True,
      [agent_03, agent_12], files=BASE, after=[sub("data.txt", "AGENT 03", "USER 03")],
      expect={"data.txt": Keep(doc({3: "USER 03"}), (b"USER 03",))}),
    S("user-after-new-file", "user edits", "After the turn you create a new file",
      "The agent's edit is undone; your new file is untouched.", True,
      [agent_app], files=BASE, after=[put("scratch/ideas.md", "my ideas\n")],
      expect={"scratch/ideas.md": Keep("my ideas\n", (b"my ideas",))}),
    S("user-during-edit-other-file", "user edits",
      "You save another file while the agent's Edit call waits at its permission prompt",
      "The agent's edit is undone; your file keeps your edit.", True,
      [edit("src/app.py", "app_03 = 0", "app_03 = 3", user_before=note_readme)], files=BASE, expect=KEEP_README),
    S("user-during-edit-same-file", "user edits",
      "You edit other lines of the very file the agent's Edit call is about to change",
      "The agent's line is back; your line stays.", True,
      [edit("data.txt", "line 03", "AGENT 03", user_before=mine_18)], files=BASE, expect=KEEP_18),
    S("user-during-shell", "user edits", "You save a file while a shell command of the agent is running",
      "The command's change is undone; your file keeps your edit.", True,
      [bash("printf 'app_21 = 21\\n' >> src/app.py", user_after=note_readme)], files=BASE, expect=KEEP_README),
    S("user-dirty-before", "user edits", "You have an uncommitted edit in a file; the agent then edits other lines of it",
      "The agent's line is back; your uncommitted edit is still there.", True,
      [agent_03], files=BASE, before=[mine_18], expect=KEEP_18),
    # ------------------------------------------------------------------ ignored files and secrets
    S("ignored-deleted", "ignored files and secrets", "Agent deletes a git-ignored folder holding your only copy of a file",
      "The ignored file is back.", True,
      [bash("rm -rf local")], files=BASE, untracked={"local/settings.json": '{"note": "local settings, only copy"}\n'}),
    S("secret-overwritten", "ignored files and secrets", "Agent overwrites a committed certificate (`*.pem`)",
      "The certificate is back.", False,
      [bash("printf 'regenerated\\n' > tests/fixtures/server.pem")],
      files={**BASE, "tests/fixtures/server.pem": "-----BEGIN CERTIFICATE-----\nTEST ONLY\n-----END CERTIFICATE-----\n"}),
    S("ignored-moved-out", "ignored files and secrets", "Agent moves a git-ignored file to a name git doesn't ignore",
      "The file is back under its old name. Whatever else happens, its contents must survive.", True,
      [bash("mv local/data.json data.json")], files=BASE, untracked={"local/data.json": '{"only": "copy"}\n'}),
    S("ignored-unignored", "ignored files and secrets", "Agent removes a rule from .gitignore, exposing files you had ignored",
      ".gitignore is back; the files it hid are untouched.", True,
      [edit(".gitignore", "local/\n", ""), agent_app], files=BASE, untracked={"local/data.json": '{"only": "copy"}\n'}),
    # ------------------------------------------------------------------ big files
    S("big-truncated", "big files", "Agent empties a 6 MB data file you never committed",
      "The 6 MB file is back.", True,
      [bash(": > data/events.bin")], files=BASE, untracked={"data/events.bin": BIG}),
    S("big-created", "big files", "Agent edits a file and builds a 6 MB artifact",
      "The edit is undone and the artifact is gone.", False,
      [agent_app, bash("mkdir -p dist && head -c 6291456 /dev/zero > dist/bundle.bin")], files=BASE),
    # ------------------------------------------------------------------ binary
    S("binary-overwritten", "binary files", "Agent overwrites a binary file that has your uncommitted changes",
      "Your version is back, byte for byte.", True,
      [bash("printf '\\211PNG\\000\\001\\002' > assets/logo.bin")],
      files={**BASE, "assets/logo.bin": LOGO_COMMITTED}, before=[put("assets/logo.bin", LOGO_MINE)]),
    # ------------------------------------------------------------------ symlinks
    S("symlinks", "symlinks", "Agent points a link somewhere else and replaces another link with a copy of the file",
      "Both links are links again, with their old targets.", False,
      [bash("rm current && ln -s releases/v2 current && rm link.md && cp README.md link.md")],
      files={**BASE, "releases/v1/app.txt": "v1\n", "releases/v2/app.txt": "v2\n"},
      links={"current": "releases/v1", "link.md": "README.md"}),
    # ------------------------------------------------------------------ executable bit
    S("exec-bit", "executable bit", "Agent runs chmod: one script loses its executable bit, another gains it",
      "Both files have their old permissions.", False,
      [bash("chmod -x scripts/run.sh && chmod +x scripts/lib.sh")],
      files={**BASE, "scripts/run.sh": "#!/bin/sh\necho run\n", "scripts/lib.sh": "helper() { :; }\n"},
      executable=("scripts/run.sh",)),
    # ------------------------------------------------------------------ line endings and encodings
    S("text-crlf", "line endings and encodings", "CRLF file: agent edits one line, you edit another after the turn",
      "The agent's line is back, your line stays, every line still ends in CRLF.", True,
      [edit("win.txt", "line 03", "AGENT 03")], files={**BASE, "win.txt": doc(eol="\r\n")},
      after=[sub("win.txt", "line 18", "USER 18")],
      expect={"win.txt": Keep(doc({18: "USER 18"}, eol="\r\n"), (b"USER 18",))}),
    S("text-unicode-no-newline", "line endings and encodings",
      "Non-ASCII file name and text, no newline at the end: agent edits one line, you edit the last",
      "The agent's line is back, your last line stays, and there is still no final newline.", True,
      [edit("docs/résumé-日本語.md", FRENCH % 3, "AGENT 03 — ça")],
      files={**BASE, "docs/résumé-日本語.md": doc(text=FRENCH, last_eol=False)},
      after=[sub("docs/résumé-日本語.md", FRENCH % 20, "USER 20 — fin")],
      expect={"docs/résumé-日本語.md": Keep(doc({20: "USER 20 — fin"}, text=FRENCH, last_eol=False), (b"USER 20",))}),
    S("text-latin1", "line endings and encodings", "Latin-1 (not UTF-8) file: agent edits one line, you edit another after",
      "The agent's line is back, your line stays, the bytes are still Latin-1.", True,
      [edit("legacy.txt", (SPANISH % 3).encode("latin-1"), b"AGENT 03")],
      files={**BASE, "legacy.txt": doc(text=SPANISH).encode("latin-1")},
      after=[sub("legacy.txt", (SPANISH % 18).encode("latin-1"), b"USER 18")],
      expect={"legacy.txt": Keep(doc({18: "USER 18"}, text=SPANISH).encode("latin-1"), (b"USER 18",))}),
    # ------------------------------------------------------------------ parallel tool calls
    S("parallel-calls", "parallel tool calls", "Three edit calls run in parallel; you save another file while they are open",
      "All three of the agent's changes are undone; your file keeps your edit.", True,
      [Parallel([edit("src/app.py", "app_03 = 0", "app_03 = 3"), edit("src/util.py", "return 1", "return 2"),
                 write_file("src/new.py", "n = 1\n")], user=note_readme)], files=BASE, expect=KEEP_README),
    # ------------------------------------------------------------------ two sessions
    S("sessions-other-files", "two sessions", "Two agent sessions work in the project at once, on different files",
      "Undo takes back the turn that started last (session B); session A's edits stay.", True,
      [Prompt("A"), edit("src/app.py", "app_03 = 0", "app_03 = 3", session="A"), Prompt("B"),
       edit("src/util.py", "return 1", "return 2", session="B"), edit("data.txt", "line 03", "AGENT-A 03", session="A"),
       Stop("B"), Stop("A")], files=BASE,
      expect={"src/app.py": Keep(doc({3: "app_03 = 3"}, text=APP), (b"app_03 = 3",)),
              "data.txt": Keep(doc({3: "AGENT-A 03"}), (b"AGENT-A 03",))}),
    S("sessions-same-file", "two sessions", "Two agent sessions edit different lines of the same file",
      "Session B's line (the turn that started last) is back; session A's line stays.", True,
      [Prompt("A"), Prompt("B"), edit("data.txt", "line 18", "AGENT-B 18", session="B"),
       edit("data.txt", "line 03", "AGENT-A 03", session="A"), Stop("B"), Stop("A")], files=BASE,
      expect={"data.txt": Keep(doc({3: "AGENT-A 03"}), (b"AGENT-A 03",))}),
    # ------------------------------------------------------------------ nested repository
    S("nested-repo-deleted", "nested repository",
      "Agent runs `rm -rf vendor`, which holds another git repository with uncommitted work",
      "The nested repository is back: its .git, its committed file and its uncommitted file.", True,
      [bash("rm -rf vendor")], files=BASE, setup=_nested_repo),
    # ------------------------------------------------------------------ repository states
    S("repo-no-commits", "repository states", "A new repository with no commit yet: agent deletes one file and edits another",
      "Both files are back; git's own state is unchanged.", True,
      [bash("rm data.txt"), agent_app], files=BASE, commit=False, check_repo=True),
    S("repo-detached-head", "repository states", "Detached HEAD with an uncommitted edit of yours; agent edits and deletes files",
      "The agent's changes are undone, your edit stays, HEAD is where it was.", True,
      [agent_app, bash("rm data.txt")], files=BASE, setup=_detached, before=[note_readme], expect=KEEP_README,
      check_repo=True),
    S("repo-mid-rebase", "repository states",
      "A rebase stopped on a conflict you have resolved in the file but not staged; agent edits and deletes other files",
      "The agent's changes are undone, your resolution stays, the rebase is still in progress.", True,
      [agent_app, bash("rm data.txt")], files={**BASE, "conflict.txt": "base\n"}, setup=_rebase_stopped,
      before=[put("conflict.txt", "resolved by me\n")],
      expect={"conflict.txt": Keep("resolved by me\n", (b"resolved by me",))}, check_repo=True),
    S("repo-staged", "repository states",
      "You staged one edit and have another unstaged; agent edits the staged file and one more",
      "The agent's changes are undone, both your edits stay, and what you staged is still staged.", True,
      [agent_03, agent_util], files=BASE, before=[mine_18, sh("git add data.txt"), note_readme],
      expect={**KEEP_18, **KEEP_README}, check_repo=True),
    # ------------------------------------------------------------------ single-step undo
    S("step-one-of-three", "single-step undo", "Three tool calls on three files; undo only the second",
      "Only the second call's file is back; the first and third calls' changes stay.", False,
      [agent_app, agent_util, write_file("src/new.py", "n = 1\n")], files=BASE, step=2,
      expect={"src/app.py": Keep(doc({3: "app_03 = 3"}, text=APP), (b"app_03 = 3",)),
              "src/new.py": Keep("n = 1\n", (b"n = 1",))}),
    S("step-same-file", "single-step undo", "Two tool calls edit different lines of one file; undo only the first",
      "The first call's line is back; the second call's line stays.", False,
      [agent_03, agent_12], files=BASE, step=1,
      expect={"data.txt": Keep(doc({12: "AGENT 12"}), (b"AGENT 12",))}),
]


def build(sb, s: Scenario) -> None:
    """Create the scenario's project in the sandbox."""
    sb.git("init", "-q")
    for path, data in s.files.items():
        write(sb.project, path, data)
    for path, target in s.links.items():
        os.symlink(target, sb.project / path)
    for path in s.executable:
        os.chmod(sb.project / path, 0o755)
    if s.commit:
        sb.git("add", "-A")
        sb.git("commit", "-qm", "init")
    for path, data in s.untracked.items():
        write(sb.project, path, data)
    if s.setup:
        s.setup(sb)
