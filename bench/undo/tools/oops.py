"""oops, driven the way an agent drives it: the real `oops hook` command with Claude Code's
hook payloads on stdin, then the real `oops undo` and `oops redo`. Its store lives in the sandbox."""
import json
import subprocess
import sys
import time

from harness import HarnessError

from .base import Tool, tool_dir

PY = [sys.executable, "-I", "-m", "oops_agent"]
AGENT = "claude"


class Oops(Tool):
    name = "oops"
    title = "oops (per-tool-call snapshots, undo keeps what changed since)"
    supports_step = True

    def prepare(self, sb) -> None:
        super().prepare(sb)
        self.home = tool_dir(sb, "oops-home")
        self.env = {"OOPS_HOME": str(self.home)}
        if subprocess.run([*PY, "--version"], capture_output=True).returncode != 0:
            raise HarnessError("oops is not installed for %s (pip install -e .)" % sys.executable)

    def version(self) -> str:
        return subprocess.run([*PY, "--version"], capture_output=True, text=True).stdout.strip()

    def _hook(self, event: str, session: str, **fields) -> None:
        payload = {"session_id": session, "cwd": str(self.sb.project), "hook_event_name": event, **fields}
        r = self.run([*PY, "hook", event, "--agent", AGENT], env=self.env, input=json.dumps(payload).encode())
        if r.returncode != 0 or b"snapshot skipped" in r.stderr:
            # a skipped snapshot would change the result without saying so
            raise HarnessError("oops hook %s: %s" % (event, r.stderr.decode(errors="replace").strip()))

    def session_start(self, session: str) -> None:
        self._hook("SessionStart", session, source="startup")
        # in a project with no git index yet, oops takes its first snapshot in the background
        deadline = time.monotonic() + 20
        while not list(self.home.glob("*/log.jsonl")) and time.monotonic() < deadline:
            time.sleep(0.05)

    def turn_start(self, session: str, prompt: str) -> None:
        self._hook("UserPromptSubmit", session, prompt=prompt)

    def pre_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        self._hook("PreToolUse", session, tool_name=tool, tool_input=tool_input, tool_use_id=call_id)

    def post_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        self._hook("PostToolUse", session, tool_name=tool, tool_input=tool_input, tool_use_id=call_id,
                   tool_response={})

    def turn_end(self, session: str) -> None:
        self._hook("Stop", session, stop_hook_active=False)

    def undo(self, step: int | None = None) -> None:
        self.run([*PY, "undo", "-y", *(["--step", str(step)] if step else [])], env=self.env)

    def redo(self) -> None:
        self.run([*PY, "redo", "-y"], env=self.env)

    def stores(self) -> list:
        return sorted(self.home.glob("*/git"))
