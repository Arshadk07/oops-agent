"""How much time does oops add to each agent tool call?

Builds a synthetic git project with --files files, then calls the real hook command the way an
agent does (PreToolUse, edit a file, PostToolUse) --calls times and reports the time per hook,
including Python start-up. Nothing outside a temporary folder is touched.

    python bench/speed.py --files 50000
    python bench/speed.py --files 20000 --max-median-ms 400   # CI: fail if slower
"""
import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def make_project(root: Path, files: int) -> None:
    rng = random.Random(1)
    per_dir = 100
    for i in range(files):
        d = root / ("pkg%04d" % (i // per_dir))
        d.mkdir(exist_ok=True)
        (d / ("m%03d.py" % (i % per_dir))).write_text(
            "".join("value_%d = %d\n" % (j, rng.randint(0, 10**9)) for j in range(rng.randint(5, 40))))
    env = {**os.environ, "GIT_AUTHOR_NAME": "b", "GIT_AUTHOR_EMAIL": "b@b",
           "GIT_COMMITTER_NAME": "b", "GIT_COMMITTER_EMAIL": "b@b"}
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-qm", "init"]):
        subprocess.run(cmd, cwd=root, check=True, env=env)


def hook(event: str, root: Path, env: dict, tid: str, agent: str = "codex") -> float:
    payload = json.dumps({"session_id": "bench", "turn_id": "t1", "cwd": str(root), "tool_name": "Bash",
                          "tool_input": {"command": "npm test && git status"}, "tool_use_id": tid, "prompt": "bench"})
    start = time.perf_counter()
    subprocess.run([sys.executable, "-I", "-m", "oops_agent", "hook", event, "--agent", agent],
                   input=payload, text=True, env=env, cwd=root, check=True, capture_output=True)
    return (time.perf_counter() - start) * 1000


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=int, default=50000)
    ap.add_argument("--calls", type=int, default=20)
    ap.add_argument("--max-median-ms", type=float, default=0)
    ap.add_argument("--agent", default="codex", help="whose hooks to time (claude also runs `oops guard`'s check)")
    ap.add_argument("--guard", action="store_true", help="time with `oops guard` on")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        root.mkdir()
        t = time.perf_counter()
        make_project(root, args.files)
        print("built %d-file project in %.1f s" % (args.files, time.perf_counter() - t))
        env = {**os.environ, "OOPS_HOME": str(Path(tmp) / "oops-home")}
        if args.guard:
            (Path(tmp) / "oops-home").mkdir()
            (Path(tmp) / "oops-home" / "guard").write_text("on\n")
        first = hook("SessionStart", root, env, "start", args.agent)
        hook("UserPromptSubmit", root, env, "p", args.agent)
        times = []
        files = sorted(root.glob("pkg*/m*.py"))
        for i in range(args.calls):
            times.append(hook("PreToolUse", root, env, "c%d" % i, args.agent))
            with open(files[(i * 7919) % len(files)], "a") as f:
                f.write("edited = %d\n" % i)
            times.append(hook("PostToolUse", root, env, "c%d" % i, args.agent))
        med, p95 = statistics.median(times), sorted(times)[int(len(times) * 0.95) - 1]
        print("first snapshot (seeded from the project's index): %.0f ms" % first)
        print("per hook call: median %.0f ms, p95 %.0f ms (%d calls, includes Python start-up)" % (med, p95, len(times)))
    if args.max_median_ms and med > args.max_median_ms:
        print("FAIL: median %.0f ms > %.0f ms" % (med, args.max_median_ms))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
