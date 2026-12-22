"""Undo benchmark: how does an agent-undo tool behave when undoing is hard?

    python bench/undo/run.py                       # oops, every scenario
    python bench/undo/run.py --tool git-stash      # a baseline (git-checkpoint, git-stash, git-checkout)
    python bench/undo/run.py --tool all --results bench/undo/RESULTS.md
    python bench/undo/run.py --json out.json       # machine-readable
    python bench/undo/run.py --check bench/undo/expected/oops.json   # CI: fail if a scenario got worse
    python bench/undo/run.py --only user-during-shell --verbose      # one scenario, with the tool's output
    python bench/undo/run.py --list                # the scenarios, as a Markdown table

Each scenario builds a small git project in a temporary folder, plays an agent turn against the
tool (tool calls, with the user editing files at set moments), runs the tool's undo and then its
redo, and grades the files left on disk:

    PASS              every file is exactly what a correct undo leaves
    PARTIAL           nothing is lost, but the agent's change is not fully undone
    LOST-RECOVERABLE  work is missing from the project, and a copy exists (redo, git, the tool's store)
    LOST-PERMANENT    work is missing and no copy exists anywhere
    N/A               the tool has no such feature

The exit code is non-zero only when the benchmark itself fails (or, with --check, on a regression).
A scenario the tool gets wrong is a result, not an error.
"""
import argparse
import json
import platform
import re
import sys
import time
from pathlib import Path

import harness
import scenarios as sc
from harness import NA, PARTIAL, PASS, PERMANENT, RANK, RECOVERABLE, REDO_FAIL, REDO_NONE, REDO_OK, HarnessError
from tools import TOOLS

RESULTS = (PASS, PARTIAL, RECOVERABLE, PERMANENT, NA)
BEGIN, END = "<!-- BEGIN GENERATED: run.py --tool all --results -->", "<!-- END GENERATED -->"


def play(sb, tool, s: sc.Scenario) -> None:
    """The agent's turn, as the hooks of a real agent would report it."""
    events = list(s.turn)
    if not any(isinstance(e, sc.Prompt) for e in events):
        events = [sc.Prompt("s1"), *events, sc.Stop("s1")]
    n = 0

    def announce(call):
        nonlocal n
        n += 1
        tool_input = dict(call.tool_input)
        if "file_path" in tool_input:  # agents report absolute paths
            tool_input["file_path"] = str(sb.project / tool_input["file_path"])
        ident = (call.session, "call-%02d" % n, call.tool, tool_input)
        tool.pre_tool(*ident)
        return ident

    def run(call):
        for act in (call.user_before, call.action, call.user_after):
            if act:
                act(sb)

    for e in events:
        if isinstance(e, sc.Prompt):
            tool.turn_start(e.session, "scenario %s" % s.id)
        elif isinstance(e, sc.Stop):
            tool.turn_end(e.session)
        elif isinstance(e, sc.User):
            e.action(sb)
        elif isinstance(e, sc.Call):
            ident = announce(e)
            run(e)
            tool.post_tool(*ident)
        elif isinstance(e, sc.Parallel):
            idents = [announce(c) for c in e.calls]
            for i, c in enumerate(e.calls):
                run(c)
                if i == 0 and e.user:
                    e.user(sb)
            for ident in idents:
                tool.post_tool(*ident)


def sessions(s: sc.Scenario) -> list:
    found = [e.session for e in s.turn if isinstance(e, sc.Prompt)]
    return list(dict.fromkeys(found)) or ["s1"]


def run_scenario(s: sc.Scenario, tool_cls, verbose: bool = False) -> dict:
    out = {"id": s.id, "category": s.category, "title": s.title, "result": NA, "redo": REDO_NONE, "notes": []}
    tool = tool_cls()
    if s.step and not tool.supports_step:
        out["notes"] = ["the tool can't undo a single tool call"]
        return out
    sb = harness.Sandbox()
    started = time.monotonic()
    try:
        sc.build(sb, s)
        harness.age_files(sb.project)
        tool.prepare(sb)
        for session in sessions(s):
            tool.session_start(session)
        for act in s.before:
            act(sb)
        at_start, repo_at_start = harness.read_tree(sb.project), harness.repo_state(sb)
        play(sb, tool, s)
        for act in s.after:
            act(sb)
        before_undo = harness.read_tree(sb.project)
        tool.undo(step=s.step or None)
        after_undo, repo_after = harness.read_tree(sb.project), harness.repo_state(sb)
        after_redo = None
        if tool.supports_redo:
            tool.redo()
            after_redo = harness.read_tree(sb.project)

        ideal, marks = dict(at_start), {}
        for path, keep in s.expect.items():
            marks[path] = tuple(keep.marks)
            if keep.content is None:
                ideal.pop(path, None)
            else:
                data = keep.content if isinstance(keep.content, bytes) else keep.content.encode("utf-8")
                ideal[path] = harness.Entry("file", data, keep.exe)
        out["result"], out["notes"] = harness.grade(sb, tool, ideal, marks, before_undo, after_undo, after_redo)
        if s.check_repo:
            changed = sorted(k for k in repo_at_start if repo_at_start[k] != repo_after[k])
            if changed:
                out["notes"].append("git's own state changed: %s" % ", ".join(changed))
                if out["result"] == PASS:
                    out["result"] = PARTIAL
        if after_redo is not None:
            out["redo"], redo_notes = harness.grade_redo(before_undo, after_redo)
            out["notes"] += redo_notes
        if verbose:
            print("\n".join(tool.log))
    finally:
        sb.close()
    out["seconds"] = round(time.monotonic() - started, 2)
    return out


def run_tool(name: str, only: list, verbose: bool) -> dict:
    cls = TOOLS[name]
    rows = []
    for s in sc.SCENARIOS:
        if only and s.id not in only:
            continue
        rows.append(run_scenario(s, cls, verbose))
    probe = cls()
    return {"tool": name, "title": cls.title, "version": probe.version() or probe.git_version(),
            "git": probe.git_version(), "python": platform.python_version(),
            "platform": "%s %s" % (platform.system(), platform.machine()), "scenarios": rows, "summary": summary(rows)}


def summary(rows: list) -> dict:
    out = {"total": {r: 0 for r in RESULTS}, "redo": {REDO_OK: 0, REDO_FAIL: 0, REDO_NONE: 0}, "by_category": {}}
    for row in rows:
        out["total"][row["result"]] += 1
        out["redo"][row["redo"]] += 1
        out["by_category"].setdefault(row["category"], {r: 0 for r in RESULTS})[row["result"]] += 1
    return out


# ---------------------------------------------------------------------------- output

def print_table(report: dict) -> None:
    rows = report["scenarios"]
    w_id, w_cat = max(len(r["id"]) for r in rows), max(len(r["category"]) for r in rows)
    versions = dict.fromkeys([report["version"], report["git"], "Python %s" % report["python"], report["platform"]])
    print("%s  (%s)" % (report["tool"], ", ".join(versions)))
    print("%-*s  %-*s  %-16s  %-4s  %s" % (w_id, "scenario", w_cat, "category", "result", "redo", "notes"))
    for r in rows:
        print("%-*s  %-*s  %-16s  %-4s  %s" % (w_id, r["id"], w_cat, r["category"], r["result"], r["redo"],
                                                "; ".join(r["notes"])))
    print()
    print("%-*s  %s" % (w_cat, "category", "  ".join("%-16s" % x for x in RESULTS)))
    for cat, counts in report["summary"]["by_category"].items():
        print("%-*s  %s" % (w_cat, cat, "  ".join("%-16d" % counts[x] for x in RESULTS)))
    print("%-*s  %s" % (w_cat, "TOTAL", "  ".join("%-16d" % report["summary"]["total"][x] for x in RESULTS)))
    redo = report["summary"]["redo"]
    print("redo: %d ok, %d failed, %d not run" % (redo[REDO_OK], redo[REDO_FAIL], redo[REDO_NONE]))


def scenario_list_md() -> str:
    lines = ["| Scenario | Category | What happens | Correct means | A loss would be |", "|---|---|---|---|---|"]
    for s in sc.SCENARIOS:
        lines.append("| `%s` | %s | %s | %s | %s |" % (s.id, s.category, s.title.replace("|", "\\|"), s.correct,
                                                      "permanent" if s.permanent else "recoverable from git"))
    return "\n".join(lines)


def results_md(reports: list) -> str:
    names = [r["tool"] for r in reports]
    out = ["Versions:", ""]
    for r in reports:
        out.append("- `%s`: %s. %s, Python %s, %s." % (r["tool"], r["title"], r["version"] if r["tool"] == "oops" else r["git"],
                                                      r["python"], r["platform"]))
    if reports[0]["tool"] == "oops":
        out[-len(reports)] += " Driven with %s." % reports[0]["git"]
    out += ["", "### Summary", "", "| Tool | %s | redo ok |" % " | ".join(RESULTS), "|---|%s" % ("---:|" * (len(RESULTS) + 1))]
    for r in reports:
        t, redo = r["summary"]["total"], r["summary"]["redo"]
        ran = redo[REDO_OK] + redo[REDO_FAIL]
        out.append("| `%s` | %s | %s |" % (r["tool"], " | ".join(str(t[x]) for x in RESULTS),
                                           "%d of %d" % (redo[REDO_OK], ran) if ran else "no redo"))
    out += ["", "### Every scenario", "", "| Scenario | A loss would be | %s |" % " | ".join("`%s`" % n for n in names),
            "|---|---|%s" % ("---|" * len(names))]
    by_id = [{row["id"]: row for row in r["scenarios"]} for r in reports]
    for s in sc.SCENARIOS:
        cells = []
        for rows in by_id:
            row = rows[s.id]
            cells.append(row["result"] + (" (redo fails)" if row["redo"] == REDO_FAIL else ""))
        out.append("| `%s` | %s | %s |" % (s.id, "permanent" if s.permanent else "recoverable", " | ".join(cells)))
    out += ["", "### By category", ""]
    for r in reports:
        out += ["`%s`" % r["tool"], "", "| Category | %s |" % " | ".join(RESULTS), "|---|%s" % ("---:|" * len(RESULTS))]
        for cat, counts in r["summary"]["by_category"].items():
            out.append("| %s | %s |" % (cat, " | ".join(str(counts[x]) for x in RESULTS)))
        out.append("")
    out += ["### Why a scenario was not a PASS", ""]
    for r in reports:
        out += ["`%s`" % r["tool"], ""]
        for row in r["scenarios"]:
            if row["result"] != PASS or row["redo"] == REDO_FAIL:
                out.append("- `%s` %s: %s" % (row["id"], row["result"], "; ".join(row["notes"]) or "-"))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write_results(path: Path, reports: list) -> None:
    body = "%s\n\n%s\n%s" % (BEGIN, results_md(reports), END)
    text = path.read_text(encoding="utf-8") if path.exists() else "# Undo benchmark results\n\n%s\n%s\n" % (BEGIN, END)
    if BEGIN not in text or END not in text:
        raise HarnessError("%s has no generated block to replace" % path)
    path.write_text(re.sub("%s.*?%s" % (re.escape(BEGIN), re.escape(END)), lambda _m: body, text, flags=re.S),
                    encoding="utf-8")


def expected_of(report: dict) -> dict:
    return {r["id"]: {"result": r["result"], "redo": r["redo"]} for r in report["scenarios"]}


def check(report: dict, path: Path) -> int:
    """0 when no scenario is worse than the checked-in result. An improvement passes, with a reminder."""
    want, got = json.loads(path.read_text(encoding="utf-8"))["scenarios"], expected_of(report)
    worse, better = [], []
    for sid in sorted({*want, *got}):
        if sid not in want or sid not in got:
            worse.append("%s: %s" % (sid, "not in %s (add it)" % path.name if sid not in want else "was not run"))
            continue
        w, g = want[sid], got[sid]
        if (w["result"] == NA) != (g["result"] == NA):
            worse.append("%s: %s, expected %s" % (sid, g["result"], w["result"]))
        elif w["result"] != NA and RANK[g["result"]] != RANK[w["result"]]:
            (worse if RANK[g["result"]] > RANK[w["result"]] else better).append(
                "%s: %s, expected %s" % (sid, g["result"], w["result"]))
        if w["redo"] != g["redo"]:
            (worse if w["redo"] == REDO_OK else better).append("%s: redo %s, expected %s" % (sid, g["redo"], w["redo"]))
    for line in better:
        print("better than expected  %s" % line)
    if better:
        print("Record the improvement: python bench/undo/run.py --update-expected %s" % path)
    for line in worse:
        print("REGRESSION  %s" % line)
    if not worse:
        print("No scenario is worse than %s." % path)
    return 1 if worse else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Undo benchmark for agent-undo tools.")
    ap.add_argument("--tool", default="oops", choices=[*TOOLS, "all"])
    ap.add_argument("--json", metavar="FILE", help="write the full report as JSON")
    ap.add_argument("--only", action="append", metavar="ID", help="run only this scenario (repeatable)")
    ap.add_argument("--verbose", action="store_true", help="print everything the tool printed")
    ap.add_argument("--list", action="store_true", help="print the scenarios as a Markdown table and exit")
    ap.add_argument("--results", metavar="FILE", help="rewrite the generated tables in RESULTS.md")
    ap.add_argument("--check", metavar="FILE", help="exit 1 if any scenario is worse than this expected-results file")
    ap.add_argument("--update-expected", metavar="FILE", help="write this run as the expected results")
    args = ap.parse_args()
    if args.list:
        print(scenario_list_md())
        return 0
    known = {s.id for s in sc.SCENARIOS}
    if len(known) != len(sc.SCENARIOS) or set(args.only or []) - known:
        print("error: unknown or duplicate scenario id", file=sys.stderr)
        return 2
    names = list(TOOLS) if args.tool == "all" else [args.tool]
    if (args.check or args.update_expected) and len(names) != 1:
        print("error: --check and --update-expected take one --tool", file=sys.stderr)
        return 2
    try:
        reports = []
        for name in names:
            reports.append(run_tool(name, args.only, args.verbose))
            print_table(reports[-1])
            print()
        if args.json:
            Path(args.json).write_text(json.dumps(reports[0] if len(reports) == 1 else reports, indent=1) + "\n")
        if args.results:
            write_results(Path(args.results), reports)
        if args.update_expected:
            Path(args.update_expected).write_text(json.dumps(
                {"tool": names[0], "scenarios": expected_of(reports[0])}, indent=1) + "\n", encoding="utf-8")
        if args.check:
            return check(reports[0], Path(args.check))
    except HarnessError as e:
        print("benchmark error: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
