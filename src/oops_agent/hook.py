"""What runs inside the agent: one snapshot per hook event, never in the agent's way.

A hook that fails or blocks would break the agent, so every path here ends in exit code 0 with
nothing on stdout. Problems go to stderr and to the store's errors.log.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .store import Store, StoreError, project_root

CLAUDE, CODEX = "claude", "codex"
EVENTS = {"SessionStart": "start", "UserPromptSubmit": "prompt", "PreToolUse": "pre",
          "PostToolUse": "post", "Stop": "stop"}
PROMPT_CHARS = 100
MAINTAIN_EVERY_S = 86400


def read_payload(stream) -> dict:
    try:
        data = json.loads(stream.read() or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _turn_key(store: Store, agent: str, session: str, event: str, payload: dict) -> str:
    """Codex names its turns. Claude Code doesn't, so count the prompts in each session."""
    if agent == CODEX and payload.get("turn_id"):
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


def handle(event_name: str, agent: str, payload: dict) -> dict | None:
    """Take the snapshot for one hook event. Returns the log record, or None when skipped."""
    event = EVENTS.get(event_name)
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
        if event == "prompt":
            record["prompt"] = " ".join(str(payload.get("prompt") or "").split())[:PROMPT_CHARS]
        rec = store.snapshot(record)
    if _due_for_maintenance(store, event):
        _spawn(["maintain", "--cwd", str(root)])
    return rec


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


def run(event_name: str, agent: str, stream=None) -> int:
    payload = read_payload(stream or sys.stdin)
    try:
        handle(event_name, agent, payload)
    except (StoreError, OSError) as e:
        _warn(payload, "oops: snapshot skipped (%s)" % e)
    except Exception as e:  # never break the agent
        _warn(payload, "oops: unexpected error, snapshot skipped (%s: %s)" % (type(e).__name__, e))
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
