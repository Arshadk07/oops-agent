"""Scripted agent turn for the README demo. It fires the same hooks Codex fires around a shell
tool call, and the "tool call" deletes src/utils and rewrites src/app.py. Live runs with the real
Codex and Claude Code CLIs are described in the README under "Tested with"."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

root = Path.cwd()


def hook(event, **kw):
    payload = {"session_id": "demo", "turn_id": "turn-1", "cwd": str(root), **kw}
    subprocess.run([sys.executable, "-I", "-m", "oops_agent", "hook", event, "--agent", "codex"],
                   input=json.dumps(payload), text=True, check=True)


if sys.argv[1:] == ["setup"]:
    hook("SessionStart", source="startup")
    sys.exit()
prompt = "the helpers in src/utils are unused, delete them"
print("codex › %s" % prompt)
hook("UserPromptSubmit", prompt=prompt)
hook("PreToolUse", tool_name="shell", tool_use_id="c1", tool_input={"command": "rm -rf src/utils"})
print("codex ran: rm -rf src/utils && rewrite src/app.py")
shutil.rmtree(root / "src" / "utils")
(root / "src" / "app.py").write_text('print("hello")\n')
hook("PostToolUse", tool_name="shell", tool_use_id="c1", tool_input={}, tool_response={})
hook("Stop", stop_hook_active=False)
print("codex › Done. Deleted 6 unused helper files.")
