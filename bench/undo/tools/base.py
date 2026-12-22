"""The adapter interface: what the benchmark needs from an undo tool.

The harness plays the agent. It tells the adapter about each moment of a turn, in the order an
agent's hooks would fire, and later asks it to undo the last turn and to redo. An adapter never
sees the scenario or the expected result.

    prepare        once, before anything else, with the sandbox (project folder, HOME, env)
    session_start  an agent session opens in the project
    turn_start     the user sent a prompt
    pre_tool       the agent is about to run a tool call (name and input as the agent reports them)
    post_tool      that tool call finished
    turn_end       the agent stopped
    undo           take back the last turn (or only tool call `step` of it, numbered from 1)
    redo           take back that undo

Everything must run inside the sandbox: `sb.project` is the project, `sb.env` is the environment
(its HOME and git config point into the sandbox), `sb.root` is a folder the tool may write to.
"""
import subprocess
from pathlib import Path


class Tool:
    name = ""
    title = ""  # one line for the results table
    supports_redo = True
    supports_step = False  # can it undo one tool call of a turn?

    def prepare(self, sb) -> None:
        self.sb = sb
        self.log = []  # what the tool printed, kept for --verbose

    def version(self) -> str:
        return ""

    def session_start(self, session: str) -> None:
        pass

    def turn_start(self, session: str, prompt: str) -> None:
        pass

    def pre_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        pass

    def post_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        pass

    def turn_end(self, session: str) -> None:
        pass

    def undo(self, step: int | None = None) -> None:
        raise NotImplementedError

    def redo(self) -> None:
        raise NotImplementedError

    def stores(self) -> list:
        """Git folders outside the project where the tool keeps copies of files, if any. The
        harness looks there (and in the project's own .git) to tell a loss that can still be
        repaired by hand from one that can't."""
        return []

    # ------------------------------------------------------------------ helpers

    def run(self, cmd: list, env: dict | None = None, input: bytes | None = None) -> subprocess.CompletedProcess:
        """Run a command in the project. A non-zero exit is the tool's answer, not an error."""
        feed = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
        r = subprocess.run(cmd, cwd=self.sb.project, env={**self.sb.env, **(env or {})}, capture_output=True, **feed)
        self.log.append("$ %s -> %d\n%s%s" % (" ".join(map(str, cmd)), r.returncode,
                                              r.stdout.decode(errors="replace"), r.stderr.decode(errors="replace")))
        return r

    def git_version(self) -> str:
        return subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()


def tool_dir(sb, name: str) -> Path:
    d = sb.root / name
    d.mkdir(exist_ok=True)
    return d
