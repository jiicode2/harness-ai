"""`change` subcommand: what a pull request changes in a harness, against its base.

`harness place review` reads one whole artifact as it stands. This command reads only what a change
touches, on both sides: the version the branch started from (the merge base) and the version it ends on.

  harness change scope [repo] [--base origin/main] [--head HEAD]
        the harness artifacts the change touches (skills and their files, agents, instruction files,
        scoped rules, commands, hooks, agent settings, CI workflows, gates, the harness configuration, the
        code a skill, a workflow or a hook calls, the guardrails a rule names), their changed lines numbered
        on each side, and what the existing collectors count before and after
  harness change review <file.json> [repo] [--base origin/main] [--head HEAD]
        the reviewer's pieces of that change, each placed by the grid of `harness place` on both sides:
        better, worse, same, added in its place, added out of place, lost, removed (dead weight),
        removed and held by nothing (a regression), waiting; then one overall line

Both read local commits only: no pull request number, no network, and uncommitted work is not read. A
`repo` inside a git repository is read from the top of that repository, and the output says so; a bare
repository is read as given.
`--before DIR --after DIR` compares two folders without git, as they are on disk; `repo`, `--base` and
`--head` are refused with them.

Format of the review file:
    {"purpose": "what the artifact is for", "start": "where the change starts from",
     "goal": "where it tries to go", "goal_source": "the pull request's title",
     "pieces": [{"piece": "Never push to main", "answers": {"nature": "limit", "bypass_limit": "dev"},
                 "before": {"current": "skill", "evidence": "skills/x/SKILL.md:12"},
                 "after": {"current": "server_protection", "evidence": ".github/rules.json:3"}}],
     "untouched": [{"evidence": "skills/x/SKILL.md:20-22", "why": "rewording"}]}
One set of answers serves both sides of a piece: its kind cannot change between before and after to move
the result. `before` is null for a piece the change adds, `after` for one it removes. Every evidence must
exist on its side, and at least one evidence of a piece must sit on a line the change touches: the rest
of the file is `harness place review`'s to read. A `current` that names a program or a setting is refused
when every evidence of that side sits in a text an agent reads, and a `current` that names a text when
every evidence sits in code, a hook, a workflow or a setting. A sentence may document a check that already
exists: a program cited on lines the change leaves as they were is accepted, and the piece's line says
that the program was not changed by this change. A program or a setting that has a file in the repository
needs at least one evidence in code, a hook, a workflow or a setting on that side: a file of no known
family (a `package.json`, a `Makefile`, a checklist) next to the sentence does not lift the refusal. A
holder that has no file in the repository (a protection set on the forge) is not refused: the piece's
line says the command read nothing that confirms it.

What must be covered is the unit: a run of added or changed lines between two blank lines. In a text an
agent reads (a prose file, or any skill, agent, command, prompt, instruction file or scoped rule, `.mdc`
included), a markdown heading starts a unit and holds on to the paragraph that follows it, and each
top-level list item, bullet or numbered, is a unit of its own with its continuation and nested lines, also
when no blank line separates the items; a paragraph of plain sentences stays one unit. The top level of a
list is the indentation of its first item, spaces or a tab, so an indented list is cut item by item too;
the items nested under another are not units. A numbered line starts an item only when its number is 1 or
when it follows a list line with no blank line between: a sentence wrapped before "2026." is not cut. A
front matter (a first line `---` to the next `---`) is one unit, whatever lists it holds. Every unit of a
harness artifact that is not code is covered by the evidence of a piece or by one `untouched` entry, which
sets one unit aside with its reason (`"side": "before"` for removed lines) and stays inside it.

A file that is not text keeps the review from being decided only when it is the artifact that must be
read (`MUST_BE_READ`); another one (an image in a skill's folder) is listed as not read. When one side
only is not text, the two sides are not compared: the readable side is cut into units as an added or a
removed file, to be covered like any other, and the output says so.

What the command decides, and the reviewer does not: the result of each piece, which units no piece
covers, and the overall line (`OVERALL_RULE`). What it cannot know is in `SCOPE_NOT_MEASURED` and
`REVIEW_NOT_MEASURED`.

Exit codes: 0 decided with no regression (also `scope`), 3 a regression or not decided, 2 invalid input.
Python 3.10+, standard library only."""
from __future__ import annotations

import argparse
import contextlib
import difflib
import filecmp
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from typing import Any, Callable, Iterator

from . import facts, fresh, keys, maturity, place, progress, review
from .github import BULLET_RE, iter_rules, parse_rules

SCHEMA = "harness-change/1"
REGRESSION = 3
# `python3 <prefix><script>.py" <subcommand> <action>`: a word counts only when it is a bare lowercase
# token, so `<repo>`, `.`, a flag or a path ends the subcommand. `cli/tests/test_own_rules.py` reads the
# shipped skills with the same pattern.
CLI_CALL = re.compile(r'python3\s+(\S*?)(harness|ai_sdlc)\.py"?((?:[ \t]+[a-z][a-z-]*(?![\w<>./"-]))*)')
MAX_SUBCOMMAND_WORDS = 2
PLUGIN_ROOT = "${CLAUDE_PLUGIN_ROOT}/"
DEFAULT_BASE, DEFAULT_HEAD = "origin/main", "HEAD"
# What `review.kind_of` does not name and a change to a harness still touches. The agent's settings are
# `review.SETTINGS_NAMES`; the two paths below are written nowhere else as constants: the folder is the
# one `docs/agents/gates.json` lives in, the file is what `harness target` and `harness ignore` write.
GATES_DIR = "docs/agents/"
HARNESS_CONFIG = ".harness/config.json"
GUARDRAIL_FILES = frozenset(m for markers in facts.GUARDRAIL_MARKERS.values() for m in markers)
KIND_NAMES = {
    "skills": "skill", "skill_files": "file of a skill", "instructions": "instruction file",
    "rules": "scoped rule", "agents": "agent", "commands": "command", "prompts": "prompt file",
    "hooks": "hook", "settings": "agent settings", "mcp": "MCP file", "plugins": "plugin manifest",
    "workflows": "CI workflow", "gates": "team checklist or gate", "harness": "harness configuration",
    "code": "code a skill, a workflow or a hook calls or carries",
    "guardrails": "guardrail a rule names, or a linter or review file",
}
SHORT_KINDS = {"code": "code", "guardrails": "guardrail"}
# Code and guardrails are reviewed as code: their changed lines can be cited by a piece, they do not have to be.
UNCOVERED_KINDS = ("code", "guardrails")
REFERENCED = ("skills", "skill_files", "agents", "commands")       # prose that cites paths and CLI calls
RULED = ("instructions", "rules")                                  # where the rule convention is read
CALLERS = ("workflows", "hooks")                                   # files whose text names the scripts they run
# Where the evidence of a piece sits: in a text an agent reads, or in what a machine runs or applies.
TEXT_KINDS = ("instructions", "rules", "skills", "agents", "commands", "prompts")
PROGRAM_KINDS = ("code", "guardrails", "hooks", "workflows", "settings", "mcp")
# The destinations a program or a setting of the repository holds: the guards of `place.GUARD_REACH` that
# hold the agent or everyone in the repository. An organisation's guards (reach 3) are not files of it.
PROGRAM_HOLDERS = tuple(d for d, reach in place.GUARD_REACH.items() if reach < 3)
# Among them, those the grid (`placement.json`, field `where`) puts outside the files of the repository:
# "on the forge", or "No file". Nothing in the repository can be cited for them but the sentence that
# says so: they are not refused, and the piece's line says nothing read confirms them.
OUTSIDE_WHERE = re.compile(r"\bon the forge\.?$|^No file\b")
# The artifacts that must themselves be read: one that is not text keeps the review from being decided.
# Another file that is not text (an image, a PDF or a font in a skill's folder) is listed as not read.
MUST_BE_READ = ("skills", "agents", "commands", "prompts", "instructions", "rules", "hooks", "settings", "harness")
HEADING = re.compile(r"#{1,6}\s")
# A list line: its indentation (spaces or a tab), then a bullet or a number. Which of them starts a unit is
# decided by `_marks`: the indentation of the first item of a run is the top level of that list.
LIST_ITEM = re.compile(r"([ \t]*)([-*+]|(\d{1,9})[.)])\s+\S")
FRONT_MATTER_FENCE = "---"
TAB_WIDTH = 4
UNIT_RULE = ("a unit is a run of changed lines between blank lines; in a text an agent reads, a heading starts "
             "one and keeps the paragraph that follows it, and each top-level list item, bullet or numbered, is "
             "one unit with its continuation and nested lines, also when no blank line separates the items. The "
             "top level of a list is the indentation of its first item, spaces or a tab; an item indented as far as "
             "the text of the item above it is nested under it and is not a unit. A numbered line starts an item only when its number is 1 or when it follows "
             "a list line with no blank line between. A front matter, a first line `---` to the next `---`, is "
             "one unit")
# Words of a sentence that forbids or requires: a unit set aside that holds one is told as such. It is a
# hint for whoever reads the review, in English and in French, not a reading of the sentence.
RULE_WORDS = re.compile(r"\b(?:never|always|must|do not|don't|jamais|toujours|interdit|ne (?:pas|jamais))\b", re.I)
INSIDE_LINE = re.compile(r"[\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029\r]")   # what `str.splitlines` also cuts at
SCRIPT_TOKEN = re.compile(r"[\w.${}/-]+")
MAX_DIFF_LINES = 20000         # beyond this a file is one changed block: no line-by-line comparison
TEXT_SHOWN = 12                # lines of a hunk kept in the JSON output, per side
LINE_SHOWN = 90
LISTED = 30                    # other changed files and commits listed in the markdown output
OUTCOMES = ("better", "worse", "same", "added_in_place", "added_out_of_place", "lost", "removed", "removed_unheld",
            "waiting")
OUTCOME_LABELS = {"better": "better", "worse": "worse", "same": "same", "added_in_place": "added, in its place",
                  "added_out_of_place": "added, out of place", "lost": "lost", "removed": "removed",
                  "removed_unheld": "removed, held by nothing", "waiting": "waiting"}
PROGRESS = ("better", "removed")
REGRESS = ("worse", "added_out_of_place", "lost", "removed_unheld")
# The order the pieces are told in: what regresses first, then what waits for the author, then the rest.
TOLD_ORDER = ("worse", "added_out_of_place", "lost", "removed_unheld", "waiting", "better", "removed", "same",
              "added_in_place")
OVERALL_RULE = ("not decided: a piece waits for an answer, a changed unit of a harness artifact that is not code or "
                "a guardrail is covered by no piece and set aside by no reason, or an artifact that must itself be "
                "read (a SKILL.md, an agent, a command, a prompt file, an instruction file, a scoped rule, a hook, "
                "agent settings, the harness configuration) cannot be read as text; progresses: at least one piece better or removed "
                "as dead weight, none worse, added out of place, lost or removed and held by nothing; regresses: at "
                "least one of those four, none better or removed as dead weight; mixed: both; no change of place: "
                "neither. A piece removed while it was out of place for another reason than dead weight (removed, "
                "held by nothing) regresses: the harness held it badly and now holds it not at all. If the rule no "
                "longer matters, the reviewer's answers send it to \"nothing\": it is then dead weight removed, "
                "which is progress.")
UNCOMMITTED = "uncommitted work: only commits are read"
SCOPE_NOT_MEASURED = (
    "what the changed text makes an agent do: only a blind run says it, the owner starts it, and one run is one "
    "draw (`harness bench plan --changed` prices one in this repository)",
    UNCOMMITTED,
    "ages and dates read from git (`harness fresh`, `harness rules`): the two sides are read as plain folders",
    "rule counts in a skill, an agent or a command: the rule convention (`Why:`, `Enforced by:`, a date) is read in "
    "instruction files and scoped rules only",
    "rules written where the convention does not look: in a file with a Rules or Forbidden heading, only the "
    "bullets under those headings or naming a guardrail are counted (without such a heading, every bullet outside "
    "the process, commands and CI sections); the bullets a change adds elsewhere are counted on their own line, "
    "not as rules",
    "whether a guardrail named after `Enforced by:` really checks its rule: only that the path exists, and only "
    "in the root instruction files (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`), not in a "
    "scoped rule or a nested instruction file",
    "whether a call to another script than this CLI resolves, and calls on the before side against the CLI of "
    "that time: every call is read against the CLI that runs this command; a call written with no subcommand "
    "word (a placeholder, a flag) is not judged",
    "the level checks say the shape of the instruction file, not that the agents work better",
)
REVIEW_NOT_MEASURED = (
    "whether the cut into pieces and the answers are right: the command guarantees that the same answers give "
    "the same result and that each evidence sits where it says, not that the reader read well",
    "whether every rule of a covered unit was read: a unit is a paragraph or one top-level list item, and one "
    "evidence on any of its lines covers it, however many sentences it holds, and however many items are "
    "nested under it: nested items are not units; a list item written inside a fenced code block is cut like "
    "any other, and the closing fence stays with the last one; a file whose first line is `---` is read as "
    "opening a front matter down to the next `---` line, wherever that line is, as one unit",
    "whether a reason given to set a unit aside is a good one: it is printed, not judged",
    "whether a piece is held where the reviewer says: the command refuses only a program or a setting no "
    "evidence on that side is in code, a hook, a workflow or a setting, and a text whose every evidence sits "
    "in a program or a setting; it says when the program cited was not changed by the change, and reads "
    "nothing for a holder set on the forge",
    "whether the change reaches the goal written above: purpose, start and goal are printed as given",
    "whether a piece counted as lost, or removed and held by nothing, was still needed: both count as a "
    "regression until the reviewer's answers say the piece is nothing to write",
)
JUDGED_NOTE = ("These lines rest on the reviewer's answers: the cut of the change into pieces, their kind, where "
               "the reviewer places each on each side, and the sentences above. Same answers, same result.")


# --- The two sides of a change ---------------------------------------------------------------------

class Sides:
    """The two versions of a repository as two folders, and what changed between them."""

    def __init__(self, before: str, after: str, changes: list[dict[str, Any]], meta: dict[str, Any]):
        self.roots = {"before": before, "after": after}
        self.changes = changes
        self.meta = meta
        self._index()
        self._hunks: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}
        self._units: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}
        self.kind_of: Callable[[str], str | None] = lambda rel: None      # set by `scope`, which knows the kinds

    def _index(self) -> None:
        self.by_path = {side: {c[side]: c for c in self.changes if c[side]} for side in ("before", "after")}

    def split(self, change: dict[str, Any]) -> None:
        """A rename told as a file removed and a file added, each naming the other path: the two sides
        are then read apart."""
        self.changes.remove(change)
        self.changes += [{"status": "removed", "before": change["before"], "after": None, "moved": change["after"]},
                         {"status": "added", "before": None, "after": change["after"], "moved": change["before"]}]
        self.changes.sort(key=lambda c: c["after"] or c["before"])
        self._index()

    def text(self, side: str, rel: str | None) -> str | None:
        """The text of a file on one side, its line ends kept as they are; None when it is not there or
        is not text."""
        if not rel or os.path.normpath(rel).startswith(("..", os.sep)):
            return None
        try:
            with open(os.path.join(self.roots[side], rel), encoding="utf-8", newline="") as fh:
                return fh.read()
        except (OSError, UnicodeError):
            return None

    def hunks(self, change: dict[str, Any]) -> list[dict[str, Any]]:
        key = (change["before"], change["after"])
        if key not in self._hunks:
            texts = {side: self.text(side, change[side]) for side in ("before", "after")}
            # A side that is there and is not text is not compared with the other: the readable side is told
            # as a file added or removed, so its units are there to cover; the artifact says which side was
            # not read. Neither side read: no block.
            self._hunks[key] = hunks(texts["before"], texts["after"])
        return self._hunks[key]

    def units(self, change: dict[str, Any]) -> list[dict[str, Any]]:
        key = (change["before"], change["after"])
        if key not in self._units:
            path = change["after"] or change["before"]
            prose = path.lower().endswith(review.PROSE_SUFFIXES) or self.kind_of(path) in TEXT_KINDS
            self._units[key] = units(self.hunks(change), self.text("before", change["before"]),
                                     self.text("after", change["after"]), headings=prose)
        return self._units[key]


def lines_of(text: str | None) -> list[str]:
    """The lines of a text as git and an editor number them: cut at the line feed only. A form feed stays
    inside its line and a carriage return at the end of it, so a line whose ending changed is a changed line."""
    if not text:
        return []
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _plain(text: str) -> str:
    """A text with Unix line ends, for the collectors that read it line by line."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _shown(lines: list[str]) -> dict[str, Any]:
    return {"lines": lines[:TEXT_SHOWN], "more": max(0, len(lines) - TEXT_SHOWN)}


def hunks(before: str | None, after: str | None) -> list[dict[str, Any]]:
    """The changed blocks between two texts, with their line numbers on each side (1 = first line, both
    ends included). A block has no `before` when it is only added, no `after` when it is only removed."""
    a, b = lines_of(before), lines_of(after)
    if max(len(a), len(b)) > MAX_DIFF_LINES:
        codes = [("replace", 0, len(a), 0, len(b))] if a != b else []
    else:
        codes = [c for c in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if c[0] != "equal"]
    names = {"replace": "modified", "delete": "removed", "insert": "added"}
    out = []
    for tag, i1, i2, j1, j2 in codes:
        kind = names[tag] if i2 > i1 and j2 > j1 else "removed" if i2 > i1 else "added"
        out.append({"change": kind, "before": [i1 + 1, i2] if i2 > i1 else None,
                    "after": [j1 + 1, j2] if j2 > j1 else None,
                    "removed": _shown(a[i1:i2]), "added": _shown(b[j1:j2])})
    return out


def _marks(lines: list[str], prose: bool) -> list[str]:
    """What each line of a whole text is for the cut into units: `blank`, `heading`, `item` (a list item
    that starts a unit), `front` (a line of the front matter) or nothing. Outside prose only blank lines
    are told. In prose, a leading front matter (a first line `---` to the next `---`) is kept whole: its
    lists and blank lines cut nothing. The first item of a run of list lines gives that list's top level
    by its indentation (a tab counts as `TAB_WIDTH` spaces). An item is nested, and stays with its parent,
    only when it is indented as far as the text of the item that started the unit (two columns after `- `,
    three after `1. `), as markdown reads it; one indented less than that is a sibling and starts a unit.
    A byte order mark before the first `---` does not hide the front matter. A run ends at a blank line or a heading. A numbered
    line outside a run starts one only when its number is 1: "2026. It costs" is the end of a sentence."""
    marks = ["" if line.strip() else "blank" for line in lines]
    if not prose:
        return marks
    body = 0
    if lines and lines[0].lstrip("\ufeff").strip() == FRONT_MATTER_FENCE:
        close = next((n for n in range(1, len(lines)) if lines[n].strip() == FRONT_MATTER_FENCE), 0)
        if close:
            body = close + 1
            marks[:body] = ["front"] * body
    level: int | None = None          # the column where the text of the item that started the unit begins
    for index in range(body, len(lines)):
        line = lines[index]
        if marks[index] == "blank":
            level = None
        elif HEADING.match(line):
            marks[index], level = "heading", None
        else:
            found = LIST_ITEM.match(line)
            if not found:
                continue
            depth = len(found.group(1).expandtabs(TAB_WIDTH))
            if level is None and found.group(3) and int(found.group(3)) != 1:
                continue
            if level is None or depth < level:
                marks[index], level = "item", depth + len(found.group(2)) + 1
    return marks


def _paragraphs(marks: list[str], first: int) -> list[list[int]]:
    """The runs of lines between blank lines, as [first line, last line]; `marks` are those of the lines
    (`_marks`) and `first` numbers the first of them. A heading also starts a run, and holds on to the
    paragraph that follows it: a heading alone is nothing to place. A top-level list item starts a run too,
    and keeps its continuation and nested lines: a list written with no blank line is as many runs as
    items. The front matter is one run, and what follows it starts another."""
    out: list[list[int]] = []
    start = end = 0
    only_headings = False
    was_front = bool(marks) and marks[0] == "front"
    for number, mark in enumerate(marks, first):
        front, heading = mark == "front", mark == "heading"
        closes = mark in ("blank", "heading", "item") or front != was_front
        was_front = front
        if start and closes and not only_headings:
            out.append([start, end])
            start = 0
        if mark == "blank":
            continue
        if not start:
            start, only_headings = number, heading
        elif not heading:
            only_headings = False
        end = number
    return out + [[start, end]] if start else out


def units(found: list[dict[str, Any]], before: str | None, after: str | None, headings: bool = True
          ) -> list[dict[str, Any]]:
    """What a review has to cover: each changed block cut into its paragraphs and, with `headings` (a text
    an agent reads), its top-level list items, read in the whole text of their side: what a line is depends on
    the lines before it. In a block that replaces lines, the runs of the two sides are paired in order; those
    one side has in excess stand alone. A block of blank lines only holds no unit."""
    marks = {"before": _marks(lines_of(before), headings), "after": _marks(lines_of(after), headings)}
    out = []
    for hunk in found:
        runs = {side: _paragraphs(marks[side][hunk[side][0] - 1:hunk[side][1]], hunk[side][0])
                if hunk[side] else [] for side in ("before", "after")}
        for index in range(max(len(runs["before"]), len(runs["after"]))):
            old = runs["before"][index] if index < len(runs["before"]) else None
            new = runs["after"][index] if index < len(runs["after"]) else None
            out.append({"change": "modified" if old and new else "removed" if old else "added",
                        "before": old, "after": new})
    return out


def _files(root: str) -> dict[str, str]:
    found = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in review.HOME_LEAVE)
        for name in names:
            path = os.path.join(folder, name)
            found[os.path.relpath(path, root).replace(os.sep, "/")] = path
    return found


def _same(one: str, two: str) -> bool:
    """Two files with the same bytes, or two links to the same target (a link that leads nowhere included)."""
    try:
        if os.path.islink(one) and os.path.islink(two) and os.readlink(one) == os.readlink(two):
            return True
        return filecmp.cmp(one, two, shallow=False)
    except OSError:
        return False


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0                          # a link that leads nowhere: it is the twin of no file


def folder_changes(before: str, after: str) -> list[dict[str, Any]]:
    """What differs between two folders. A file removed and added elsewhere with the same bytes is a
    rename; git, which also sees a rename with edits, is not asked here."""
    old, new = _files(before), _files(after)
    removed = sorted(p for p in old if p not in new)
    added = sorted(p for p in new if p not in old)
    changes = [{"status": "modified", "before": p, "after": p}
               for p in sorted(set(old) & set(new)) if not _same(old[p], new[p])]
    for gone in removed:
        twins = [p for p in added if _size(old[gone]) and _same(old[gone], new[p])]
        twin = next((p for p in twins if os.path.basename(p) == os.path.basename(gone)), twins[0] if twins else None)
        if twin:
            added.remove(twin)
            changes.append({"status": "renamed", "before": gone, "after": twin})
        else:
            changes.append({"status": "removed", "before": gone, "after": None})
    changes += [{"status": "added", "before": None, "after": p} for p in added]
    return sorted(changes, key=lambda c: c["after"] or c["before"])


def _commit(repo: str, ref: str) -> str:
    if ref.startswith("-"):
        raise ValueError(f"{ref}: not a ref")
    code, out = progress._git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if code != 0 or not out.strip():
        raise ValueError(f"{ref} is not a commit of this repository (local refs only: fetch it first)")
    return out.strip()


def git_changes(repo: str, start: str, end: str) -> list[dict[str, Any]]:
    code, out = progress._git(repo, "diff", "--name-status", "-z", "-M", "--no-ext-diff", start, end)
    if code != 0:
        raise ValueError(f"git cannot list what changed between {start[:7]} and {end[:7]}")
    fields = [f for f in out.split("\0") if f]
    changes, index = [], 0
    while index < len(fields):
        letter = fields[index][0]
        if letter in "RC" and index + 2 < len(fields):
            changes.append({"status": "renamed" if letter == "R" else "added",
                            "before": fields[index + 1] if letter == "R" else None, "after": fields[index + 2]})
            index += 3
            continue
        path = fields[index + 1] if index + 1 < len(fields) else ""
        changes.append({"status": "added", "before": None, "after": path} if letter == "A" else
                       {"status": "removed", "before": path, "after": None} if letter == "D" else
                       {"status": "modified", "before": path, "after": path})
        index += 2
    return sorted(changes, key=lambda c: c["after"] or c["before"])


def _member(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
    """A file of the archive, or nothing for a link that leaves the folder: it is left out, not followed."""
    try:
        return tarfile.data_filter(member, path)
    except tarfile.FilterError:
        return None


def _extract(tar: tarfile.TarFile, dest: str, filtered: bool | None = None) -> None:
    if hasattr(tarfile, "data_filter") if filtered is None else filtered:
        tar.extractall(dest, filter=_member)
        return
    plain = [m for m in tar.getmembers() if (m.isfile() or m.isdir()) and not m.name.startswith("/")
             and ".." not in m.name.split("/")]
    tar.extractall(dest, members=plain)  # an older Python: files and folders only, no link


def _restore(repo: str, sha: str, dest: str) -> None:
    """Writes the files of a commit that `git archive` left out (an `export-ignore` attribute), read as
    blobs: an attribute does not hide a file from the comparison. Links are not written."""
    code, listed = progress._git(repo, "ls-tree", "-r", "-z", sha)
    if code != 0:
        raise ValueError(f"git cannot list the files of {sha[:7]}")
    missing = []
    for entry in listed.split("\0"):
        fields, _, path = entry.partition("\t")
        mode, kind, blob = (fields.split() + ["", "", ""])[:3]
        if kind == "blob" and mode != "120000" and not os.path.lexists(os.path.join(dest, path)):
            missing.append((blob, path))
    if not missing:
        return
    try:
        done = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], capture_output=True, timeout=600,
                              input="".join(f"{blob}\n" for blob, _ in missing).encode("ascii"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"git cat-file {sha[:7]}: {exc}") from exc
    data, position = done.stdout, 0
    for blob, path in missing:
        end = data.find(b"\n", position)
        header = data[position:end].split() if end >= 0 else []
        if done.returncode != 0 or len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"git cannot read {path} at {sha[:7]}, a file `git archive` leaves out (export-ignore)")
        size = int(header[2])
        full = os.path.join(dest, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data[end + 1:end + 1 + size])
        position = end + size + 2


def export(repo: str, sha: str, dest: str) -> None:
    """The files of one commit, written in a folder outside the repository: no checkout, no worktree."""
    try:
        done = subprocess.run(["git", "-C", repo, "archive", "--format=tar", sha], capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"git archive {sha[:7]}: {exc}") from exc
    if done.returncode != 0:
        raise ValueError(f"git archive {sha[:7]}: {done.stderr.decode('utf-8', 'replace').strip()}")
    os.makedirs(dest)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        _extract(tar, dest)
    _restore(repo, sha, dest)


@contextlib.contextmanager
def open_sides(repo: str = ".", base: str = DEFAULT_BASE, head: str = DEFAULT_HEAD, before: str | None = None,
               after: str | None = None) -> Iterator[Sides]:
    """The two sides of a change: two folders given as they are, or the merge base of `base` and `head`
    and `head` itself, each written in a temporary folder. Refuses what it cannot read (ValueError)."""
    if before is not None or after is not None:
        if before is None or after is None:
            raise ValueError("--before and --after go together: two folders to compare")
        if (repo, base, head) != (".", DEFAULT_BASE, DEFAULT_HEAD):
            raise ValueError("--before and --after compare two folders without git: a repository path, --base "
                             "and --head would not be read, leave them out")
        for folder in (before, after):
            if not os.path.isdir(folder):
                raise ValueError(f"{folder} is not a directory")
        yield Sides(before, after, folder_changes(before, after),
                    {"mode": "folders", "base": {"dir": before}, "head": {"dir": after}, "merge_base": None,
                     "commits": [], "notes": []})
        return
    if not os.path.isdir(repo):
        raise ValueError(f"{repo} is not a directory")
    code, top = progress._git(repo, "rev-parse", "--show-toplevel")
    top = top.strip() if code == 0 else ""
    if not top and progress._git(repo, "rev-parse", "--git-dir")[0] != 0:
        raise ValueError(f"{repo} is not a git repository: give two folders with --before and --after")
    notes = []
    # No top folder: a bare repository, read as given.
    if top and os.path.realpath(top) != os.path.realpath(repo):
        notes.append(f"`{repo}` is a folder inside the git repository `{top}`: the whole repository is read, from "
                     "its top, and every path below starts there")
        repo = top
    base_sha, head_sha = _commit(repo, base), _commit(repo, head)
    code, fork = progress._git(repo, "merge-base", base_sha, head_sha)
    if code != 0 or not fork.strip():
        raise ValueError(f"{base} and {head} share no commit: there is no base to compare with")
    start = fork.strip()
    if head == "HEAD" and progress._git(repo, "status", "--porcelain")[1].strip():
        notes.append("the working tree has uncommitted changes: they are not read, only commits are")
    subjects = [s for s in progress._git(repo, "log", "--format=%s", f"{start}..{head_sha}")[1].splitlines() if s]
    with tempfile.TemporaryDirectory(prefix="harness-change-") as tmp:
        export(repo, start, os.path.join(tmp, "before"))
        export(repo, head_sha, os.path.join(tmp, "after"))
        yield Sides(os.path.join(tmp, "before"), os.path.join(tmp, "after"), git_changes(repo, start, head_sha),
                    {"mode": "git", "base": {"ref": base, "sha": base_sha}, "head": {"ref": head, "sha": head_sha},
                     "merge_base": start, "commits": subjects, "notes": notes})


# --- What is a harness artifact --------------------------------------------------------------------

def cli_calls(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """Every CLI call a text cites as (prefix before the script, script, leading subcommand words)."""
    return [(prefix, f"{script}.py", tuple(words.split()[:MAX_SUBCOMMAND_WORDS]))
            for prefix, script, words in CLI_CALL.findall(text)]


def _resolved(root: str, rel: str, token: str) -> str | None:
    """Where a path cited by an artifact leads in a tree: from the root, the artifact's folder or its plugin."""
    for base in fresh._bases(rel):
        candidate = fresh._join(base, token)
        if not candidate.startswith("..") and os.path.exists(os.path.join(root, candidate)):
            return candidate
    return None


def _script_tokens(text: str) -> list[str]:
    """The script paths a workflow or a hooks file writes in its commands, a leading variable taken off
    (`${CLAUDE_PLUGIN_ROOT}/hooks/guard.py`, `$CLAUDE_PROJECT_DIR/.claude/hooks/stop.sh`)."""
    tokens = (re.sub(r"^\$\{?\w+\}?/", "", t).removeprefix("./") for t in SCRIPT_TOKEN.findall(text))
    return list(dict.fromkeys(t for t in tokens if t.lower().endswith(review.CODE_SUFFIXES)))


def _frontmatter(text: str) -> str:
    """The frontmatter of a skill, agent or command file, where it may declare hooks; empty when it has none."""
    match = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    return match.group(1) if match else ""


def called_code(root: str, inventory: dict[str, Any]) -> tuple[set[str], set[str]]:
    """The scripts the skills, agents and commands of a tree call, those its workflows and hooks files
    run and the hooks a skill or an agent declares in its frontmatter, and the folders they sit in: the code that holds what the harness asks for."""
    scripts: set[str] = set()
    for kind in ("skills", "agents", "commands") + CALLERS:
        for entry in inventory["kinds"][kind]:
            text = fresh._read(root, entry["path"])
            if kind in CALLERS:
                tokens = _script_tokens(text)
            else:
                tokens = [prefix.strip("\"'").replace(PLUGIN_ROOT, "") + script for prefix, script, _ in cli_calls(text)]
                tokens += fresh.cited_paths(text)
                tokens += _script_tokens(_frontmatter(text))   # the hooks a skill or an agent declares there
            for token in tokens:
                hit = _resolved(root, entry["path"], token) if token.lower().endswith(review.CODE_SUFFIXES) else None
                if hit and os.path.isfile(os.path.join(root, hit)):
                    scripts.add(hit)
    return scripts, {os.path.dirname(s) for s in scripts if os.path.dirname(s)}


def named_guards(root: str, inventory: dict[str, Any]) -> set[str]:
    """The paths the instruction files of a tree name after "Enforced by:", read as `harness status`
    reads them (`facts.guard_claims`, `facts.cited_paths`)."""
    found: set[str] = set()
    for entry in inventory["kinds"]["instructions"]:
        for _, claim in facts.guard_claims(fresh._read(root, entry["path"])):
            found.update(t for t in facts.cited_paths(root, claim) if t.strip("/"))
    return found


def artifact_kind(rel: str, skill_dirs: set[str], scripts: set[str], code_dirs: set[str],
                  guards: set[str] | frozenset[str] = frozenset()) -> str | None:
    """The kind of harness artifact a changed path is; None for the rest: not recognised, a code review
    reads it. `review.kind_of` names what `harness review` lists; added here: the harness configuration,
    the agent's settings, the team's checklists and gates, the other files of a skill's folder, the code
    a skill, a workflow or a hook calls, and the guardrails: a file a rule names after "Enforced by:"
    (a test included) and the linter and review files of `facts.GUARDRAIL_MARKERS`."""
    if rel == HARNESS_CONFIG:
        return "harness"
    named = any(rel == g or rel.endswith("/" + g) for g in guards)
    if review.left_out(rel):
        return "guardrails" if named else None
    kind = review.kind_of(rel)
    if kind:
        return kind
    parts = rel.split("/")
    if parts[-1] in review.SETTINGS_NAMES and len(parts) > 1 and parts[-2] == ".claude":
        return "settings"
    if rel.startswith(GATES_DIR):
        return "gates"
    is_code = rel.lower().endswith(review.CODE_SUFFIXES)
    folders = {"/".join(parts[:n]) for n in range(1, len(parts))}
    if folders & skill_dirs:
        return "code" if is_code else "skill_files"
    if rel in scripts or (is_code and folders & code_dirs):
        return "code"
    if named or rel in GUARDRAIL_FILES or folders & (GUARDRAIL_FILES | {g.rstrip("/") for g in guards}):
        return "guardrails"
    return None


def evidence_family(kind: str | None, rel: str) -> str | None:
    """Where an evidence sits: `text`, what an agent reads; `program`, what a machine runs or applies;
    None when the path says neither (a JSON file, a checklist)."""
    low = rel.lower()
    if low.endswith(review.CODE_SUFFIXES):
        return "program"
    if kind in TEXT_KINDS or low.endswith(review.PROSE_SUFFIXES):
        return "text"
    return "program" if kind in PROGRAM_KINDS else None


# --- What is measured on each side -----------------------------------------------------------------

def _harness_parser() -> argparse.ArgumentParser | None:
    try:
        import harness                    # the CLI this module is a part of: imported late, it imports us
        return harness.build_parser()
    except (ImportError, AttributeError):
        return None


def resolver() -> Callable[[str, tuple[str, ...]], bool | None]:
    """Says whether a cited call names subcommands this CLI knows: True, False, or None when it is not
    judged: the script is another one, or the call is written with no subcommand word (a placeholder such
    as `<command>`, a flag such as `--help`)."""
    parser = _harness_parser()

    def resolves(script: str, words: tuple[str, ...]) -> bool | None:
        if script != "harness.py" or parser is None:
            return None
        current = parser
        for word in words:
            choices = next((a.choices for a in current._actions if isinstance(a, argparse._SubParsersAction)), None)
            if choices is None:
                return True               # the rest are arguments, not subcommands
            if word not in choices:
                return False
            current = choices[word]
        return True if words else None

    return resolves


def side_facts(root: str, rel: str, kind: str, text: str | None,
               resolves: Callable[[str, tuple[str, ...]], bool | None]) -> dict[str, Any] | None:
    """What the existing collectors count in one version of an artifact; None when it is not text."""
    if text is None:
        return None
    out: dict[str, Any] = {"lines": len(lines_of(text))}
    text = _plain(text)
    if kind in review.DESCRIBED:
        out["description_chars"] = len(review._front_matter(text).get("description", ""))
    if kind == "skills":
        out["folder"] = review._skill_folder(os.path.join(root, os.path.dirname(rel)))
    if kind in REFERENCED:
        calls = list(dict.fromkeys((script, words) for _, script, words in cli_calls(text)))
        out["cli_calls"] = [{"call": " ".join((script,) + words), "resolves": resolves(script, words)}
                            for script, words in calls]
        cited = fresh.cited_paths(text)
        out["cited_paths"] = {"cited": len(cited), "missing": [t for t in cited if not _resolved(root, rel, t)]}
    if kind in RULED:
        counts = facts.rule_counts(parse_rules(text))
        out["rules"] = {"total": counts["rules_total"], "guarded": counts["rules_guarded"],
                        "marked_unverified": counts["rules_unguarded_marked"],
                        "justified": counts["rules_justified"], "dated": counts["rules_dated"]}
    if rel in facts.INSTRUCTION_FILES:
        out["dangling"] = facts.dangling_facts(root, text)
    return out


def bullets_elsewhere(text: str | None, found: list[dict[str, Any]], before: str | None = None) -> list[int]:
    """The lines of the bullets a change adds or rewrites in an instruction file and that the rule
    convention does not count: under another heading than Rules or Forbidden, and naming no guardrail.
    One numbering, the one of `lines_of` and of the changed blocks: the rules are read from the same lines,
    what `str.splitlines` would also cut at (a form feed) taken out of each. A line that differs from a line
    its block replaces by its ending only (CRLF against LF) is neither added nor rewritten."""
    if text is None:
        return []
    lines = [INSIDE_LINE.sub(" ", line.rstrip("\r")) for line in lines_of(text)]
    old = [line.rstrip("\r") for line in lines_of(before)]
    counted = {number for number, _ in iter_rules("\n".join(lines))}
    out = []
    for hunk in found:
        if not hunk["after"]:
            continue
        replaced = set(old[hunk["before"][0] - 1:hunk["before"][1]]) if hunk["before"] else set()
        out += [number for number in range(hunk["after"][0], hunk["after"][1] + 1)
                if BULLET_RE.match(lines[number - 1]) and number not in counted
                and lines_of(text)[number - 1].rstrip("\r") not in replaced]
    return out


def repository_facts(root: str, inventory: dict[str, Any]) -> dict[str, Any]:
    """What is read at every session and the checks of the level ladder, for one version of the repository."""
    state = maturity.evaluate(facts.collect(root))
    checks = {c["id"]: maturity.holds(c) for level in state["levels"] for c in level["checks"]}
    always = inventory["always_read"]
    return {"instruction_lines": always["instruction_lines"], "descriptions": always["descriptions"],
            "description_chars": always["description_chars"], "level_reached": state["level"]["reached"],
            "checks_passed": sum(checks.values()), "checks_total": len(checks), "checks": checks}


def scope(sides: Sides) -> dict[str, Any]:
    """Everything measured about a change: its harness artifacts, their changed lines and their numbers on
    each side, the other changed files, and the repository-wide numbers."""
    inventories = {side: review.inventory(root) for side, root in sides.roots.items()}
    skill_dirs = {os.path.dirname(e["path"]) for inv in inventories.values() for e in inv["kinds"]["skills"]}
    scripts: set[str] = set()
    code_dirs: set[str] = set()
    for side, root in sides.roots.items():
        found, folders = called_code(root, inventories[side])
        scripts |= found
        code_dirs |= folders
    guards = {g for side, root in sides.roots.items() for g in named_guards(root, inventories[side])}
    sides.kind_of = lambda rel: artifact_kind(rel, skill_dirs, scripts, code_dirs, guards)
    for change in list(sides.changes):
        # An artifact renamed to a path that is not one is an artifact removed; the reverse, one added.
        if change["status"] == "renamed" and bool(sides.kind_of(change["before"])) != bool(sides.kind_of(change["after"])):
            sides.split(change)
    resolves = resolver()
    artifacts, other = [], []
    for change in sides.changes:
        path = change["after"] or change["before"]
        kind = sides.kind_of(path)
        if kind is None:
            other.append({"path": path, "status": "renamed" if change.get("moved") else change["status"]})
            continue
        texts = {side: sides.text(side, change[side]) for side in ("before", "after")}
        found = sides.hunks(change)
        artifacts.append({
            "path": path, "before_path": change["before"], "kind": kind, "status": change["status"],
            "moved": change.get("moved"), "hunks": found, "units": sides.units(change),
            **{side: side_facts(sides.roots[side], change[side], kind, texts[side], resolves) if change[side] else None
               for side in ("before", "after")},
            "bullets_elsewhere": bullets_elsewhere(texts["after"], found, texts["before"]) if kind in RULED else None,
            "unreadable": [side for side in ("before", "after") if change[side] and texts[side] is None]})
    repo = {side: repository_facts(sides.roots[side], inventories[side]) for side in ("before", "after")}
    flipped = [{"check": cid, "before": repo["before"]["checks"].get(cid), "after": held}
               for cid, held in repo["after"]["checks"].items() if repo["before"]["checks"].get(cid) != held]
    changed = [p for c in sides.changes for p in (c["before"], c["after"]) if p]
    key_side = sorted({p for p in changed if keys.is_key(p)})
    graded = sorted({p for p in changed if keys.is_graded(p)})
    return {"schema": SCHEMA, **sides.meta, "artifacts": artifacts, "other": other,
            "repository": {**{side: {k: v for k, v in repo[side].items() if k != "checks"}
                              for side in ("before", "after")}, "checks_flipped": flipped},
            "answer_key": {"keys": key_side, "graded": graded, "together": bool(key_side and graded)},
            "not_measured": scope_not_measured(sides.meta["mode"])}


def scope_not_measured(mode: str) -> list[str]:
    """What `scope` does not measure; two folders are read as they are on disk, uncommitted work included."""
    return [line for line in SCOPE_NOT_MEASURED if mode == "git" or line != UNCOMMITTED]


# --- The review: the reviewer's pieces, placed on both sides ----------------------------------------

def load_review(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected an object with purpose, start, goal and pieces")
    for field in ("purpose", "start", "goal"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f"{path}: field {field} missing: one sentence (for goal, \"the change does not say\" "
                             "when it does not)")
    if not isinstance(data.get("pieces"), list):
        raise ValueError(f"{path}: field pieces missing: a list, empty when the change holds no piece")
    if not isinstance(data.get("untouched", []), list):
        raise ValueError(f"{path}: untouched is a list of {{evidence, why}}")
    return data


def _overlaps(span: list[int] | None, start: int, end: int) -> bool:
    return bool(span) and span[0] <= end and start <= span[1]


def cite(sides: Sides, who: str, side: str, entry: Any) -> dict[str, Any]:
    """One evidence `path:line` or `path:line-end`, checked on its side: the file is there, the lines
    exist, and whether they sit on lines the change touches."""
    found = review.EVIDENCE_RE.match(entry.strip()) if isinstance(entry, str) else None
    if not found or not found.group("line"):
        raise ValueError(f"{who}: {side} evidence {entry!r}: expected path:line or path:line-end")
    path = os.path.normpath(found.group("path").strip()).replace(os.sep, "/")     # as git writes it
    start, end = int(found.group("line")), int(found.group("end") or found.group("line"))
    text = sides.text(side, path)
    if text is None:
        raise ValueError(f"{who}: {side} evidence {entry}: {path} is not a text file of the {side} side")
    count = len(lines_of(text))
    if not 1 <= start <= end <= count:
        raise ValueError(f"{who}: {side} evidence {entry}: {path} has {count} lines on the {side} side")
    change = sides.by_path[side].get(path)
    touched = bool(change) and any(_overlaps(h[side], start, end) for h in sides.hunks(change))
    return {"side": side, "path": path, "start": start, "end": end, "text": entry.strip(), "changed": touched,
            "family": evidence_family(sides.kind_of(path), path)}


def outside_repository(grid: dict[str, Any], current: str) -> bool:
    """A program holder the grid puts outside the files of the repository (`OUTSIDE_WHERE`): today the
    server-side protection, set on the forge."""
    return current in PROGRAM_HOLDERS and bool(OUTSIDE_WHERE.search(grid["destinations"][current]["where"].strip()))


def _held_where_cited(grid: dict[str, Any], name: str, side: str, current: str, cited: list[dict[str, Any]]) -> None:
    """Refuses a piece said to be held by a program or a setting when every evidence of that side sits in
    a text an agent reads, and one said to be held by a text when every evidence sits in a program or a
    setting: the two families are `PROGRAM_HOLDERS` and `place.TEXT_HOLDERS`. A program holder needs one
    evidence of the program family on that side: a file of no known family (a `package.json`, a `Makefile`)
    next to the sentence is refused too. A holder with no file in the repository is not refused: only the
    sentence that states it can be cited."""
    families = {e["family"] for e in cited}
    told = f"{name}: {side} current={current} ({_low(grid['destinations'][current]['name'])})"
    where = ", ".join(e["text"] for e in cited)
    if current in PROGRAM_HOLDERS and families == {"text"} and not outside_repository(grid, current):
        raise ValueError(f"{told} is a program or a setting, and every evidence given for it sits in a text an agent "
                         f"reads ({where}): cite the code, the hook, the workflow or the setting that holds it, or "
                         f"name the text as current ({', '.join(place.TEXT_HOLDERS)})")
    if current in PROGRAM_HOLDERS and "program" not in families and not outside_repository(grid, current):
        raise ValueError(f"{told} is a program or a setting, and no evidence given for it sits in code, a hook, a "
                         f"workflow or a setting ({where}): a file of no known family does not show what holds the "
                         f"piece (a check configured in a build file is cited through the workflow or the hook that "
                         f"runs it); cite the program that holds it, or name the text as current "
                         f"({', '.join(place.TEXT_HOLDERS)})")
    if current in place.TEXT_HOLDERS and families == {"program"}:
        raise ValueError(f"{told} is a text an agent reads, and every evidence given for it sits in code, a hook, a "
                         f"workflow or a setting ({where}): cite the sentence, or name the program as current "
                         f"({', '.join(PROGRAM_HOLDERS)})")


def _side(grid: dict[str, Any], sides: Sides, item: dict[str, Any], side: str) -> dict[str, Any] | None:
    """One side of a piece: where it is held, its evidence checked, and its concept when it is misplaced.
    `program_unchanged`: the piece is said to be held by a program of the repository, a program is cited,
    and none of the program lines cited is touched by the change. `unconfirmed`: its holder has no file in
    the repository."""
    given = item.get(side)
    name = item["piece"]
    if given is None:
        return None
    if not isinstance(given, dict) or not given.get("current"):
        raise ValueError(f"{name}: {side} is null (the piece is not there on that side) or {{current, evidence}}: "
                         "current says where the piece is held on that side")
    try:
        row = place.place_piece(grid, {"piece": name, "answers": item["answers"], "current": given["current"]})
    except ValueError as exc:             # the grid's refusals do not all name the piece: this one does
        raise ValueError(str(exc) if str(exc).startswith(f"{name}:") else f"{name}: {exc}") from exc
    entries = place._evidence({"piece": name, "evidence": given.get("evidence", [])})
    if not entries:
        raise ValueError(f"{name}: {side} evidence missing (path:line on the {side} side)")
    cited = [cite(sides, name, side, e) for e in entries]
    current = row["current"]
    _held_where_cited(grid, name, side, current, cited)
    outside = outside_repository(grid, current)
    programs = [e for e in cited if e["family"] == "program"]
    unchanged = (current in PROGRAM_HOLDERS and not outside and bool(programs)
                 and not any(e["changed"] for e in programs))
    return {"row": row, "current": current, "concept": place.concept(grid, row), "evidence": cited,
            "program_unchanged": unchanged, "unconfirmed": outside}


def side_notes(grid: dict[str, Any], sides: dict[str, dict[str, Any] | None]) -> list[str]:
    """What the command says of the holder of a piece on each side, beyond its result."""
    out = []
    for side, told in sides.items():
        if not told:
            continue
        label = side.capitalize()
        if told["program_unchanged"]:
            programs = ", ".join(e["text"] for e in told["evidence"] if e["family"] == "program")
            sentence = any(e["changed"] and e["family"] == "text" for e in told["evidence"])
            start = "the changed line is a sentence; " if sentence else ""
            out.append(f"{label}: {start}the program cited was not changed by this change ({programs}).")
        if told["unconfirmed"]:
            name = _low(grid["destinations"][told["current"]]["name"])
            out.append(f"{label}: \"{name}\" has no file in the repository; the command read nothing that confirms it.")
    return out


def _outcome(before: dict[str, Any] | None, after: dict[str, Any] | None) -> str:
    """The result of one piece, from its concept on each side. Two different concepts are not ranked:
    out of place on both sides is `same`. A piece removed while out of place is `removed` only as dead
    weight: for any other reason the grid still wanted it somewhere, and nothing holds it."""
    if any(s and s["row"]["status"] != "placed" for s in (before, after)):
        return "waiting"
    if before is None:
        return "added_out_of_place" if after["concept"] else "added_in_place"
    if after is None:
        return "lost" if not before["concept"] else "removed" if before["concept"] == "dead_weight" else "removed_unheld"
    if bool(before["concept"]) == bool(after["concept"]):
        return "same"
    return "better" if before["concept"] else "worse"


def judge(grid: dict[str, Any], sides: Sides, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict) or not isinstance(item.get("piece"), str) or not item["piece"].strip():
        raise ValueError("each piece has a piece field: a non-empty text")
    name = item["piece"]
    if not isinstance(item.get("answers"), dict):
        raise ValueError(f"{name}: answers field missing (an object question → answer)")
    before, after = _side(grid, sides, item, "before"), _side(grid, sides, item, "after")
    if before is None and after is None:
        raise ValueError(f"{name}: before and after are both null: a piece is on at least one side")
    evidence = [e for s in (before, after) if s for e in s["evidence"]]
    if not any(e["changed"] for e in evidence):
        raise ValueError(f"{name}: no evidence sits on a line the change touches "
                         f"({', '.join(e['text'] for e in evidence)}): only what the change touches is reviewed "
                         "here; `harness place review` reads a whole artifact")
    row = (after or before)["row"]
    outcome = _outcome(before, after)
    concept = {"worse": after, "added_out_of_place": after, "better": before, "removed": before,
               "removed_unheld": before, "same": after}.get(outcome)
    return {"piece": name, "outcome": outcome, "concept": concept["concept"] if concept else None,
            "destination": row["destination"], "next": row["next"],
            "decisions": [s["question"] for s in row["path"] if s["question"] in place.DECISIONS],
            **{side: {"current": s["current"], "concept": s["concept"], "evidence": [e["text"] for e in s["evidence"]],
                      "program_unchanged": s["program_unchanged"], "unconfirmed": s["unconfirmed"]}
               if s else None for side, s in (("before", before), ("after", after))},
            "notes": side_notes(grid, {"before": before, "after": after}),
            "_cited": evidence}


def overall(pieces: list[dict[str, Any]], uncovered: list[dict[str, Any]], unreadable: list[dict[str, Any]] | None = None
            ) -> str:
    """The overall line, by `OVERALL_RULE`."""
    counts = {o: sum(p["outcome"] == o for p in pieces) for o in OUTCOMES}
    if counts["waiting"] or uncovered or unreadable:
        return "not decided"
    gains, losses = sum(counts[o] for o in PROGRESS), sum(counts[o] for o in REGRESS)
    if gains and losses:
        return "mixed"
    return "progresses" if gains else "regresses" if losses else "no change of place"


def _set_aside(sides: Sides, entry: Any) -> dict[str, Any]:
    """One `untouched` entry, checked: its lines sit inside one changed unit of its side."""
    if not isinstance(entry, dict) or not isinstance(entry.get("why"), str) or not entry["why"].strip():
        raise ValueError("each untouched entry has an evidence and a why: the reason these changed lines hold no piece")
    side = entry.get("side", "after")
    if side not in ("before", "after"):
        raise ValueError(f"untouched {entry.get('evidence')}: side is before or after")
    ref = cite(sides, "untouched", side, entry.get("evidence"))
    change = sides.by_path[side].get(ref["path"])
    crossed = [u for u in (sides.units(change) if change else []) if _overlaps(u[side], ref["start"], ref["end"])]
    if not crossed:
        raise ValueError(f"untouched {ref['text']}: these lines are not touched by the change on the {side} side "
                         "(a changed blank line needs no entry)")
    if len(crossed) > 1 or not crossed[0][side][0] <= ref["start"] <= ref["end"] <= crossed[0][side][1]:
        spans = ", ".join(f"{ref['path']}{_span(u[side])}" for u in crossed)
        raise ValueError(f"untouched {ref['text']}: the range leaves its changed unit, a paragraph or one top-level "
                         f"list item (here {spans}): one entry, with its reason, sets one unit aside")
    lines = lines_of(sides.text(side, ref["path"]))[ref["start"] - 1:ref["end"]]
    return {**ref, "why": entry["why"].strip(), "line": _clip(next((l for l in lines if l.strip()), "")),
            "reads_as_rule": any(RULE_WORDS.search(l) for l in lines)}


def _not_compared(artifact: dict[str, Any]) -> str:
    """Says, for an artifact that is not text on one side only, that its two sides were not compared and
    how the side that was read is told; nothing when no side was read."""
    read = [side for side in ("before", "after") if artifact[side] is not None]
    if not artifact["unreadable"] or not read or (artifact["before"] is None) == (artifact["after"] is None):
        return ""
    if not (artifact["before_path"] and artifact["path"] and artifact["status"] not in ("added", "removed")):
        return ""
    told = "an added" if read == ["after"] else "a removed"
    return (f"the two sides were not compared: the {read[0]} side is cut into units as {told} file, each to be "
            "covered like any other; ")


def review_change(grid: dict[str, Any], data: dict[str, Any], sides: Sides, measured: dict[str, Any]) -> dict[str, Any]:
    """The pieces judged, the changed units no piece covers, and the overall line."""
    pieces = [judge(grid, sides, item) for item in data["pieces"]]
    pieces.sort(key=lambda p: TOLD_ORDER.index(p["outcome"]))             # stable: the reviewer's order inside
    cited = [e for p in pieces for e in p.pop("_cited")]
    aside = [_set_aside(sides, entry) for entry in data.get("untouched", [])]
    uncovered, unreadable, not_read, skipped = [], [], [], []
    coverage = {"units": 0, "by_pieces": 0, "set_aside": 0, "uncovered": 0}
    for artifact in measured["artifacts"]:
        if artifact["kind"] in UNCOVERED_KINDS:
            continue
        if artifact["unreadable"]:
            if artifact["kind"] in MUST_BE_READ:
                unreadable.append({"path": artifact["path"], "sides": artifact["unreadable"]})
            else:
                not_read.append({"path": artifact["path"], "kind": artifact["kind"], "sides": artifact["unreadable"]})
                skipped.append(f"`{artifact['path']}` ({KIND_NAMES[artifact['kind']]}, "
                               f"{' and '.join(artifact['unreadable'])} side): not text, so not read; "
                               f"{_not_compared(artifact)}it is not the artifact that must be read, and does not "
                               "keep the review from being decided")
        paths = {"before": artifact["before_path"], "after": artifact["path"]}

        def covers(refs: list[dict[str, Any]], unit: dict[str, Any]) -> bool:
            return any(e["path"] == paths[e["side"]] and _overlaps(unit[e["side"]], e["start"], e["end"]) for e in refs)

        for unit in artifact["units"]:
            how = "by_pieces" if covers(cited, unit) else "set_aside" if covers(aside, unit) else "uncovered"
            coverage["units"] += 1
            coverage[how] += 1
            if how == "uncovered":
                uncovered.append({"path": artifact["path"], "before_path": artifact["before_path"],
                                  "change": unit["change"], "before": unit["before"], "after": unit["after"]})
    verdict = overall(pieces, uncovered, unreadable)
    return {"schema": SCHEMA, "purpose": data["purpose"].strip(), "start": data["start"].strip(),
            "goal": data["goal"].strip(), "goal_source": str(data.get("goal_source") or "").strip() or None,
            "overall": {"verdict": verdict, "rule": OVERALL_RULE,
                        "counts": {o: sum(p["outcome"] == o for p in pieces) for o in OUTCOMES},
                        "held_by_nothing": [p["piece"] for p in pieces if p["outcome"] == "removed_unheld"]},
            "pieces": pieces, "coverage": coverage, "uncovered": uncovered, "unreadable": unreadable,
            "not_read": not_read,
            "untouched": [{"evidence": a["text"], "side": a["side"], "why": a["why"], "line": a["line"],
                           "reads_as_rule": a["reads_as_rule"]} for a in aside],
            "judged_note": JUDGED_NOTE, "measured": measured,
            "not_measured": measured["not_measured"] + list(REVIEW_NOT_MEASURED) + skipped}


# --- Rendering -------------------------------------------------------------------------------------

def _span(span: list[int] | None) -> str:
    return "" if not span else f":{span[0]}" if span[0] == span[1] else f":{span[0]}-{span[1]}"


def _where(hunk: dict[str, Any]) -> str:
    sides = [f"{side} {_span(hunk[side])}" for side in ("before", "after") if hunk[side]]
    return f"{hunk['change']}, " + " → ".join(sides)


def _low(name: str) -> str:
    """A name of the grid as it reads inside a sentence: `Blocking CI check` → `blocking CI check`."""
    return name[:1].lower() + name[1:] if name[1:2].islower() or name[1:2] == " " else name


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= LINE_SHOWN else text[:LINE_SHOWN - 1] + "…"


def _pair(artifact: dict[str, Any], read: Callable[[dict[str, Any]], Any]) -> tuple[Any, Any] | None:
    """A number on each side, None for a side the artifact is not on; None when neither side has it."""
    values = []
    for side in ("before", "after"):
        try:
            values.append(read(artifact[side]) if artifact[side] else None)
        except KeyError:
            return None
    return (values[0], values[1]) if values != [None, None] else None


def _told(pair: tuple[Any, Any]) -> str:
    return " → ".join("—" if v is None else str(v) for v in pair)


def measured_lines(artifact: dict[str, Any]) -> list[str]:
    """The before → after numbers of one artifact, one per line, only those its kind has."""
    out = []
    groups = (
        (("lines", lambda s: s["lines"]),),
        (("description, read at every session (characters)", lambda s: s["description_chars"]),),
        (("files in its folder", lambda s: s["folder"]["files"]),
         ("lines of prose", lambda s: s["folder"]["prose_lines"]), ("scripts", lambda s: s["folder"]["scripts"])),
        (("rules, counted as bullets under Rules or Forbidden or naming a guardrail", lambda s: s["rules"]["total"]),
         ("naming a guardrail", lambda s: s["rules"]["guarded"]),
         ("marked unverified", lambda s: s["rules"]["marked_unverified"]),
         ("saying why", lambda s: s["rules"]["justified"]), ("dated", lambda s: s["rules"]["dated"])),
        (("references that lead nowhere", lambda s: len(s["dangling"])),),
        (("CLI calls", lambda s: len(s["cli_calls"])), ("cited paths", lambda s: s["cited_paths"]["cited"])),
    )
    for group in groups:
        told = [f"{label}: {_told(pair)}" for label, pair in ((label, _pair(artifact, read)) for label, read in group)
                if pair]
        if told:
            out.append(", ".join(told))
    before, after = artifact["before"] or {}, artifact["after"] or {}
    if artifact.get("bullets_elsewhere"):
        elsewhere = artifact["bullets_elsewhere"]
        out.append(f"bullets added or rewritten outside those sections, not counted as rules: {len(elsewhere)} "
                   f"(line {', '.join(map(str, elsewhere[:LISTED]))}{', …' if len(elsewhere) > LISTED else ''})")
    unknown = [c["call"] for c in after.get("cli_calls", []) if c["resolves"] is False]
    if unknown:
        out.append("CLI calls to a subcommand this CLI does not know: " + ", ".join(f"`{c}`" for c in unknown))
    was_missing = set(before.get("cited_paths", {}).get("missing", []))
    lost = [t for t in after.get("cited_paths", {}).get("missing", []) if t not in was_missing]
    if lost:
        out.append("cited paths not found on the after side, that were found or not cited before: "
                   + ", ".join(f"`{t}`" for t in lost))
    had = {(d["kind"], d["ref"]) for d in before.get("dangling", [])}
    new = [d for d in after.get("dangling", []) if (d["kind"], d["ref"]) not in had]
    if new:
        out.append("references that lead nowhere, new: " + ", ".join(f"`{d['ref']}` (line {d['line']})" for d in new))
    if artifact["unreadable"]:
        compared = _not_compared(artifact).removesuffix("; ")
        out.append("not read as text on the " + " and ".join(artifact["unreadable"]) + " side: nothing is counted there"
                   + (f"; {compared}" if compared else ""))
    return out


def _sides_line(result: dict[str, Any]) -> str:
    if result["mode"] == "folders":
        return f"Before: `{result['base']['dir']}`. After: `{result['head']['dir']}`."
    base, head = result["base"], result["head"]
    fork = "" if result["merge_base"] == base["sha"] else f", from their merge base {result['merge_base'][:7]}"
    count = len(result["commits"])
    return (f"Before: `{base['ref']}` ({base['sha'][:7]}{fork}). After: `{head['ref']}` ({head['sha'][:7]}), "
            f"{count} commit{'' if count == 1 else 's'}.")


def _ending_only(hunk: dict[str, Any]) -> str:
    """Says when the lines of a block differ by their ending alone (CRLF against LF)."""
    old, new = hunk["removed"], hunk["added"]
    same = old["more"] == new["more"] and [l.rstrip("\r") for l in old["lines"]] == [l.rstrip("\r") for l in new["lines"]]
    return " (line endings only)" if hunk["change"] == "modified" and same else ""


def _named(artifact: dict[str, Any]) -> str:
    moved = f", was `{artifact['before_path']}`" if artifact["status"] == "renamed" else ""
    if artifact.get("moved"):
        moved = (f", renamed to `{artifact['moved']}`, which is not recognised as a harness artifact"
                 if artifact["status"] == "removed" else
                 f", renamed from `{artifact['moved']}`, which was not recognised as a harness artifact")
    return f"`{artifact['path']}` — {KIND_NAMES[artifact['kind']]}, {artifact['status']}{moved}"


def render_repository_md(result: dict[str, Any]) -> list[str]:
    before, after = result["repository"]["before"], result["repository"]["after"]
    flipped = result["repository"]["checks_flipped"]
    told = ", ".join(f"{f['check']} {'now holds' if f['after'] else 'no longer holds'}" for f in flipped) or "none"
    out = [f"- instruction lines read at every session: {before['instruction_lines']} → {after['instruction_lines']}",
           f"- descriptions read at every session: {before['descriptions']} ({before['description_chars']} characters)"
           f" → {after['descriptions']} ({after['description_chars']} characters)",
           f"- level checks that hold: {before['checks_passed']} of {before['checks_total']} → "
           f"{after['checks_passed']} of {after['checks_total']} (level {before['level_reached']} → "
           f"{after['level_reached']}); changed: {told}"]
    key = result["answer_key"]
    if key["together"]:
        out.append(f"- an answer key or a grader ({', '.join(key['keys'][:3])}) changes together with what it grades "
                   f"({', '.join(key['graded'][:3])}): `harness keys check` refuses that without the owner's agreement")
    elif key["keys"]:
        out.append(f"- an answer key or a grader changes, alone: {', '.join(key['keys'][:3])}")
    return out


def render_scope_md(result: dict[str, Any]) -> str:
    texts = [a for a in result["artifacts"] if a["kind"] not in UNCOVERED_KINDS]
    code = [a for a in result["artifacts"] if a["kind"] in UNCOVERED_KINDS]
    out = ["# Change scope", "", _sides_line(result)]
    out += [f"Note: {note}." for note in result["notes"]]
    if result["commits"]:
        out += [""] + [f"- {_clip(s)}" for s in result["commits"][:LISTED]]
        if len(result["commits"]) > LISTED:
            out.append(f"- … and {len(result['commits']) - LISTED} more")
    out += ["", f"## Harness artifacts changed ({len(texts)})"]
    if not texts:
        out += ["", "None recognised: the change touches no skill, agent, instruction file, rule, command, hook, "
                    "setting, workflow, gate or harness configuration. A change to code alone is read by a code "
                    "review."]
    if any(a["hunks"] for a in texts):
        out += ["", f"What a review has to cover, unit by unit: {UNIT_RULE}."]
    for artifact in texts:
        out += ["", f"### {_named(artifact)}", ""]
        out += [f"- {line}" for line in measured_lines(artifact)]
        count = len(artifact["units"])
        out += ["", f"Changed lines, {count} unit{'' if count == 1 else 's'} for a review to cover:"] if artifact["hunks"] else []
        for hunk in artifact["hunks"]:
            shown = (hunk["added"]["lines"] or hunk["removed"]["lines"] or [""])
            first = next((l for l in shown if l.strip()), "")
            out.append(f"- {_where(hunk)}{_ending_only(hunk)}" + (f" | {_clip(first)}" if first else ""))
        if len(artifact["units"]) > len(artifact["hunks"]):      # a block of several units: say where each is
            out.append("- the units: " + "; ".join(" → ".join(
                f"{side} {_span(unit[side])}" for side in ("before", "after") if unit[side]) for unit in artifact["units"]))
    if code:
        out += ["", f"## Code and guardrails ({len(code)})", "",
                "The code a skill, a workflow or a hook calls or carries, and the guardrails a rule names after "
                "`Enforced by:`, linter and review files included. Their lines can be cited by a piece (a rule moved "
                "into code); they do not have to be covered."]
        for artifact in code:
            lines = _pair(artifact, lambda s: s["lines"])
            unread = f", not read as text on the {' and '.join(artifact['unreadable'])} side" if artifact["unreadable"] else ""
            out.append(f"- `{artifact['path']}` ({SHORT_KINDS[artifact['kind']]}, {artifact['status']}), "
                       f"{len(artifact['hunks'])} changed block{'' if len(artifact['hunks']) == 1 else 's'}"
                       + (f", lines {_told(lines)}" if lines else "") + unread)
    if result["other"]:
        out += ["", f"## Other changed files: not recognised as harness artifacts ({len(result['other'])})", "",
                "A code review reads them."]
        out += [f"- `{o['path']}` ({o['status']})" for o in result["other"][:LISTED]]
        if len(result["other"]) > LISTED:
            out.append(f"- … and {len(result['other']) - LISTED} more")
    out += ["", "## Whole repository, before → after", ""] + render_repository_md(result)
    out += ["", "## Not measured", ""] + [f"- {line}" for line in result["not_measured"]]
    return "\n".join(out) + "\n"


def _piece_lines(grid: dict[str, Any], piece: dict[str, Any]) -> list[str]:
    """What happened to one piece, in sentences. A destination is quoted, in lower case, and told as the
    reviewer's placing: the command read no test and no setting to confirm it."""
    names, concepts = grid["destinations"], grid["concepts"]
    before, after = piece["before"], piece["after"]
    outcome = piece["outcome"]
    if outcome == "waiting":
        question = piece["next"]
        return [f"An answer is missing: {question['text']}"] + [f"- {label}" for label in question["options"].values()]
    dest = f'"{_low(piece["destination"]["name"])}"'
    held = {side: f'"{_low(names[s["current"]]["name"])}"' for side, s in (("before", before), ("after", after)) if s}
    named = {side: _low(concepts[s["concept"]]["name"]) for side, s in (("before", before), ("after", after))
             if s and s["concept"]}
    if outcome == "better":
        return [f"Before: {named['before']}; the reviewer places it in {held['before']}. After: the reviewer places "
                f"it in {held['after']}, where the grid puts it."]
    if outcome in ("worse", "added_out_of_place"):
        start = f"Before: in its place; the reviewer places it in {held['before']}. After" if before else "New"
        return [f"{start}: {named['after']}; the reviewer places it in {held['after']}, the grid puts it in {dest}.",
                concepts[piece["concept"]]["definition"]]
    if outcome == "added_in_place":
        return [f"New; the reviewer places it in {held['after']}, where the grid puts it."]
    if outcome == "lost":
        return [f"Removed while it was in its place; the reviewer placed it in {held['before']}. Nothing in the change "
                "holds it now: the author says whether it was still needed."]
    if outcome == "removed":
        return [f"Removed; it was {named['before']}; the reviewer placed it in {held['before']}."]
    if outcome == "removed_unheld":
        return [f"Removed while it was out of place: {named['before']}; the reviewer placed it in {held['before']}. "
                f"The grid put it in {dest}, and nothing in the change holds it there: the harness held it badly and "
                "now holds it not at all, which counts as a regression. If the rule no longer matters, the reviewer's "
                "answers send it to \"nothing\": it then reads as dead weight removed, which is progress."]
    if not named:
        return [f"In its place on both sides; the reviewer places it in {held['after']}."]
    return [f"Out of place on both sides. Before: {named['before']}; the reviewer places it in {held['before']}. "
            f"After: {named['after']}; the reviewer places it in {held['after']}. The grid puts it in {dest}."]


def _overall_line(result: dict[str, Any]) -> str:
    """The overall line: the verdict, the pieces by result, how many changed units are covered and by
    what, and what keeps the review from being decided."""
    counts, coverage = result["overall"]["counts"], result["coverage"]
    tally = ", ".join(f"{n} {OUTCOME_LABELS[o]}" for o, n in counts.items() if n) or "no piece"
    if coverage["units"]:
        covered = (f"{coverage['by_pieces']} of {coverage['units']} changed unit{'' if coverage['units'] == 1 else 's'} "
                   f"covered by pieces, {coverage['set_aside']} set aside by the reviewer, {coverage['uncovered']} "
                   "covered by nothing")
    else:
        covered = "no changed unit to cover"
    out = f"**Overall: {result['overall']['verdict']}** — {tally}; {covered}."
    if result["overall"]["held_by_nothing"]:
        out += " Removed and held by nothing: " + ", ".join(place._cell(n) for n in result["overall"]["held_by_nothing"]) + "."
    rules_aside = sum(1 for u in result["untouched"] if u["reads_as_rule"])
    if rules_aside:
        out += (f" Set aside while holding a word that forbids or requires: {rules_aside}; the reason given for "
                "each is printed below, not judged.")
    resting = [p["piece"] for p in result["pieces"] if p["outcome"] in ("better", "added_in_place", "same")
               and p["after"] and (p["after"]["program_unchanged"] or p["after"]["unconfirmed"])]
    if resting:
        out += (" Held, by the reviewer's word, by a program this change did not touch or by a holder nothing read "
                "confirms: " + ", ".join(place._cell(n) for n in resting) + ".")
    if result["unreadable"]:
        out += " Not read as text, so not judged: " + ", ".join(
            f"`{u['path']}` ({' and '.join(u['sides'])} side)" for u in result["unreadable"]) + "."
    return out


def render_review_md(grid: dict[str, Any], result: dict[str, Any]) -> str:
    measured = result["measured"]
    source = f" (source: {result['goal_source']})" if result["goal_source"] else " (source not given)"
    out = ["# Change review", "", _sides_line(measured), "",
           f"What it is for: {result['purpose']}", f"Starts from: {result['start']}",
           f"Tries to reach: {result['goal']}{source}", "", _overall_line(result),
           "", "## Measured", "", "Counted by the command on both sides, before → after."]
    texts = [a for a in measured["artifacts"] if a["kind"] not in UNCOVERED_KINDS]
    for artifact in texts:
        out.append(f"- {_named(artifact)}: " + ("; ".join(measured_lines(artifact)) or "nothing counted"))
    if not texts:
        out.append("- no harness artifact changed")
    code = [a["path"] for a in measured["artifacts"] if a["kind"] in UNCOVERED_KINDS]
    if code:
        out.append(f"- code and guardrails, changed: {', '.join(f'`{p}`' for p in code[:LISTED])}"
                   + (f", … and {len(code) - LISTED} more" if len(code) > LISTED else ""))
    out += render_repository_md(measured)
    out += [f"- note: {note}" for note in measured["notes"]]
    out += ["", "## Judged", "", JUDGED_NOTE, "What regresses is told first."]
    for number, piece in enumerate(result["pieces"], 1):
        cited = ", ".join(f"{side} {e}" for side in ("before", "after") if piece[side] for e in piece[side]["evidence"])
        out += ["", f"{number}. **{OUTCOME_LABELS[piece['outcome']]}** — {place._cell(piece['piece'])} ({cited})"]
        out += [f"   {line}" for line in _piece_lines(grid, piece) + piece["notes"]]
    if not result["pieces"]:
        out += ["", "No piece."]
    decided = [str(n) for n, p in enumerate(result["pieces"], 1) if p["decisions"]]
    if decided:
        out += ["", f"Resting on an answer that is the author's decision, not a fact read in the repository (what it "
                    f"costs, who must not go around it): piece {', '.join(decided)}."]
    if result["uncovered"]:
        out += ["", "### Changed lines no piece covers", "",
                "Each is a unit of the change, a paragraph or one top-level list item: a piece to add, or one "
                f"`untouched` entry with its reason. In full: {UNIT_RULE}."]
        out += [f"- `{u['path']}`: {_where(u)}" for u in result["uncovered"]]
    if result["unreadable"]:
        out += ["", "### Not read as text", "",
                "Each is an artifact that must itself be read: nothing of it is judged, and the review is not "
                "decided while the change holds it."]
        out += [f"- `{u['path']}`: the {' and '.join(u['sides'])} side" for u in result["unreadable"]]
    if result["untouched"]:
        out += ["", "### Set aside by the reviewer", ""]
        out += [f"- {u['side']} {u['evidence']}: {u['why']} | {u['line']}"
                + (" — holds a word that forbids or requires (never, always, must): a piece, unless the reason "
                   "says why not" if u["reads_as_rule"] else "") for u in result["untouched"]]
    out += ["", f"Rule of the overall line: {OVERALL_RULE}"]
    out += ["", "## Not measured", ""] + [f"- {line}" for line in result["not_measured"]]
    return "\n".join(out) + "\n"


# --- CLI -------------------------------------------------------------------------------------------

def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="change_command", required=True)
    sc = sub.add_parser("scope", help="the harness artifacts a change touches, measured before and after")
    rv = sub.add_parser("review", help="the reviewer's pieces of a change: better, worse, same, lost, removed; one "
                                       "overall line")
    rv.add_argument("file", help="{purpose, start, goal, goal_source, pieces: [{piece, answers, before, after}], untouched}")
    for sp in (sc, rv):
        sp.add_argument("repo", nargs="?", default=".", help="repository path (default: .)")
        sp.add_argument("--base", default=DEFAULT_BASE, help="the branch the change will merge into: its merge "
                                                             "base with --head is the before side")
        sp.add_argument("--head", default=DEFAULT_HEAD, help="the commit the change ends on (a local ref)")
        sp.add_argument("--before", metavar="DIR", help="compare two folders without git: the before side")
        sp.add_argument("--after", metavar="DIR", help="compare two folders without git: the after side")
        sp.add_argument("--format", choices=["md", "json"], default="md")
    return p


def main(argv: list[str] | None = None, args: argparse.Namespace | None = None) -> int:
    if args is None:
        args = build_parser().parse_args(argv)
    try:
        data = load_review(args.file) if args.change_command == "review" else None
        with open_sides(args.repo, args.base, args.head, args.before, args.after) as sides:
            result = scope(sides)
            if data is None:
                place._emit(args.format, result, render_scope_md(result))
                return 0
            grid = place.load_grid()
            result = review_change(grid, data, sides, result)
    except (ValueError, OSError) as exc:  # a file that cannot be read is refused like any other invalid input
        print(f"change: {exc}", file=sys.stderr)
        return 2
    place._emit(args.format, result, render_review_md(grid, result))
    return 0 if result["overall"]["verdict"] in ("progresses", "no change of place") else REGRESSION


if __name__ == "__main__":
    sys.exit(main())
