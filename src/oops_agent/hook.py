"""What runs inside the agent: one snapshot per hook event, never in the agent's way.

A hook that fails or blocks would break the agent, so every path here ends in exit code 0 with
nothing on stdout (except where an agent requires an answer: see RESPONSES; and, only with
`oops guard` on, the answer that makes the agent ask you first: see guard_answer). Problems go to
stderr and to the store's errors.log.

Codex and Claude Code send what this module was written for. Cursor, Gemini CLI and Copilot CLI
name their events and fields differently; adapt() turns their payloads into the same shape.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .store import Store, StoreError, home, project_root

CLAUDE, CODEX = "claude", "codex"
CURSOR, GEMINI, COPILOT = "cursor", "gemini", "copilot"
AGENTS = (CODEX, CLAUDE, CURSOR, GEMINI, COPILOT)
EVENTS = {"SessionStart": "start", "UserPromptSubmit": "prompt", "PreToolUse": "pre",
          "PostToolUse": "post", "Stop": "stop"}
# Each agent's own event names (https://cursor.com/docs/agent/hooks, formerly
# cursor.com/docs/agent/hooks; geminicli docs/hooks/reference.md; docs.github.com Copilot CLI hooks reference).
NATIVE_EVENTS = {
    CURSOR: {"sessionStart": "start", "beforeSubmitPrompt": "prompt", "preToolUse": "pre",
             "postToolUse": "post", "postToolUseFailure": "post", "stop": "stop"},
    GEMINI: {"SessionStart": "start", "BeforeAgent": "prompt", "BeforeTool": "pre", "AfterTool": "post",
             "AfterAgent": "stop"},
    COPILOT: {"sessionStart": "start", "userPromptSubmitted": "prompt", "preToolUse": "pre",
              "postToolUse": "post", "postToolUseFailure": "post", "agentStop": "stop"},
}
# What an agent needs on stdout to carry on as if no hook were there. Cursor blocks the tool call
# when preToolUse's answer isn't JSON matching its schema; "ask" is valid there and, per its docs,
# not enforced for preToolUse, so it neither blocks nor approves anything ("allow" might approve).
RESPONSES = {(CURSOR, "preToolUse"): {"permission": "ask"}, (CURSOR, "beforeSubmitPrompt"): {"continue": True}}
# `oops guard`: the agents whose documentation gives a pre-tool hook a way to make the agent ask the
# user, and the name of their shell tool. Claude Code: hookSpecificOutput.permissionDecision "ask"
# (https://code.claude.com/docs/en/hooks, "PreToolUse decision control"). Copilot CLI: permissionDecision
# "ask" (https://docs.github.com/en/copilot/reference/hooks-reference, "preToolUse decision control").
# Not the others, by their own docs: Codex parses "ask" but fails the hook and runs the tool
# (https://developers.openai.com/codex/hooks), Cursor does not enforce "ask" for preToolUse
# (https://cursor.com/docs/agent/hooks), Gemini CLI's BeforeTool has only allow and deny.
GUARD_SHELLS = {(CLAUDE, "PreToolUse"): "Bash", (COPILOT, "preToolUse"): "bash"}
# Agents that name each turn; the others' turns are counted from the prompts in each session.
NAMED_TURNS = (CODEX, CURSOR)
PROMPT_CHARS = 100
# Tools that change exactly the file their input names. During such a call, only that file counts as the
# agent's change: anything else that changes then (you saving another file) stays yours.
FILE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "replace"}
PATH_KEYS = ("file_path", "notebook_path", "absolute_path")
MAINTAIN_EVERY_S = 86400


def read_payload(stream) -> dict:
    try:
        data = json.loads(stream.read() or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _turn_key(store: Store, agent: str, session: str, event: str, payload: dict) -> str:
    """Codex names its turns. Claude Code doesn't, so count the prompts in each session."""
    if agent in NAMED_TURNS and payload.get("turn_id"):
        return str(payload["turn_id"])
    store.state_dir.mkdir(parents=True, exist_ok=True)
    path = store.state_dir / ("%s-%s.json" % (agent, "".join(c for c in session if c.isalnum() or c in "-_")[:80]))
    count = 0
    if path.exists():
        try:
            count = int(json.loads(path.read_text()).get("prompts", 0))
        except (ValueError, OSError):
            count = 0
    if event == "prompt":
        count += 1
        path.write_text(json.dumps({"prompts": count}))
    return "%s#%d" % (session, count)


def adapt(event_name: str, agent: str, payload: dict):
    """(event, agent, payload) in the Codex/Claude shape, or (None, ...) when there is nothing to do."""
    if agent == CLAUDE and "cursor_version" in payload:
        # Cursor also runs the hooks in ~/.claude/settings.json (its "third-party hooks", on by
        # default). With oops's own Cursor hooks in place those record the turn: don't record it twice.
        from .install import installed_for
        if installed_for(CURSOR):
            return None, agent, payload
        agent = CURSOR
    if agent == CURSOR:
        roots = payload.get("workspace_roots") or []
        payload = dict(payload, session_id=payload.get("session_id") or payload.get("conversation_id"),
                       turn_id=payload.get("generation_id"),
                       cwd=(roots[0] if roots else None) or payload.get("cwd") or os.environ.get("CURSOR_PROJECT_DIR"))
    elif agent == COPILOT:
        payload = dict(payload, session_id=payload.get("sessionId"), tool_name=payload.get("toolName"),
                       tool_input=payload.get("toolArgs"), agent_id=payload.get("agentId"))
    if agent in (GEMINI, COPILOT) and payload.get("tool_name") and not payload.get("tool_use_id"):
        payload = dict(payload, tool_use_id=_call_id(payload))
    return NATIVE_EVENTS.get(agent, {}).get(event_name) or EVENTS.get(event_name), agent, payload


def _call_id(payload: dict) -> str:
    """Gemini CLI and Copilot CLI give no id to pair a tool call's before and after hooks, but both
    send the tool's name and arguments to each, so those make the id. Two calls with the same
    arguments pair in order, which _windows() does for equal ids already."""
    args = json.dumps(payload.get("tool_input"), sort_keys=True, default=str)
    return "args-" + hashlib.sha256(("%s\0%s" % (payload["tool_name"], args)).encode()).hexdigest()[:20]


def handle(event_name: str, agent: str, payload: dict) -> dict | None:
    """Take the snapshot for one hook event. Returns the log record, or None when skipped."""
    event, agent, payload = adapt(event_name, agent, payload)
    if not event:
        return None
    if payload.get("review_only") or payload.get("tool_target_is_remote"):
        return None  # nothing will change on this machine
    cwd = payload.get("workspace_cwd") or payload.get("cwd") or os.getcwd()
    if not os.path.isdir(cwd):
        return None
    root = project_root(cwd)
    if root is None:
        return None
    store = Store(root)
    session = str(payload.get("session_id") or "unknown")
    if event == "start" and not store.exists() and not _can_seed(root):
        _spawn(["snapshot", "--cwd", str(root), "--event", "start", "--agent", agent])  # slow first copy: don't block startup
        return None
    with store.lock():
        record = {"agent": agent, "session": session, "event": event,
                  "turn": _turn_key(store, agent, session, event, payload)}
        if event in ("pre", "post"):
            record["tool"] = str(payload.get("tool_name") or "")
            record["tool_use_id"] = str(payload.get("tool_use_id") or "")
            if payload.get("agent_id"):
                record["subagent"] = str(payload["agent_id"])
            if event == "pre":
                paths = _tool_paths(root, payload)
                if paths:
                    record["paths"] = paths
        if event == "prompt":
            record["prompt"] = " ".join(str(payload.get("prompt") or "").split())[:PROMPT_CHARS]
        rec = store.snapshot(record)
    if _due_for_maintenance(store, event):
        _spawn(["maintain", "--cwd", str(root)])
    return rec


def _tool_paths(root: Path, payload: dict):
    """The project-relative file an edit tool says it will change, or None when it isn't one of those
    tools or the path can't be placed inside the project (then every change in the call counts)."""
    if payload.get("tool_name") not in FILE_TOOLS or not isinstance(payload.get("tool_input"), dict):
        return None
    raw = next((payload["tool_input"][k] for k in PATH_KEYS if isinstance(payload["tool_input"].get(k), str)), None)
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = Path(payload.get("cwd") or root) / p
    for base, target in ((root, Path(os.path.abspath(p))), (root.resolve(), p.resolve())):
        try:
            rel = target.relative_to(base).as_posix()
        except ValueError:
            continue
        return [rel] if rel and rel != "." else None
    return None


def _can_seed(root: Path) -> bool:
    from .store import git
    r = git(["rev-parse", "--absolute-git-dir"], cwd=root, check=False)
    return r.returncode == 0 and (Path(r.stdout.decode().strip()) / "index").exists()


def _due_for_maintenance(store: Store, event: str) -> bool:
    """Daily, at session start. Also straight after the first snapshot, whatever the event: until
    maintenance copies them in, snapshots read some objects from the project's own git, where a
    `git gc` could remove them."""
    if store.borrowing():
        started = store.dir / "maintain-started"
        try:
            if time.time() - started.stat().st_mtime < 600:
                return False  # one is running (or ran recently and the project still needs borrowing)
        except FileNotFoundError:
            pass
        started.write_text(str(time.time()))
        return True
    if event != "start":
        return False
    try:
        return time.time() - float((store.dir / "maintained").read_text()) > MAINTAIN_EVERY_S
    except (OSError, ValueError):
        return False


def _spawn(args: list) -> None:
    """Run an oops command in the background, detached from the agent."""
    cmd = [sys.executable, "-I", "-m", "oops_agent", *args]
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except OSError:
        pass


def guard_answer(event_name: str, agent: str, payload: dict) -> dict | None:
    """With `oops guard` on: the answer that makes the agent ask you before it runs a shell command
    oops could not undo. None (no opinion, the call goes ahead as usual) for everything else, and
    whenever anything here goes wrong. It never denies."""
    shell = GUARD_SHELLS.get((agent, event_name))
    if shell is None or "cursor_version" in payload:  # Cursor running Claude Code's hooks: not its format
        return None
    try:
        if not (home() / "guard").exists():
            return None
        args = payload.get("tool_input") if agent == CLAUDE else payload.get("toolArgs")
        if isinstance(args, str):
            args = json.loads(args)
        if (payload.get("tool_name") or payload.get("toolName")) != shell or not isinstance(args.get("command"), str):
            return None
        from .guard import check
        why = check(args["command"], payload.get("cwd") or os.getcwd())
        if not why:
            return None
        answer = {"permissionDecision": "ask",
                  "permissionDecisionReason": "oops guard: %s. Run it? (`oops guard off` stops these questions)" % why}
        return {"hookSpecificOutput": {"hookEventName": event_name, **answer}} if agent == CLAUDE else answer
    except Exception:
        return None


def run(event_name: str, agent: str, stream=None) -> int:
    payload = read_payload(stream or sys.stdin)
    try:
        handle(event_name, agent, payload)
    except (StoreError, OSError) as e:
        _warn(payload, "oops: snapshot skipped (%s)" % e)
    except Exception as e:  # never break the agent
        _warn(payload, "oops: unexpected error, snapshot skipped (%s: %s)" % (type(e).__name__, e))
    finally:
        answer = guard_answer(event_name, agent, payload) or RESPONSES.get((agent, event_name))
        if answer:
            print(json.dumps(answer))
    return 0


def _warn(payload: dict, msg: str) -> None:
    print(msg, file=sys.stderr)
    try:
        root = project_root(payload.get("cwd") or os.getcwd())
        if root:
            store = Store(root)
            store.dir.mkdir(parents=True, exist_ok=True)
            with open(store.dir / "errors.log", "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass
