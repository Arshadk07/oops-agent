import io
import json

import pytest
from test_cli import oops

from oops_agent import guard, hook, install
from oops_agent.cli import main
from oops_agent.store import Store, home, project_root

ROOT = "/work/proj"  # nothing is run or read: the paths needn't exist

ASK = [
    # pushes that destroy what is on the remote
    "git push --force",
    "git push -f origin main",
    "git push --force-with-lease",
    "git push --force-with-lease=main:abc123 origin main",
    "git push origin main --force",
    "git push origin +main",
    "git push origin :old-branch",
    "git push --delete origin old-branch",
    "git push --mirror",
    "git -C sub push -fu origin main",
    "/usr/bin/git push --force",
    # ignored files and git's own data: not in any snapshot
    "git clean -fdx",
    "git clean -fX",
    "git clean -d --force -x",
    "git stash clear",
    "git stash drop stash@{0}",
    "rm -rf .git",
    "rm -rf src/../.git/refs",
    # files outside the project, or all of it
    "rm -rf ~/Documents",
    "rm -rf ~",
    "rm -rf ~/",
    "rm -rf $HOME/.config",
    'rm -rf "$HOME"',
    "rm -rf ${HOME}/x",
    "rm -rf /",
    "rm -rf /*",
    "rm -rf ../other-project",
    "rm -rf .",
    "rm -rf $PWD",
    "rm -- -weird ../x",
    "rmdir /srv/empty",
    "mv ~/.ssh/id_rsa key",
    "mv src /srv/www",
    "find / -name '*.log' -delete",
    "find ~ -type f -exec rm {} +",
    "find . -delete",
    # databases
    "psql -c 'DROP TABLE users'",
    'psql "$DATABASE_URL" -c "truncate table events"',
    'mysql -e "drop database prod"',
    "sqlite3 app.db 'DROP TABLE users;'",
    'echo "DROP SCHEMA public CASCADE" | psql mydb',
    "psql mydb <<SQL\nDROP TABLE a;\nSQL",
    "psql mydb <<< 'TRUNCATE logs'",
    "dropdb prod",
    "mysqladmin -u root drop prod",
    # infrastructure, containers, disks
    "terraform destroy",
    "terraform -chdir=infra destroy -auto-approve",
    "terraform apply -destroy",
    "tofu destroy",
    "pulumi destroy --yes",
    "kubectl delete ns prod",
    "kubectl -n prod delete deployment api",
    "helm uninstall api",
    "docker volume rm pgdata",
    "docker system prune -af",
    "podman volume prune",
    "docker compose down -v",
    "docker-compose -f dev.yml down --volumes",
    "dd if=/dev/zero of=/dev/sda bs=1M",
    "mkfs.ext4 /dev/sdb1",
    "mkfs -t ext4 /dev/sdb1",
    "wipefs -a /dev/sdb",
    "echo x > /dev/sda",
    # the same commands behind what a shell allows in front of, around and after them
    "sudo rm -rf /var/lib/app",
    "sudo -u deploy git push --force",
    "FOO=1 env BAR=2 git push --force",
    "npm test && git push -f",
    "git status; rm -rf ~/x",
    "true || git push -f",
    "make build | tee log; terraform destroy",
    "timeout 30 git push --force",
    "nohup terraform destroy &",
    "command rm -rf ~/x",
    "xargs rm -rf /data < list.txt",
    "if true; then git push -f; fi",
    "echo $(git push --force)",
    "(cd /srv && rm -rf releases)",
    'bash -c "cd /srv && rm -rf releases"',
    "sh -c 'git push -f'",
    "bash -lc 'git push -f origin main'",
    'sudo bash -c "sh -c \'git push --force\'"',
    'eval "git push --force"',
    "bash <<EOF\ngit push --force\nEOF",
    "echo 'git push --force' | sh",
    "git \\\n  push \\\n  --force",
    "cd .. && rm -rf proj",
    "cd /srv; rm -rf releases",
    "cd && rm -rf projects",
    # $'...' and $"..." are quotes
    "rm -rf $'/'",
    "rm -rf $'/srv/data'",
    'rm -rf $"/srv/data"',
    "git push $'--force'",
    # substitutions run even inside double quotes
    'echo "$(git push --force)"',
    'echo "status: `git push -f origin main`"',
    'VERSION="$(terraform destroy -auto-approve)"',
    'echo "a $(echo "$(kubectl delete ns prod)") b"',
    'git commit -m "done $(rm -rf ~/x)"',
    # too deep to read is a reason to ask, not a pass
    """bash -c "bash -c \\"bash -c \\\\\\"bash -c 'bash -c ls'\\\\\\"\\"\"""",
    'eval "eval \\"eval \\\\\\"eval \\\\\\\\\\\\\\"eval ls\\\\\\\\\\\\\\"\\\\\\"\\""',
    # the agent turning oops off
    "oops guard off",
    "oops setup --remove",
    "oops setup claude --remove",
    "~/.local/bin/oops guard off",
    "python -m oops_agent guard off",
    "python3 -I -m oops_agent setup --remove",
    "npm test; oops guard off && git push",
]

NO_ASK = [
    "",
    "rm -rf node_modules",
    "rm -rf build dist",
    "rm -rf ./src/utils",
    "rm .gitignore",
    "rm -rf .github",
    "rm -f /tmp/scratch.txt",
    'rm -rf "$BUILD_DIR/out"',
    "rm -rf $UNKNOWN",
    "mv src/a.py src/b.py",
    "touch a; rm a",
    "cd src && rm -rf ../build",
    "cd /tmp && rm -rf work",
    "find . -name '*.pyc' -delete",
    "find / -name '*.log'",
    "cp -r src /tmp/backup",
    "ls -la ~",
    "cat ~/.zshrc",
    "mkdir -p ~/x",
    # a plain push adds commits and a reset only moves what snapshots hold
    "git push",
    "git push origin main",
    "git push -u origin feature",
    "git push origin HEAD:main",
    "git push --dry-run --force",
    "git reset --hard HEAD~1",
    "git checkout -- .",
    "git clean -fd",
    "git clean -nfdx",
    "git stash",
    "git stash pop",
    "git stash list",
    # the words are there, the command isn't
    'echo "git push --force"',
    "echo 'rm -rf ~'",
    'git commit -m "git push --force is dangerous"',
    "git log --grep='drop table'",
    'grep -r "DROP TABLE" migrations/',
    "cat migrations/001_drop_table.sql",
    "printf 'DROP TABLE x' > migration.sql",
    'echo "terraform destroy"',
    "# git push --force",
    "ls # rm -rf ~",
    "cat > notes.md <<EOF\nrun git push --force to overwrite\nrm -rf ~\nEOF",
    "man rm",
    "which mkfs",
    # read-only, dry-run or local variants
    "psql -c 'select * from users'",
    'psql -c "select * from truncate_log"',
    "sqlite3 app.db .tables",
    "terraform plan -destroy",
    "terraform apply",
    "terraform destroy -help",
    "kubectl get pods",
    "kubectl apply -f k8s/",
    "kubectl delete pod x --dry-run=client",
    "helm list",
    "docker compose down",
    "docker rm -f web",
    "docker volume ls",
    "docker run --rm -v $PWD:/app img",
    "dd if=/dev/zero of=./disk.img bs=1M count=10",
    "dd if=in of=/dev/null",
    "echo done > /dev/null",
    "wipefs /dev/sdb",
    "npm run build && npm test 2>&1 | tail -5",
    "echo $'git push --force'",
    'echo "$(git status)" "`date`"',
    'echo "costs \\$(5) and \\`ticks\\`"',
    "echo '$(git push --force)'",
    'echo "$((1 + 2))"',
    "bash -c \"bash -c 'git status'\"",
    "oops guard on",
    "oops guard status",
    "oops undo --dry-run",
    "oops setup",
    "python -m pytest -q",
    "python3 -m oops_agent status",
    # not a shell command this module can read with confidence: no opinion
    "rm -rf 'unterminated",
    'git push --force "oops',
    "cat <<",
]


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setenv("HOME", "/home/dev")


@pytest.mark.parametrize("command", ASK)
def test_asks_before_what_oops_cannot_undo(desk, command):
    assert guard.check(command, ROOT, ROOT), command


@pytest.mark.parametrize("command", NO_ASK)
def test_no_question_for_what_is_harmless_or_undoable(desk, command):
    assert guard.check(command, ROOT, ROOT) is None, command


def test_the_tables_are_big_enough():
    assert len(ASK) >= 40 and len(NO_ASK) >= 40 and len(set(ASK + NO_ASK)) == len(ASK + NO_ASK)


def test_words_come_out_as_the_command_would_get_them():
    words = [v for k, v in guard.tokens("""a 'b c' "d \\"e\\" $F" g\\ h i'j'"k" 2>/dev/null # x""") if k == "w"]
    assert words == ["a", "b c", 'd "e" $F', "g h", "ijk", "/dev/null"]
    cmds = guard.commands("A=1 sudo -u x env B=2 git push | tee out.log && cat <<-EOF\n\tbody\n\tEOF\necho next")
    assert [guard.unwrap(c.argv) for c in cmds] == [["git", "push"], ["tee", "out.log"], ["cat"], ["echo", "next"]]
    assert cmds[2].input == ["\tbody"] and cmds[1].feed is cmds[0]


def test_inside_a_real_project_the_root_is_found_from_git(project, desk):
    sub = project / "src"
    assert guard.check("rm -rf ../.git", str(sub))
    assert guard.check("rm -rf ..", str(sub))
    assert guard.check("rm -rf utils ../README.md", str(sub)) is None


# ----------------------------------------------------------------------------- in the hook


def claude(project, command, **extra):
    return {"session_id": "s", "cwd": str(project), "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": command}, "tool_use_id": "t1", **extra}


def answer(capsys, event, agent, payload) -> str:
    capsys.readouterr()
    assert hook.run(event, agent, io.StringIO(json.dumps(payload))) == 0
    return capsys.readouterr().out


def test_off_by_default(project, capsys):
    assert answer(capsys, "PreToolUse", "claude", claude(project, "git push --force")) == ""
    assert not (home() / "guard").exists()


def test_claude_code_is_told_to_ask_and_the_snapshot_is_still_taken(project, capsys):
    assert main(["guard", "on"]) == 0
    out = json.loads(answer(capsys, "PreToolUse", "claude", claude(project, "npm test && git push --force")))
    decision = out["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse" and decision["permissionDecision"] == "ask"
    reason = decision.pop("permissionDecisionReason")
    assert "forced `git push`" in reason and "oops guard off" in reason
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}
    assert Store(project_root(str(project))).last()["event"] == "pre"

    for harmless in ("rm -rf node_modules", 'echo "git push --force"', "git push", "rm -rf 'unterminated"):
        assert answer(capsys, "PreToolUse", "claude", claude(project, harmless)) == ""
    assert answer(capsys, "PostToolUse", "claude", claude(project, "git push --force")) == ""
    assert main(["guard", "off"]) == 0
    assert answer(capsys, "PreToolUse", "claude", claude(project, "git push --force")) == ""


def test_copilot_cli_is_told_to_ask_in_its_own_format(project, capsys):
    main(["guard", "on"])
    payload = {"sessionId": "s", "timestamp": 1, "cwd": str(project), "toolName": "bash",
               "toolArgs": {"command": "terraform destroy"}}
    out = json.loads(answer(capsys, "preToolUse", "copilot", payload))
    assert out["permissionDecision"] == "ask" and "terraform destroy" in out["permissionDecisionReason"] and len(out) == 2
    payload["toolArgs"] = json.dumps({"command": "kubectl delete ns prod"})  # its docs type toolArgs as "unknown"
    assert json.loads(answer(capsys, "preToolUse", "copilot", payload))["permissionDecision"] == "ask"
    payload["toolArgs"] = {"command": "ls"}
    assert answer(capsys, "preToolUse", "copilot", payload) == ""
    payload.update(toolName="edit", toolArgs={"command": "git push --force"})
    assert answer(capsys, "preToolUse", "copilot", payload) == ""


def test_agents_whose_hooks_cannot_ask_are_left_alone(project, capsys):
    main(["guard", "on"])
    force = {"command": "git push --force"}
    assert answer(capsys, "PreToolUse", "codex", {"session_id": "s", "turn_id": "t", "cwd": str(project), "tool_name": "Bash",
                                                  "tool_input": force, "tool_use_id": "1"}) == ""
    assert answer(capsys, "BeforeTool", "gemini", {"session_id": "s", "cwd": str(project), "tool_name": "run_shell_command",
                                                   "tool_input": force}) == ""
    cursor = {"conversation_id": "c", "generation_id": "g", "workspace_roots": [str(project)], "tool_name": "Shell",
              "tool_input": force, "tool_use_id": "1"}
    assert json.loads(answer(capsys, "preToolUse", "cursor", cursor)) == {"permission": "ask"}  # as before: not enforced
    # Cursor also runs Claude Code's hooks; its answer format is not Claude Code's
    assert answer(capsys, "PreToolUse", "claude", claude(project, "git push --force", cursor_version="3.1")) == ""


@pytest.mark.parametrize("tool_input", [None, "git push --force", ["git push --force"], {}, {"command": None},
                                        {"command": ["git", "push", "--force"]}, {"command": "git push --force\0'"}])
def test_input_it_cannot_read_gets_no_opinion(project, capsys, tool_input):
    main(["guard", "on"])
    assert answer(capsys, "PreToolUse", "claude", dict(claude(project, ""), tool_input=tool_input)) == ""


def test_a_bug_in_guard_never_reaches_the_agent(project, capsys, monkeypatch):
    main(["guard", "on"])
    monkeypatch.setattr(guard, "_scan", lambda *a: 1 / 0)
    assert answer(capsys, "PreToolUse", "claude", claude(project, "git push --force")) == ""
    monkeypatch.setattr(guard, "check", lambda *a: 1 / 0)
    assert answer(capsys, "PreToolUse", "claude", claude(project, "git push --force")) == ""
    lost = {"tool_name": "Bash", "tool_input": {"command": "rm -rf ../x"}, "cwd": "/nonexistent"}
    assert answer(capsys, "PreToolUse", "claude", lost) == ""


# ----------------------------------------------------------------------------- the command


def test_guard_on_off_status_and_check(project, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setattr(install, "check_interpreter", lambda: None)
    monkeypatch.setattr(install, "works", lambda cmd: True)
    assert main(["guard"]) == 0
    out = capsys.readouterr().out
    assert "guard off" in out and "codex   no effect" in out and "hooks not installed" in out
    assert main(["setup", "claude", "--guard"]) == 0
    out = capsys.readouterr().out
    assert "guard on" in out and install.installed()["claude"] and (home() / "guard").exists()
    assert "hooks not installed" not in [ln for ln in out.splitlines() if ln.strip().startswith("claude")][-1]
    assert "guard   on" in oops(["status"], project).stdout
    r = oops(["guard", "check", "git push --force"], project)
    assert r.stdout.startswith("ask: a forced `git push`")
    assert oops(["guard", "check", "rm -rf node_modules"], project).stdout.startswith("no question")
    assert main(["setup", "--remove"]) == 0
    assert not (home() / "guard").exists() and "guard   on" not in oops(["status"], project).stdout


@pytest.mark.parametrize("command, asks", [
    ("rm -rf $'it\\'s' /", True),
    ("echo \"$(echo ')'; git push --force)\"", True),
    ("oops setup --rem codex", True),
    ("python3 -moops_agent guard off", True),
    ("python -m oops_agent.cli guard off", True),
    ("oops guard status", False),
    ("oops setup --guard", False),
    ("echo $'hi'", False),
])
def test_quoting_and_shortened_forms_do_not_slip_past(tmp_path, command, asks):
    from oops_agent.guard import check
    assert bool(check(command, str(tmp_path), str(tmp_path))) == asks
