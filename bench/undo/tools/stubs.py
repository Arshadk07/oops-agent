"""Adapters that are not written yet. Nothing here is run, and the tools are not installed.

To add one: fill in the methods below from the tool's own documentation (never from guesses),
add the class to TOOLS in tools/__init__.py, and run

    python bench/undo/run.py --tool NAME --verbose

Rules for a fair adapter are in bench/undo/README.md ("Adding a tool").
"""
from .base import Tool

TODO = "not implemented: see bench/undo/README.md, 'Adding a tool'"


class AgentVcr(Tool):
    """agent-vcr. Install it into the sandbox (never the user's real HOME), then map each
    hook point to the command or API its documentation gives."""
    name = "agent-vcr"
    title = "agent-vcr (adapter not written)"

    def prepare(self, sb) -> None:
        super().prepare(sb)
        raise NotImplementedError(TODO)  # e.g. point the tool's state folder into sb.root

    def session_start(self, session: str) -> None:
        raise NotImplementedError(TODO)  # start recording, if the tool needs a start signal

    def pre_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        raise NotImplementedError(TODO)  # checkpoint before the tool call, if that is its model

    def post_tool(self, session: str, call_id: str, tool: str, tool_input: dict) -> None:
        raise NotImplementedError(TODO)

    def undo(self, step: int | None = None) -> None:
        raise NotImplementedError(TODO)  # its command to roll back the last turn

    def redo(self) -> None:
        raise NotImplementedError(TODO)  # or set supports_redo = False


class RewindAgents(Tool):
    """rewindagents. Same hook points as above."""
    name = "rewindagents"
    title = "rewindagents (adapter not written)"

    def prepare(self, sb) -> None:
        super().prepare(sb)
        raise NotImplementedError(TODO)

    def turn_start(self, session: str, prompt: str) -> None:
        raise NotImplementedError(TODO)  # checkpoint at the prompt, if that is its model

    def undo(self, step: int | None = None) -> None:
        raise NotImplementedError(TODO)

    def redo(self) -> None:
        raise NotImplementedError(TODO)
