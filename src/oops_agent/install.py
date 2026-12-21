"""Add or remove oops's hooks in Codex, Claude Code, Cursor, Gemini CLI or Copilot CLI, safely.

Every write: back up the file first, check the result parses (TOML or JSON) and has exactly our
hooks, write atomically, and only ever touch what oops added, so `--remove` restores the file.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop")
TOOL_EVENTS = ("PreToolUse", "PostToolUse")
# Claude Code tools that can change files. Read-only tools (Read, Grep, Glob, WebFetch...) skip the snapshot.
CLAUDE_MATCHER = "Edit|Write|MultiEdit|NotebookEdit|Bash|mcp__.*"
TIMEOUTS = {"SessionStart": 30, "UserPromptSubmit": 15, "PreToolUse": 15, "PostToolUse": 15, "Stop": 15}
# Cursor (~/.cursor/hooks.json): https://docs.grok.com/build/agents-window/hooks (was cursor.com/docs/agent/hooks).
# Its tool types include Shell, Read, Write, Grep, Delete, Task and MCP:<tool>; only some change files.
CURSOR_EVENTS = {"sessionStart": "SessionStart", "beforeSubmitPrompt": "UserPromptSubmit", "preToolUse": "PreToolUse",
                 "postToolUse": "PostToolUse", "postToolUseFailure": "PostToolUse", "stop": "Stop"}
CURSOR_MATCHER = "Shell|Write|Delete|MCP:.*"
# Gemini CLI (~/.gemini/settings.json): github.com/google-gemini/gemini-cli docs/hooks/reference.md.
# Tool matchers are regexes; write_file, replace and run_shell_command are the built-ins that change files.
GEMINI_EVENTS = {"SessionStart": "SessionStart", "BeforeAgent": "UserPromptSubmit", "BeforeTool": "PreToolUse",
                 "AfterTool": "PostToolUse", "AfterAgent": "Stop"}
GEMINI_MATCHER = "write_file|replace|run_shell_command|mcp_.*"
# Copilot CLI (~/.copilot/hooks/*.json): docs.github.com/en/copilot/reference/hooks-reference. No matcher: its
# tool names aren't all listed, and a missed tool would be a change oops can't undo.
COPILOT_EVENTS = {"sessionStart": "SessionStart", "userPromptSubmitted": "UserPromptSubmit", "preToolUse": "PreToolUse",
                  "postToolUse": "PostToolUse", "postToolUseFailure": "PostToolUse", "agentStop": "Stop"}
ALL_EVENTS = sorted(set(HOOK_EVENTS) | set(CURSOR_EVENTS) | set(GEMINI_EVENTS) | set(COPILOT_EVENTS), key=len, reverse=True)
# Matches a parsed command and also raw config text, where the quote after the path is escaped (\").
OURS = re.compile(r"""(-m\s+oops_agent|[\\/]oops(\.exe)?\\?["']?|^oops)\s+hook\s+(%s)\b""" % "|".join(ALL_EVENTS))
BLOCK_BEGIN = "# >>> oops hooks (managed by `oops setup codex --write`) >>>"
BLOCK_END = "# <<< oops hooks <<<"
COMMAND_MARK = "<!-- added by `oops setup --slash-command`; `oops setup --remove` deletes it -->"


class SetupError(Exception):
    """The config was left unchanged; the message says why."""


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def cursor_dir() -> Path:
    return Path.home() / ".cursor"


def gemini_dir() -> Path:
    return Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini"


def copilot_dir() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")


CONFIGS = {"codex": lambda: codex_home() / "config.toml", "claude": lambda: claude_dir() / "settings.json",
           "cursor": lambda: cursor_dir() / "hooks.json", "gemini": lambda: gemini_dir() / "settings.json",
           "copilot": lambda: copilot_dir() / "hooks" / "oops.json"}


def launcher() -> list:
    """How hooks start oops. `python -m` would put the agent's current folder (the project) first
    on the import path, so a project with its own `oops_agent/` could run its code. Prefer the
    installed console script; otherwise run Python isolated (-I)."""
    exe = Path(sys.executable)
    for name in ("oops", "oops.exe"):
        script = exe.parent / name
        if script.is_file():
            return [str(script)]
    found = shutil.which("oops")
    if found and works([found]):
        return [str(Path(found).resolve())]
    return [sys.executable, "-I", "-m", "oops_agent"]


def works(cmd: list) -> bool:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(cmd + ["--version"], cwd=tmp, capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and r.stdout.startswith("oops ")
    except (OSError, subprocess.SubprocessError):
        return False


def is_ours(command: str) -> bool:
    return bool(OURS.search(command or ""))


def hook_command(event: str, agent: str) -> str:
    parts = launcher()
    quoted = ['"%s"' % parts[0]] + parts[1:]
    return " ".join(quoted) + " hook %s --agent %s" % (event, agent)


def check_interpreter() -> None:
    if os.environ.get("OOPS_ALLOW_TEMP"):
        return
    temporary = ("/uv/cache/", "/.cache/uv/", "/archive-v0/", "/tmp/", "/private/var/folders/", "\\Temp\\")
    if any(t in sys.executable for t in temporary):
        raise SetupError("oops is running from a temporary environment (%s); hooks would break when it is "
                         "cleaned up. Install it for good first: `pipx install oops-agent` or "
                         "`uv tool install oops-agent`." % sys.executable)


# ---------------------------------------------------------------------------- files


def _backup(path: Path):
    if not path.exists():
        return None
    dest = path.with_name("%s.bak-oops-%s" % (path.name, dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")))
    shutil.copy2(path, dest)
    return dest


def _atomic_write(path: Path, text: str) -> None:
    path = path.resolve()  # keep a symlinked config (dotfiles repo) a symlink
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".%s." % path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _show(path: Path) -> str:
    try:
        return "~/" + str(path.resolve().relative_to(Path.home().resolve()))
    except ValueError:
        return str(path)


def _write(path: Path, old: str, new: str, messages: list) -> bool:
    if new == old:
        messages.append("%s already up to date." % _show(path))
        return False
    backup = _backup(path)
    _atomic_write(path, new)
    messages.append("Updated %s%s." % (_show(path), " (backup: %s)" % backup.name if backup else ""))
    return True


# What each config looked like before oops first touched it, and a hash of what oops wrote. If the
# file is still exactly what oops wrote, --remove puts the original back byte for byte.


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _state_file() -> Path:
    from .store import home
    return home() / "installs.json"


def _load_state() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    """Saved as 0600 in a 0700 folder: it holds copies of agent config files, which can hold keys."""
    f = _state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(f.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".installs.", dir=f.parent)  # created 0600
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(json.dumps(state, indent=1))
    os.replace(tmp, f)


def _remember(path: Path, old, new: str) -> None:
    """old is the file's text before this install, or None if it didn't exist."""
    state = _load_state()
    key = str(path.resolve())
    prev = state.get(key)
    original = prev["before"] if prev and old is not None and _sha(old) == prev.get("after") else old
    state[key] = {"before": original, "after": _sha(new)}
    _save_state(state)


def _restore_exact(path: Path, messages: list) -> bool:
    state = _load_state()
    key = str(path.resolve())
    entry = state.get(key)
    if not entry or not path.exists() or _sha(path.read_text(encoding="utf-8")) != entry.get("after"):
        return False  # changed since oops wrote it: remove only oops's part instead
    backup = _backup(path)
    if entry.get("before") is None:
        path.resolve().unlink()
        messages.append("Removed %s (oops had created it; backup: %s)." % (_show(path), backup.name))
    else:
        _atomic_write(path, entry["before"])
        messages.append("Restored %s exactly as it was before oops (backup: %s)." % (_show(path), backup.name))
    del state[key]
    _save_state(state)
    return True


# ---------------------------------------------------------------------------- codex


def codex_block() -> str:
    parts = []
    for ev in HOOK_EVENTS:
        parts.append("[[hooks.%s]]\n[[hooks.%s.hooks]]\ntype = \"command\"\ncommand = %s\ntimeout = %d\n"
                     % (ev, ev, json.dumps(hook_command(ev, "codex")), TIMEOUTS[ev]))
    return "\n".join(parts)


def _strip_codex_block(text: str) -> str:
    start = text.find(BLOCK_BEGIN)
    if start < 0:
        return text
    end = text.find(BLOCK_END, start)
    if end < 0:
        raise SetupError("config.toml has the start of the oops block but not its end; fix it by hand first.")
    before = text[:start].rstrip("\n")
    after = text[end + len(BLOCK_END):].lstrip("\n")
    if not before:
        return after
    return before + "\n" + ("\n" + after if after else "")


def _validate_toml(text: str, expect_ours: bool) -> None:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        if not expect_ours:
            return
        raise SetupError("Editing config.toml safely needs Python 3.11+. Run `oops setup codex` and "
                         "paste the printed hooks yourself.") from None
    try:
        cfg = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SetupError("The edited config.toml would not be valid TOML (%s); nothing was changed. "
                         "Run `oops setup codex` and add the hooks by hand." % e) from None
    found = sum(is_ours(h.get("command", ""))
                for ev in HOOK_EVENTS for g in cfg.get("hooks", {}).get(ev, []) for h in g.get("hooks", []))
    if expect_ours and found != len(HOOK_EVENTS):
        raise SetupError("Check failed: expected %d oops hooks after the edit, found %d; nothing was changed."
                         % (len(HOOK_EVENTS), found))


def install_codex(messages: list) -> None:
    path = codex_home() / "config.toml"
    existed = path.exists()
    old = path.read_text(encoding="utf-8") if existed else ""
    base = _strip_codex_block(old)
    if is_ours(base):
        raise SetupError("%s already has oops hooks added by hand; remove them first." % _show(path))
    new = (base.rstrip("\n") + "\n\n" if base.strip() else "") + BLOCK_BEGIN + "\n" + codex_block() + BLOCK_END + "\n"
    _validate_toml(new, expect_ours=True)
    if _write(path, old, new, messages):
        _remember(path, old if existed else None, new)
    messages.append("Next time you start Codex it asks you to review new hooks: approve the oops hooks.")


def remove_codex(messages: list) -> None:
    path = codex_home() / "config.toml"
    if not path.exists():
        messages.append("%s does not exist; nothing to remove." % _show(path))
        return
    if _restore_exact(path, messages):
        return
    old = path.read_text(encoding="utf-8")
    new = _strip_codex_block(old)
    _validate_toml(new, expect_ours=False)
    _write(path, old, new, messages)


# ---------------------------------------------------------------------------- claude


def _load_claude(path: Path):
    if not path.exists():
        return "", {}
    old = path.read_text(encoding="utf-8")
    try:
        data = json.loads(old) if old.strip() else {}
    except ValueError as e:
        raise SetupError("%s is not valid JSON (%s); nothing was changed." % (_show(path), e)) from None
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise SetupError("%s has an unexpected shape; add the hooks by hand (`oops setup AGENT` prints them)." % _show(path))
    return old, data


def _without_ours(groups):
    """Take out only oops's hooks. A group the user shares with them keeps its other hooks."""
    out = []
    for g in groups:
        hooks = g.get("hooks", [])
        kept = [h for h in hooks if not is_ours(h.get("command", ""))]
        if len(kept) == len(hooks):
            out.append(g)
        elif kept:
            out.append({**g, "hooks": kept})
    return out


def _dump_like(old: str, data: dict) -> str:
    """JSON in the file's own style: its indent, its escaping, its final newline."""
    m = re.search(r'\n([ \t]+)"', old)
    indent = m.group(1) if m else 2
    if isinstance(indent, str) and indent.strip(" ") == "":
        indent = len(indent)
    ascii_only = "\\u" in old and old.isascii()
    end = "\n" if old.endswith("\n") or not old else ""
    return json.dumps(data, indent=indent, ensure_ascii=ascii_only) + end


def claude_hooks() -> dict:
    out = {}
    for ev in HOOK_EVENTS:
        group = {"hooks": [{"type": "command", "command": hook_command(ev, "claude"), "timeout": TIMEOUTS[ev]}]}
        if ev in TOOL_EVENTS:
            group = {"matcher": CLAUDE_MATCHER, **group}
        out[ev] = [group]
    return out


def install_claude(messages: list) -> None:
    path = claude_dir() / "settings.json"
    existed = path.exists()
    old, data = _load_claude(path)
    hooks = data.setdefault("hooks", {})
    for ev, groups in claude_hooks().items():
        hooks[ev] = _without_ours(hooks.get(ev, [])) + groups
    new = _dump_like(old, data)
    if _write(path, old, new, messages):
        _remember(path, old if existed else None, new)
        messages.append("New Claude Code sessions use it; restart any that are open.")


# ---------------------------------------------------------------------------- /oops in Claude Code


def claude_command_path() -> Path:
    return claude_dir() / "commands" / "oops.md"


def claude_command() -> str:
    """A Claude Code custom command (~/.claude/commands/oops.md): /oops shows the plan in the chat
    and undoes only after you say yes. The model never runs it on its own."""
    parts = launcher()
    oops = "oops" if shutil.which("oops") else " ".join(['"%s"' % parts[0]] + parts[1:])
    return """---
description: Undo the agent's last turn with oops (shows the plan, asks before changing anything)
argument-hint: "[turn number]"
disable-model-invocation: true
---
%s

Take back an earlier turn's file changes with oops. Do not edit, restore or delete any files yourself for this.

1. Run `%s undo --dry-run $ARGUMENTS` in the project folder and show me its output exactly as printed. It changes nothing.
2. If it lists anything to put back, ask me whether to go ahead, then stop and wait for my answer.
3. Only if I say yes: run `%s undo N -y`, where N is the turn number on the plan's first line ("Turn N · ..."), \
and show me the output. If I say anything else, change nothing.

If oops says there is nothing to undo, or can't be found, tell me and stop. `%s redo -y` takes an undo back.
""" % (COMMAND_MARK, oops, oops, oops)


def install_claude_command(messages: list) -> None:
    path = claude_command_path()
    existed = path.exists()
    old = path.read_text(encoding="utf-8") if existed else ""
    if existed and COMMAND_MARK not in old:
        messages.append("%s exists and isn't from oops; left it alone (no /oops command added)." % _show(path))
        return
    new = claude_command()
    if _write(path, old, new, messages):
        _remember(path, old if existed else None, new)
    messages.append("Type /oops in a Claude Code session to undo from the chat (start a new session first).")


def remove_claude_command(messages: list) -> None:
    path = claude_command_path()
    if not path.exists() or _restore_exact(path, messages):
        return
    if COMMAND_MARK in path.read_text(encoding="utf-8", errors="replace"):  # ours, edited since
        backup = _backup(path)
        path.resolve().unlink()
        messages.append("Removed %s (backup: %s)." % (_show(path), backup.name))


def command_installed() -> bool:
    path = claude_command_path()
    return path.exists() and COMMAND_MARK in path.read_text(encoding="utf-8", errors="replace")


def detect() -> list:
    """The agents this machine has: a config folder or the command on PATH."""
    found = []
    if codex_home().exists() or shutil.which("codex"):
        found.append("codex")
    if claude_dir().exists() or shutil.which("claude"):
        found.append("claude")
    for agent, folder, command in (("cursor", cursor_dir(), "cursor"), ("gemini", gemini_dir(), "gemini"),
                                   ("copilot", copilot_dir(), "copilot")):
        if folder.exists() or shutil.which(command):
            found.append(agent)
    return found


def _original_hook_keys(path: Path) -> set:
    """Event keys (and "hooks" itself) the file had before oops first edited it."""
    entry = _load_state().get(str(path.resolve())) or {}
    try:
        orig = json.loads(entry.get("before") or "{}")
    except ValueError:
        return set()
    hooks = orig.get("hooks") if isinstance(orig, dict) else None
    return ({"hooks"} | set(hooks)) if isinstance(hooks, dict) else set()


def remove_claude(messages: list) -> None:
    _remove_nested(claude_dir() / "settings.json", messages)


def _remove_nested(path: Path, messages: list) -> None:
    """Take oops's groups out of a Claude-style {"hooks": {Event: [{"hooks": [...]}]}} file."""
    if not path.exists():
        messages.append("%s does not exist; nothing to remove." % _show(path))
        return
    if _restore_exact(path, messages):
        return
    old, data = _load_claude(path)
    hooks = data.get("hooks", {})
    had = _original_hook_keys(path)
    changed = False
    for ev in list(hooks):
        kept = _without_ours(hooks[ev])
        if kept != hooks[ev]:
            changed = True
            if kept or ev in had:
                hooks[ev] = kept  # a key you had before oops stays, even empty
            else:
                del hooks[ev]
    if changed and "hooks" in data and not hooks and "hooks" not in had:
        del data["hooks"]
    if changed:
        _write(path, old, _dump_like(old, data), messages)
    else:
        messages.append("%s has no oops hooks." % _show(path))


# ---------------------------------------------------------------------------- gemini


def gemini_hooks() -> dict:
    out = {}
    for ev, like in GEMINI_EVENTS.items():
        hook = {"name": "oops", "type": "command", "command": hook_command(ev, "gemini"), "timeout": TIMEOUTS[like] * 1000}
        group = {"matcher": GEMINI_MATCHER, "hooks": [hook]} if like in TOOL_EVENTS else {"hooks": [hook]}
        out[ev] = [group]
    return out


def install_gemini(messages: list) -> None:
    path = gemini_dir() / "settings.json"
    existed = path.exists()
    old, data = _load_claude(path)
    hooks = data.setdefault("hooks", {})
    for ev, groups in gemini_hooks().items():
        hooks[ev] = _without_ours(hooks.get(ev, [])) + groups
    new = _dump_like(old, data)
    if _write(path, old, new, messages):
        _remember(path, old if existed else None, new)
        messages.append("New Gemini CLI sessions use it; restart any that are open.")


# ---------------------------------------------------------------------------- cursor and copilot
# Both list hook entries straight under each event: {"version": 1, "hooks": {"event": [{...}]}}


def _entry_command(entry) -> str:
    return (entry.get("command") or entry.get("bash") or "") if isinstance(entry, dict) else ""


def cursor_hooks() -> dict:
    out = {}
    for ev, like in CURSOR_EVENTS.items():
        entry = {"command": hook_command(ev, "cursor"), "timeout": TIMEOUTS[like]}
        if like in TOOL_EVENTS:
            entry["matcher"] = CURSOR_MATCHER
        out[ev] = [entry]
    return out


def copilot_hooks() -> dict:
    """A preToolUse command that exits non-zero denies the tool call in Copilot CLI, so the shell
    line ends in success even if oops itself is gone (a timeout lets the call through anyway)."""
    out = {}
    for ev, like in COPILOT_EVENTS.items():
        cmd = hook_command(ev, "copilot")
        out[ev] = [{"type": "command", "bash": cmd + " || true", "powershell": "& %s; exit 0" % cmd,
                    "timeoutSec": TIMEOUTS[like]}]
    return out


def _install_flat(path: Path, ours: dict, messages: list) -> bool:
    existed = path.exists()
    old, data = _load_claude(path)
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    for ev, entries in ours.items():
        hooks[ev] = [e for e in hooks.get(ev, []) if not is_ours(_entry_command(e))] + entries
    new = _dump_like(old, data)
    if _write(path, old, new, messages):
        _remember(path, old if existed else None, new)
        return True
    return False


def _remove_flat(path: Path, messages: list) -> None:
    if not path.exists():
        messages.append("%s does not exist; nothing to remove." % _show(path))
        return
    if _restore_exact(path, messages):
        return
    old, data = _load_claude(path)
    hooks = data.get("hooks", {})
    had = _original_hook_keys(path)
    changed = False
    for ev in list(hooks):
        kept = [e for e in hooks[ev] if not is_ours(_entry_command(e))]
        if kept != hooks[ev]:
            changed = True
            if kept or ev in had:
                hooks[ev] = kept
            else:
                del hooks[ev]
    if changed:
        _write(path, old, _dump_like(old, data), messages)
    else:
        messages.append("%s has no oops hooks." % _show(path))


def install_cursor(messages: list) -> None:
    if _install_flat(cursor_dir() / "hooks.json", cursor_hooks(), messages):
        messages.append("Cursor picks up hooks.json by itself; the next agent turn is recorded.")


def install_copilot(messages: list) -> None:
    if _install_flat(copilot_dir() / "hooks" / "oops.json", copilot_hooks(), messages):
        messages.append("New Copilot CLI sessions use it; restart any that are open.")


# ---------------------------------------------------------------------------- entry


def installed_for(agent: str) -> bool:
    p = CONFIGS[agent]()
    try:
        return p.exists() and is_ours(p.read_text(errors="ignore"))
    except OSError:
        return False


def installed() -> dict:
    return {agent: installed_for(agent) for agent in CONFIGS}


def printed(agent: str) -> str:
    """The hooks to paste by hand, for people who'd rather not let a tool edit their config."""
    if agent == "codex":
        return "# add to %s\n%s\n%s%s" % (_show(codex_home() / "config.toml"), BLOCK_BEGIN, codex_block(), BLOCK_END)
    if agent in ("cursor", "copilot", "gemini"):
        ours = {"cursor": cursor_hooks, "copilot": copilot_hooks, "gemini": gemini_hooks}[agent]()
        doc = {"hooks": ours} if agent == "gemini" else {"version": 1, "hooks": ours}
        return "// merge into %s\n%s" % (_show(CONFIGS[agent]()), json.dumps(doc, indent=2))
    return "// merge into %s\n%s" % (_show(claude_dir() / "settings.json"),
                                     json.dumps({"hooks": claude_hooks()}, indent=2))


def setup(agent: str, remove: bool = False, slash_command: bool = False) -> list:
    messages: list = []
    if remove:
        if agent == "claude":
            remove_claude_command(messages)
        {"codex": remove_codex, "claude": remove_claude, "gemini": lambda m: _remove_nested(gemini_dir() / "settings.json", m),
         "cursor": lambda m: _remove_flat(cursor_dir() / "hooks.json", m),
         "copilot": lambda m: _remove_flat(copilot_dir() / "hooks" / "oops.json", m)}[agent](messages)
        return messages
    check_interpreter()
    if not works(launcher()):
        raise SetupError("oops could not be started the way hooks would start it (%s). Install it with "
                         "`pipx install oops-agent` and run setup again." % " ".join(launcher()))
    {"codex": install_codex, "claude": install_claude, "cursor": install_cursor, "gemini": install_gemini,
     "copilot": install_copilot}[agent](messages)
    if slash_command:
        if agent == "claude":
            install_claude_command(messages)
        else:  # only Claude Code has user-defined slash commands that oops installs
            name = {"codex": "Codex", "cursor": "Cursor", "gemini": "Gemini CLI", "copilot": "Copilot CLI"}.get(agent, agent)
            messages.append(f"No /oops command for {name}: no custom slash commands for oops to add. Run `oops` in a terminal.")
    return messages
