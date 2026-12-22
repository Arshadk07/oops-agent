"""The undo benchmark's own checks: every scenario can be passed, and the grader tells a perfect
undo from none at all. Neither test runs oops."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench" / "undo"))

import harness  # noqa: E402
import run  # noqa: E402
import scenarios as sc  # noqa: E402
from tools.base import Tool  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the scenarios use a POSIX shell, links and chmod")


def copy_project(src: Path, dst: Path) -> None:
    """Everything except the project's own .git."""
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True, ignore=lambda d, names: [".git"] if Path(d) == src else [])


def put_back(src: Path, project: Path) -> None:
    for child in project.iterdir():
        if child.name == ".git":
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    shutil.copytree(src, project, symlinks=True, dirs_exist_ok=True)


def perfect_tool(s: sc.Scenario):
    """Cheats: it reads the scenario's expected result. It shows the result is reachable."""
    class Perfect(Tool):
        name = "perfect"
        supports_step = True

        def turn_start(self, session, prompt):
            if not (self.sb.root / "start").exists():
                copy_project(self.sb.project, self.sb.root / "start")

        def undo(self, step=None):
            copy_project(self.sb.project, self.sb.root / "before-undo")
            put_back(self.sb.root / "start", self.sb.project)
            for path, keep in s.expect.items():
                if keep.content is None:
                    (self.sb.project / path).unlink()
                else:
                    harness.write(self.sb.project, path, keep.content)

        def redo(self):
            put_back(self.sb.root / "before-undo", self.sb.project)
    return Perfect


class Nothing(Tool):
    name = "nothing"
    supports_step = True

    def undo(self, step=None):
        pass

    def redo(self):
        pass


@pytest.mark.parametrize("s", sc.SCENARIOS, ids=lambda s: s.id)
def test_every_scenario_can_be_passed_and_is_not_passed_by_doing_nothing(s):
    perfect = run.run_scenario(s, perfect_tool(s))
    assert (perfect["result"], perfect["redo"], perfect["notes"]) == (harness.PASS, harness.REDO_OK, [])
    nothing = run.run_scenario(s, Nothing)
    assert nothing["result"] != harness.PASS, "a tool that does nothing must not pass"
    assert nothing["redo"] == harness.REDO_OK


def test_scenarios_are_documented():
    ids = [s.id for s in sc.SCENARIOS]
    assert len(ids) == len(set(ids)) and 30 <= len(ids) <= 40
    listed = (Path(run.__file__).parent / "SCENARIOS.md").read_text(encoding="utf-8")
    assert run.scenario_list_md() in listed, "run `python bench/undo/run.py --list` and update SCENARIOS.md"


def test_a_copy_only_counts_if_git_can_still_reach_it(tmp_path):
    sb = harness.Sandbox()
    try:
        harness.write(sb.project, "a.txt", "committed\n")
        sb.git("init", "-q")
        sb.git("add", "-A")
        sb.git("commit", "-qm", "init")
        tool = Nothing()
        tool.prepare(sb)
        assert harness.has_copy(sb, tool, b"committed\n")
        sb.sh("printf 'dangling\\n' | git hash-object -w --stdin")
        assert not harness.has_copy(sb, tool, b"dangling\n")
    finally:
        sb.close()


def test_check_fails_on_a_worse_result_only(tmp_path, capsys):
    expected = tmp_path / "expected.json"
    expected.write_text('{"scenarios": {"a": {"result": "PARTIAL", "redo": "ok"}}}')

    def report(result, redo="ok"):
        return {"scenarios": [{"id": "a", "result": result, "redo": redo}]}
    assert run.check(report("PARTIAL"), expected) == 0
    assert run.check(report("PASS"), expected) == 0
    assert run.check(report("LOST-RECOVERABLE"), expected) == 1
    assert run.check(report("PARTIAL", redo="FAIL"), expected) == 1
    assert run.check(report("N/A", redo="-"), expected) == 1
    assert run.check({"scenarios": []}, expected) == 1
