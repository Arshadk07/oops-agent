"""The tools the benchmark can run. Add an adapter's class here to make it selectable."""
from .git_baselines import GitCheckout, GitCheckpoint, GitStash
from .oops import Oops

TOOLS = {t.name: t for t in (Oops, GitCheckpoint, GitStash, GitCheckout)}
