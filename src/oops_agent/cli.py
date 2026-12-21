"""oops: take back what your AI coding agent just did."""
import argparse
import json
import os
import sys
import time

from . import __version__, blame, hook, install, undo
from .store import Store, StoreError, git, is_secret, project_root

USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def c(text, code):
    return "\033[%sm%s\033[0m" % (code, text) if USE_COLOR else text


def ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 60:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400:
        return "%d h ago" % (s // 3600)
    return "%d days ago" % (s // 86400)


def store_here() -> Store:
    root = project_root(os.getcwd())
    if root is None:
        sys.exit("oops: run this inside the git project the agent worked on.")
    store = Store(root)
    if not store.exists():
        if any(install.installed().values()):
            sys.exit("oops: nothing recorded in %s yet. Start a new Codex or Claude Code session here; "
                     "oops records each turn the agent makes." % root)
        sys.exit("oops: no snapshots for %s yet. Run `oops setup` first, then let your agent work." % root)
    return store


def project_path(store: Store, given: str) -> str:
    """--file is a path as you'd type it here; the snapshots name files from the project root."""
    rel = os.path.relpath(os.path.abspath(given), store.root)
    if rel == ".." or rel.startswith(".." + os.sep):
        sys.exit("oops: %s is outside the project." % given)
    return "" if rel == "." else rel.replace(os.sep, "/")


def describe(before, after, by: str = "the agent") -> str:
    if before == undo.ABSENT:
        return "created by %s" % by
    if after == undo.ABSENT:
        return "deleted by %s" % by
    return "changed by %s" % by


def header(t: undo.Turn) -> str:
    who = "your undo" if t.agent == undo.OOPS else t.agent
    prompt = ' · "%s"' % t.prompt if t.prompt else ""
    step = " · step %d (%s)" % (t.step, undo.step_tool(t)) if t.step else ""
    return "%s%s · %s · %s%s" % (c("Turn %d" % t.number, "1"), step, who, ago(t.started), prompt)


def pick_step(turn: undo.Turn, k: int) -> undo.Turn:
    all_steps = undo.steps(turn)
    if not 1 <= k <= len(all_steps):
        sys.exit("oops: turn %d has %d step%s (see `oops diff %d`)."
                 % (turn.number, len(all_steps), "" if len(all_steps) == 1 else "s", turn.number))
    return all_steps[k - 1]


def pick_turn(store: Store, number, all_turns: list, redo=False):
    done = undo.undone_turns(all_turns)
    if number is not None:
        for t in all_turns:
            if t.number == number:
                return t
        sys.exit("oops: there is no turn %d (see `oops list`)." % number)
    records = store.records()
    for t in reversed(all_turns):
        if redo:
            if t.agent == undo.OOPS and t.number not in done:
                return t
            continue
        if t.agent != undo.OOPS and t.number not in done and undo.changes(store, t, records):
            return t
    sys.exit("oops: nothing to %s." % ("redo" if redo else "undo: no agent turn changed any file"))


def confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print("oops: not a terminal; add -y to confirm.", file=sys.stderr)
        return False
    return input("%s [y/N] " % question).strip().lower() in ("y", "yes")


def merge_note(m: undo.Merge) -> str:
    hunks = "undid %d agent hunk%s" % (m.undone, "" if m.undone == 1 else "s")
    if m.kept:
        return "%s; kept %d you also edited" % (hunks, m.kept)
    return "%s; your edits stay" % hunks


def cmd_undo(args, redo=False) -> int:
    store = store_here()
    all_turns = undo.turns(store)
    turn = pick_turn(store, getattr(args, "turn", None), all_turns, redo=redo)
    if getattr(args, "step", None):
        turn = pick_step(turn, args.step)
    p = undo.plan(store, turn, only=[project_path(store, f) for f in getattr(args, "file", None) or []] or None)
    ch = undo.changes(store, turn)
    print(header(turn))
    if p.empty:
        print("  Nothing to put back%s." % (": it's already undone" if p.already else ""))
        return 0
    for path, target in sorted(p.restore.items()):
        verb = c("remove ", "33") if target == undo.ABSENT else c("restore", "32")
        by = "your undo" if turn.agent == undo.OOPS else "the agent"
        print("  %s  %s  %s" % (verb, path, c("(%s)" % describe(*ch[path], by=by), "2")))
    conflicts = dict(p.conflicts)
    if args.force:  # --force puts whole files back, merges included
        conflicts.update({path: "changed since this turn" for path in p.merges})
    else:
        for path, m in sorted(p.merges.items()):
            print("  %s  %s  %s" % (c("merge  ", "35"), path, c("(%s)" % merge_note(m), "2")))
    for path, why in sorted(conflicts.items()):
        tag = c("overwrite", "31") if args.force else c("keep   ", "36")
        note = "%s%s" % (why, "" if args.force else "; use --force to put it back anyway")
        print("  %s  %s  %s" % (tag, path, c("(%s)" % note, "2")))
    if args.dry_run:
        print("Dry run: nothing was changed.")
        return 0
    count = len(p.restore) + (len(conflicts) if args.force else len(p.merges))
    if not count:
        print("Every file this %s changed was edited again since. Nothing was changed." % ("step" if turn.step else "turn"))
        return 1
    if not confirm("%s these %d change%s?" % ("Redo" if redo else "Undo", count, "" if count == 1 else "s"), args.yes):
        print("Nothing was changed.")
        return 1
    r = undo.apply(store, p, force=args.force)
    merged = ", %d merged" % len(r["merged"]) if r["merged"] else ""
    print(c("✓", "32"), "Done: %d restored%s, %d removed. Nothing else was touched."
          % (len(r["restored"]), merged, len(r["deleted"])))
    for path, why in r["kept"].items():
        print("  kept %s (%s; left as it is)" % (path, why))
    for path, why in r["skipped"].items():
        print("  skipped %s (%s)" % (path, why))
    if not redo:
        print(c("  Changed your mind? oops redo", "2"))
    return 0 if not r["skipped"] and not r["kept"] else 1


def cmd_list(args) -> int:
    store = store_here()
    all_turns = undo.turns(store)
    done = undo.undone_turns(all_turns)
    records = store.records()
    shown = [t for t in all_turns if args.all or t.agent != undo.OOPS][-args.n:]
    if not shown:
        print("No turns recorded yet.")
        return 0
    print(c("  #  when         agent    files  prompt", "2"))
    for t in reversed(shown):
        n = len(undo.changes(store, t, records))
        agent = "undo" if t.agent == undo.OOPS else t.agent
        target = next((x.number for x in all_turns if x.full_key == t.undoes), "?")
        prompt = t.prompt or ("undo of turn %s" % target if t.agent == undo.OOPS else "")
        if t.agent == undo.OOPS and t.records[0].get("undoes_step"):
            prompt += " step %d" % t.records[0]["undoes_step"]
        tag = c("  (undone)", "33") if t.number in done else ""
        print("%3d  %-11s  %-7s %5d  %s%s" % (t.number, ago(t.started), agent, n, prompt[:60], tag))
    return 0


def cmd_diff(args) -> int:
    store = store_here()
    all_turns = undo.turns(store)
    turn = pick_turn(store, args.turn, all_turns)
    if args.step:
        turn = pick_step(turn, args.step)
    ch = undo.changes(store, turn)
    print(header(turn))
    if not ch:
        print("  This %s changed no files." % ("step" if turn.step else "turn"))
        return 0
    if not turn.step:
        print_steps(store, turn)
    wins = undo._windows(turn)
    with store.lock():  # reads snapshot contents: see undo.plan()
        r = git(["-c", "color.ui=%s" % ("always" if USE_COLOR else "never"), "diff", wins[0][0], wins[-1][1], "--", *ch],
                env={"GIT_DIR": str(store.gitdir), "GIT_LITERAL_PATHSPECS": "1"})
    sys.stdout.write(r.stdout.decode(errors="replace"))
    return 0


def print_steps(store: Store, turn: undo.Turn) -> None:
    """One line per tool call that changed files, numbered for `oops undo N --step K`."""
    quiet = 0
    for st in undo.steps(turn):
        files = sorted(undo.changes(store, st))
        if not files:
            quiet += 1
            continue
        more = " (+%d more)" % (len(files) - 3) if len(files) > 3 else ""
        print("  %s  %-12s %s%s" % (c("step %d" % st.step, "1"), undo.step_tool(st)[:12], ", ".join(files[:3]), more))
    if quiet:
        print(c("  (%d other tool call%s changed no files)" % (quiet, "" if quiet == 1 else "s"), "2"))
    print(c("  undo one step: oops undo %d --step K" % turn.number, "2"))


def cmd_blame(args) -> int:
    store = store_here()
    path = project_path(store, args.path)
    full = store.root / path
    if not path or full.is_dir():
        sys.exit("oops: blame works on a file, not a folder.")
    if is_secret(path):
        sys.exit("oops: %s looks like a secret, so it is never snapshotted." % path)
    try:
        data = full.read_bytes()
    except FileNotFoundError:
        sys.exit("oops: %s does not exist now (`oops list` and `oops diff N` show what deleted it)." % path)
    if b"\0" in data[:8192]:
        sys.exit("oops: %s is a binary file." % path)
    try:
        rows = blame.blame(store, path, data)
    except blame.NotRecorded:
        sys.exit("oops: no snapshot has %s (new since the last one, ignored, or too big)." % path)
    if args.json:
        lines = [{"line": n, "text": line.decode("utf-8", "replace").rstrip("\r\n"), **o.as_dict()}
                 for n, (line, o) in enumerate(rows, 1)]
        print(json.dumps({"path": path, "lines": lines}, ensure_ascii=False, indent=1))
        return 0
    for n, (line, o) in enumerate(rows, 1):
        print("%s %4d) %s" % (blame_tag(o), n, line.decode("utf-8", "replace").rstrip("\r\n")))
    return 0


def blame_tag(o: blame.Origin) -> str:
    """Fixed-width columns, like git blame: who, when, which prompt."""
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(o.ts)) if o.ts else ""
    if o.kind == blame.AGENT:
        who = "#%d s%d" % (o.turn, o.step)
        agent = "undo" if o.agent == undo.OOPS else o.agent
        prompt = '"%s"' % (o.prompt[:20] + "…" if len(o.prompt) > 21 else o.prompt) if o.prompt else ""
        return "%-9s %-7s %-16s %-24s" % (who, agent, when, prompt)
    label = {blame.BEFORE: "(before oops)", blame.YOU: "(you)", blame.UNSAVED: "(not snapshotted yet)"}[o.kind]
    return c("%-9s %-7s %-16s %-24s" % ("", "", when if o.kind == blame.YOU else "", label), "2")


def cmd_status(args) -> int:
    hooks = install.installed()
    for agent in hook.AGENTS:
        print("%-7s hooks %s" % (agent, c("installed", "32") if hooks[agent] else c("not installed", "33")))
    if install.command_installed():
        print("claude  /oops command installed")
    root = project_root(os.getcwd())
    if root is None:
        print("(run inside a git project to see its snapshots)")
        return 0
    store = Store(root)
    if not store.exists():
        print("%s: no snapshots yet" % root)
        return 0
    recs = store.records()
    ms = [r.get("ms", 0) for r in recs[-50:] if r.get("event") in ("pre", "post")]
    print("project  %s" % root)
    print("store    %s (%.1f MB)" % (store.dir, store.size_bytes() / 1e6))
    print("records  %d snapshots, %d turns" % (len(recs), len([t for t in undo.turns(store) if t.agent != undo.OOPS])))
    if ms:
        print("speed    %d ms median per tool call" % sorted(ms)[len(ms) // 2])
    if store.borrowing():
        print("note     first snapshot still reads from the project's .git (fixed on the next maintenance)")
    errors = store.dir / "errors.log"
    if errors.exists():
        lines = errors.read_text(errors="replace").strip().splitlines()[-3:]
        if lines:
            print("recent problems:")
            for line in lines:
                print("  " + line)
    return 0


def cmd_setup(args) -> int:
    if args.agent is None:  # `oops setup`: every agent found on this machine, written with a backup
        agents = install.detect()
        if not agents:
            print("oops: found no supported agent (Codex, Claude Code, Cursor, Gemini CLI, Copilot CLI). "
                  "Install one, or name it: `oops setup codex --write`.", file=sys.stderr)
            return 1
        code = 0
        for agent in agents:
            print(c(agent, "1"))
            try:
                for m in install.setup(agent, remove=args.remove, slash_command=args.slash_command):
                    print("  " + m)
            except install.SetupError as e:
                print("  oops: %s" % e, file=sys.stderr)
                code = 1
        return code
    if not args.write and not args.remove and not args.slash_command:
        print(install.printed(args.agent))
        print("\n(or run `oops setup %s --write` to add these for you, with a backup)" % args.agent)
        return 0
    try:
        for m in install.setup(args.agent, remove=args.remove, slash_command=args.slash_command):
            print(m)
    except install.SetupError as e:
        print("oops: %s" % e, file=sys.stderr)
        return 1
    return 0


def cmd_snapshot(args) -> int:
    root = project_root(args.cwd or os.getcwd())
    if root is None:
        print("oops: not inside a git project.", file=sys.stderr)
        return 1
    store = Store(root)
    try:
        with store.lock():
            rec = store.snapshot({"agent": args.agent, "session": "manual", "event": args.event,
                                  "turn": "manual-%d" % int(time.time())})
    except StoreError as e:
        print("oops: %s" % e, file=sys.stderr)
        return 1
    if args.cwd is None:
        print("Snapshot %d taken (%d ms)." % (rec["id"], rec["ms"]))
    return 0


def cmd_maintain(args) -> int:
    root = project_root(args.cwd or os.getcwd())
    if root is None:
        return 1
    store = Store(root)
    if not store.exists():
        return 0
    try:
        print(store.maintain(keep_days=args.days))
    except StoreError as e:
        print("oops: %s" % e, file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="oops", description="Take back what your AI coding agent just did.")
    ap.add_argument("--version", action="version", version="oops %s" % __version__)
    sub = ap.add_subparsers(dest="cmd")

    def undo_flags(p):
        p.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
        p.add_argument("--force", action="store_true",
                       help="put back whole files, even ones edited since the turn (no line merge)")
        p.add_argument("--dry-run", action="store_true", help="only show what would be put back; change nothing")

    p = sub.add_parser("undo", help="undo the last agent turn (or turn N)")
    p.add_argument("turn", nargs="?", type=int)
    p.add_argument("--file", action="append", help="only this file or folder (repeatable)")
    p.add_argument("--step", type=int, metavar="K", help="only tool call K of the turn (numbered in `oops diff N`)")
    undo_flags(p)
    p = sub.add_parser("redo", help="take back the last undo")
    undo_flags(p)
    p = sub.add_parser("list", help="recent agent turns")
    p.add_argument("-n", type=int, default=15)
    p.add_argument("--all", action="store_true", help="include your undos")
    p = sub.add_parser("diff", help="what a turn changed, step by step")
    p.add_argument("turn", nargs="?", type=int)
    p.add_argument("--step", type=int, metavar="K", help="only tool call K")
    p = sub.add_parser("blame", help="which agent turn last wrote each line of a file")
    p.add_argument("path")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub.add_parser("status", help="hooks, snapshot store and speed")
    p = sub.add_parser("setup", help="connect oops to your agents (all it finds, or the one named)")
    p.add_argument("agent", nargs="?", choices=hook.AGENTS,
                   help="only this agent; without --write, print its hooks to add by hand")
    p.add_argument("--write", action="store_true", help="edit the agent's config (with a backup)")
    p.add_argument("--remove", action="store_true", help="take oops's hooks (and /oops) out again")
    p.add_argument("--slash-command", action="store_true",
                   help="also add /oops to Claude Code, to undo from the chat (asks you before changing files)")
    p = sub.add_parser("snapshot", help="take a snapshot now")
    p.add_argument("--cwd", help=argparse.SUPPRESS)
    p.add_argument("--event", default="manual", help=argparse.SUPPRESS)
    p.add_argument("--agent", default="manual", help=argparse.SUPPRESS)
    p = sub.add_parser("maintain", help="compact the store and drop old snapshots")
    p.add_argument("--days", type=float, default=7.0)
    p.add_argument("--cwd", help=argparse.SUPPRESS)
    p = sub.add_parser("hook", help=argparse.SUPPRESS)
    p.add_argument("event")
    p.add_argument("--agent", choices=hook.AGENTS, required=True)

    for stream in (sys.stdout, sys.stderr):  # a Windows pipe is cp1252: print "?" rather than crash on "✓"
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")) or argv[0].isdigit():
        argv = ["undo", *argv]  # plain `oops`, `oops -y`, `oops 7` all mean undo
    args = ap.parse_args(argv)
    if args.cmd == "hook":
        return hook.run(args.event, args.agent)
    try:
        if args.cmd == "undo":
            return cmd_undo(args)
        return dispatch(args)
    except StoreError as e:
        print("oops: %s" % e, file=sys.stderr)
        return 2


def dispatch(args) -> int:
    return {"redo": lambda a: cmd_undo(a, redo=True), "list": cmd_list, "diff": cmd_diff, "status": cmd_status,
            "setup": cmd_setup, "snapshot": cmd_snapshot, "maintain": cmd_maintain, "blame": cmd_blame}[args.cmd](args)
