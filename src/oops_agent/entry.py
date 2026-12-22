"""The `oops` command. Hooks run it on every tool call, so `oops hook EVENT --agent NAME` skips the
CLI's imports (argparse, undo, blame, install) and goes straight to the hook."""
import sys


def main() -> int:
    argv = sys.argv
    if len(argv) == 5 and argv[1] == "hook" and argv[3] == "--agent":
        from .hook import AGENTS, run
        if argv[4] in AGENTS:
            return run(argv[2], argv[4])
    from .cli import main as cli_main
    return cli_main()
