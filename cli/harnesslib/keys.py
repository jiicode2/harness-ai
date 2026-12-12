"""The answer keys are not changed together with what they grade.

Whoever corrects both the paper and the answer key always raises the grade. This module lists, without a
model, what a branch changes compared with its base, and refuses the change when it touches both sides:

- the answer key: a fixture's `expected.json`, `traps.md` or `tasks/`, the fixture grader
  (`cli/harnesslib/fixtures.py`) or any `*grade.py` (the task grader `task_grade.py`, the design grader
  `place_grade.py`, the plugin's graders);
- what is graded: a skill (`skills/`, `plugins/ai-sdlc/skills/`), a `runs/` folder, `fixtures/results.jsonl`.

Each side may change alone. Both together pass only when the pull request carries the label
`owner-agreed: answer key`, read from the event of the CI run (`GITHUB_EVENT_PATH`, or `--event`). A label
is set on the forge, outside the diff: the agent that writes the change cannot grant it by writing a file,
and `.claude/settings.json` denies it the commands that name it. Until 2026-12-12 the agreement was a marker
in the plan, which the agent wrote itself (audit of row N47)."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import progress

LABEL = "owner-agreed: answer key"
EVENT_ENV = "GITHUB_EVENT_PATH"
GRADER = "cli/harnesslib/fixtures.py"
RESULTS = "fixtures/results.jsonl"
KEY_NAMES = ("expected.json", "traps.md")
SKILL_ROOTS = ("skills/", "plugins/ai-sdlc/skills/")
SHOWN = 4


def _is_run(path: str) -> bool:
    return "runs" in path.split("/")[:-1]


def is_key(path: str) -> bool:
    """An answer key or a grader. A run keeps copies of what it was graded with: they are not the key."""
    if _is_run(path):
        return False
    parts = path.split("/")
    name = parts[-1]
    if path == GRADER or (name.endswith("grade.py") and not name.startswith("test_")):
        return True
    if parts[0] != "fixtures" or len(parts) < 3:
        return False
    return name in KEY_NAMES or "tasks" in parts[1:-1]


def is_graded(path: str) -> bool:
    """What an answer key grades: a skill, the record of a run, the results file."""
    return path == RESULTS or path.startswith(SKILL_ROOTS) or _is_run(path)


def agreed(event: str | None) -> bool:
    """True if the pull request of this CI event carries the owner's label. No event, no agreement."""
    if not event:
        return False
    try:
        with open(event, encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        return False
    pull = payload.get("pull_request") if isinstance(payload, dict) else None
    labels = pull.get("labels") if isinstance(pull, dict) else None
    return any(isinstance(label, dict) and label.get("name") == LABEL for label in labels or [])


def _sample(paths: list[str]) -> str:
    return ", ".join(paths[:SHOWN]) + (f" and {len(paths) - SHOWN} more" if len(paths) > SHOWN else "")


def check(repo: str, base: str = "origin/main", event: str | None = None) -> list[str]:
    """What refuses the change: an empty list if it does not touch both the answer key and what it grades."""
    code, _ = progress._git(repo, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if code != 0:
        return [f"the base {base} is not a commit of this repository: the changed files cannot be listed"]
    changed = progress.changed_paths(repo, base)
    if changed is None:
        return ["not a git repository: the changed files cannot be listed"]
    key_side = sorted(p for p in changed if is_key(p))
    graded_side = sorted(p for p in changed if is_graded(p))
    if not key_side or not graded_side or agreed(event):
        return []
    return [f"the change touches the answer key ({_sample(key_side)}) together with what it grades "
            f"({_sample(graded_side)}): split it in two pull requests, or ask the owner to set the label "
            f"\"{LABEL}\" on the pull request, which runs the check again"]


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="keys_command", required=True)
    chk = sub.add_parser("check", help="the change does not touch both an answer key and what it grades")
    chk.add_argument("repo", nargs="?", default=".")
    chk.add_argument("--base", default="origin/main")
    chk.add_argument("--event", default=None,
                     help=f"the CI event of the pull request, where the owner's label is read (default: ${EVENT_ENV})")
    return p


def main(argv: list[str] | None = None, args: argparse.Namespace | None = None) -> int:
    args = args or build_parser().parse_args(argv)
    errors = check(args.repo, args.base, args.event or os.environ.get(EVENT_ENV))
    if not errors:
        print("Answer keys: not changed together with a skill, a run or the results.")
        return 0
    print("Answer key guard:\n- " + "\n- ".join(errors), file=sys.stderr)
    return 2
