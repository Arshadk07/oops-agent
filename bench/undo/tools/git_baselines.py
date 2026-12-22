"""Baselines that need nothing but git.

git-checkout and git-stash are what people type when an agent made a mess and no tool was
watching: they know nothing about the turn, so they act on the whole working tree.

git-checkpoint is the usual design of a checkpoint or rewind feature, written with plain git: copy
the whole project when the turn starts, put that copy back on undo. It stands for the approach,
not for any product.
"""
from .base import Tool, tool_dir


class GitCheckout(Tool):
    name = "git-checkout"
    title = "`git checkout -- . && git clean -fd` (throw away everything uncommitted)"
    supports_redo = False

    def version(self) -> str:
        return self.git_version()

    def undo(self, step: int | None = None) -> None:
        self.run(["git", "checkout", "--", "."])
        self.run(["git", "clean", "-fd"])


class GitStash(Tool):
    name = "git-stash"
    title = "`git stash -u` (shelve everything uncommitted), redo = `git stash pop`"

    def version(self) -> str:
        return self.git_version()

    def undo(self, step: int | None = None) -> None:
        self.run(["git", "stash", "push", "-u"])

    def redo(self) -> None:
        self.run(["git", "stash", "pop"])


class GitCheckpoint(Tool):
    name = "git-checkpoint"
    title = "copy of the project at the start of the turn, put back whole on undo"

    def prepare(self, sb) -> None:
        super().prepare(sb)
        self.index = {"GIT_INDEX_FILE": str(tool_dir(sb, "git-checkpoint") / "index")}
        self.at_turn_start = self.before_undo = None

    def version(self) -> str:
        return self.git_version()

    def _save(self) -> str:
        """Every file git doesn't ignore, as a tree in the project's object database. The
        project's own index is not used."""
        self.run(["git", "read-tree", "--empty"], env=self.index)
        self.run(["git", "add", "-A", "."], env=self.index)
        return self.run(["git", "write-tree"], env=self.index).stdout.decode().strip()

    def _put_back(self, tree: str | None) -> None:
        if not tree:
            return
        self.run(["git", "read-tree", tree], env=self.index)
        self.run(["git", "checkout-index", "-a", "-f"], env=self.index)
        self.run(["git", "clean", "-fd"], env=self.index)  # files the copy doesn't have

    def turn_start(self, session: str, prompt: str) -> None:
        self.at_turn_start = self._save()

    def undo(self, step: int | None = None) -> None:
        self.before_undo = self._save()
        self._put_back(self.at_turn_start)

    def redo(self) -> None:
        self._put_back(self.before_undo)
