"""`change` subcommand: what a pull request changes in a harness, against its base.

`harness place review` reads one whole artifact as it stands. This command reads only what a change
touches, on both sides: the version the branch started from (the merge base) and the version it ends on.

  harness change scope [repo] [--base origin/main] [--head HEAD]
        the harness artifacts the change touches (skills and their files, agents, instruction files,
        scoped rules, commands, hooks, agent settings, CI workflows, gates, the code a skill calls), their
        changed lines numbered on each side, and what the existing collectors count before and after
  harness change review <file.json> [repo] [--base origin/main] [--head HEAD]
        the reviewer's pieces of that change, each placed by the grid of `harness place` on both sides:
        better, worse, same, added in its place, added out of place, lost, removed, waiting; then one
        overall line

Both read local commits only: no pull request number, no network, and uncommitted work is not read.
`--before DIR --after DIR` compares two folders without git.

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
of the file is `harness place review`'s to read. An `untouched` entry sets a changed hunk aside with its
reason (`"side": "before"` for removed lines).

What the command decides, and the reviewer does not: the result of each piece, which changed hunks no
piece covers, and the overall line (`OVERALL_RULE`). What it cannot know is in `NOT_MEASURED`.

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
from .github import parse_rules

SCHEMA = "harness-change/1"
REGRESSION = 3
# `python3 <prefix><script>.py" <subcommand> <action>`: a word counts only when it is a bare lowercase
# token, so `<repo>`, `.`, a flag or a path ends the subcommand. `cli/tests/test_own_rules.py` reads the
# shipped skills with the same pattern.
CLI_CALL = re.compile(r'python3\s+(\S*?)(harness|ai_sdlc)\.py"?((?:[ \t]+[a-z][a-z-]*(?![\w<>./"-]))*)')
MAX_SUBCOMMAND_WORDS = 2
PLUGIN_ROOT = "${CLAUDE_PLUGIN_ROOT}/"
# What `review.kind_of` does not name and a change to a harness still touches.
SETTINGS_NAMES = ("settings.json", "settings.local.json")
GATES_DIR = "docs/agents/"
KIND_NAMES = {
    "skills": "skill", "skill_files": "file of a skill", "instructions": "instruction file",
    "rules": "scoped rule", "agents": "agent", "commands": "command", "prompts": "prompt file",
    "hooks": "hook", "settings": "agent settings", "mcp": "MCP file", "plugins": "plugin manifest",
    "workflows": "CI workflow", "gates": "team checklist or gate", "code": "code a skill calls or carries",
}
# Code is reviewed as code: its changed lines can be cited by a piece, they do not have to be.
UNCOVERED_KINDS = ("code",)
REFERENCED = ("skills", "skill_files", "agents", "commands")       # prose that cites paths and CLI calls
RULED = ("instructions", "rules")                                  # where the rule convention is read
WALK_SKIP = {".git", "node_modules", "__pycache__", ".venv"}
HOME_LEAVE = {".git", "__pycache__", "node_modules", ".venv"}
MAX_DIFF_LINES = 20000         # beyond this a file is one changed block: no line-by-line comparison
TEXT_SHOWN = 12                # lines of a hunk kept in the JSON output, per side
LINE_SHOWN = 90
LISTED = 30                    # other changed files and commits listed in the markdown output
OUTCOMES = ("better", "worse", "same", "added_in_place", "added_out_of_place", "lost", "removed", "waiting")
OUTCOME_LABELS = {"better": "better", "worse": "worse", "same": "same", "added_in_place": "added, in its place",
                  "added_out_of_place": "added, out of place", "lost": "lost", "removed": "removed",
                  "waiting": "waiting"}
PROGRESS = ("better", "removed")
REGRESS = ("worse", "added_out_of_place", "lost")
OVERALL_RULE = ("not decided: a piece waits for an answer, or a changed block of a harness artifact is covered by "
                "no piece; progresses: at least one piece better or removed, none worse, added out of place or "
                "lost; regresses: at least one of those three, none better or removed; mixed: both; no change of "
                "place: neither.")
SCOPE_NOT_MEASURED = (
    "what the changed text makes an agent do: only a blind run says it, the owner starts it, and one run is one "
    "draw (`harness bench plan --changed` prices one in this repository)",
    "uncommitted work: only commits are read",
    "ages and dates read from git (`harness fresh`, `harness rules`): the two sides are read as plain folders",
    "rule counts in a skill, an agent or a command: the rule convention (`Why:`, `Enforced by:`, a date) is read in "
    "instruction files and scoped rules only",
    "whether a guardrail named after `Enforced by:` really checks its rule: only that the path exists",
    "whether a call to another script than this CLI resolves, and calls on the before side against the CLI of "
    "that time: every call is read against the CLI that runs this command",
    "the level checks say the shape of the instruction file, not that the agents work better",
)
REVIEW_NOT_MEASURED = (
    "whether the cut into pieces and the answers are right: the command guarantees that the same answers give "
    "the same result and that each evidence sits where it says, not that the reader read well",
    "whether a piece counted as lost was still needed: the author says",
)
JUDGED_NOTE = ("These lines rest on the reviewer's answers: the cut of the change into pieces, their kind, where "
               "each is held on each side, and the sentences above. Same answers, same result.")


# --- The two sides of a change ---------------------------------------------------------------------

class Sides:
    """The two versions of a repository as two folders, and what changed between them."""

    def __init__(self, before: str, after: str, changes: list[dict[str, Any]], meta: dict[str, Any]):
        self.roots = {"before": before, "after": after}
        self.changes = changes
        self.meta = meta
        self.by_path = {side: {c[side]: c for c in changes if c[side]} for side in ("before", "after")}
        self._hunks: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}

    def text(self, side: str, rel: str | None) -> str | None:
        """The text of a file on one side; None when it is not there or is not text."""
        if not rel or os.path.normpath(rel).startswith(("..", os.sep)):
            return None
        try:
            with open(os.path.join(self.roots[side], rel), encoding="utf-8") as fh:
                return fh.read()
        except (OSError, UnicodeError):
            return None

    def hunks(self, change: dict[str, Any]) -> list[dict[str, Any]]:
        key = (change["before"], change["after"])
        if key not in self._hunks:
            self._hunks[key] = hunks(self.text("before", change["before"]), self.text("after", change["after"]))
        return self._hunks[key]


def _shown(lines: list[str]) -> dict[str, Any]:
    return {"lines": lines[:TEXT_SHOWN], "more": max(0, len(lines) - TEXT_SHOWN)}


def hunks(before: str | None, after: str | None) -> list[dict[str, Any]]:
    """The changed blocks between two texts, with their line numbers on each side (1 = first line, both
    ends included). A block has no `before` when it is only added, no `after` when it is only removed."""
    a, b = (before or "").splitlines(), (after or "").splitlines()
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


def _files(root: str) -> dict[str, str]:
    found = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in WALK_SKIP)
        for name in names:
            path = os.path.join(folder, name)
            found[os.path.relpath(path, root).replace(os.sep, "/")] = path
    return found


def _same(one: str, two: str) -> bool:
    try:
        return filecmp.cmp(one, two, shallow=False)
    except OSError:
        return False


def folder_changes(before: str, after: str) -> list[dict[str, Any]]:
    """What differs between two folders. A file removed and added elsewhere with the same bytes is a
    rename; git, which also sees a rename with edits, is not asked here."""
    old, new = _files(before), _files(after)
    removed = sorted(p for p in old if p not in new)
    added = sorted(p for p in new if p not in old)
    changes = [{"status": "modified", "before": p, "after": p}
               for p in sorted(set(old) & set(new)) if not _same(old[p], new[p])]
    for gone in removed:
        twins = [p for p in added if os.path.getsize(old[gone]) and _same(old[gone], new[p])]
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


@contextlib.contextmanager
def open_sides(repo: str = ".", base: str = "origin/main", head: str = "HEAD", before: str | None = None,
               after: str | None = None) -> Iterator[Sides]:
    """The two sides of a change: two folders given as they are, or the merge base of `base` and `head`
    and `head` itself, each written in a temporary folder. Refuses what it cannot read (ValueError)."""
    if before or after:
        if not (before and after):
            raise ValueError("--before and --after go together: two folders to compare")
        for folder in (before, after):
            if not os.path.isdir(folder):
                raise ValueError(f"{folder} is not a directory")
        yield Sides(before, after, folder_changes(before, after),
                    {"mode": "folders", "base": {"dir": before}, "head": {"dir": after}, "merge_base": None,
                     "commits": [], "notes": []})
        return
    if not os.path.isdir(repo):
        raise ValueError(f"{repo} is not a directory")
    if progress._git(repo, "rev-parse", "--git-dir")[0] != 0:
        raise ValueError(f"{repo} is not a git repository: give two folders with --before and --after")
    base_sha, head_sha = _commit(repo, base), _commit(repo, head)
    code, fork = progress._git(repo, "merge-base", base_sha, head_sha)
    if code != 0 or not fork.strip():
        raise ValueError(f"{base} and {head} share no commit: there is no base to compare with")
    start = fork.strip()
    notes = []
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


def _left_out(rel: str) -> bool:
    """A path `harness review` does not walk into: a sample project, vendored code, a build output."""
    dirs = rel.split("/")[:-1]
    for index, name in enumerate(dirs):
        at_home = index > 0 and dirs[index - 1] in review.ARTIFACT_HOMES
        if name in (HOME_LEAVE if at_home else review.SKIP_DIRS):
            return True
    return False


def _resolved(root: str, rel: str, token: str) -> str | None:
    """Where a path cited by an artifact leads in a tree: from the root, the artifact's folder or its plugin."""
    for base in fresh._bases(rel):
        candidate = fresh._join(base, token)
        if not candidate.startswith("..") and os.path.exists(os.path.join(root, candidate)):
            return candidate
    return None


def called_code(root: str, inventory: dict[str, Any]) -> tuple[set[str], set[str]]:
    """The scripts the skills, agents and commands of a tree call, and the folders they sit in: the code
    that holds what those texts ask for."""
    scripts: set[str] = set()
    for kind in ("skills", "agents", "commands"):
        for entry in inventory["kinds"][kind]:
            text = fresh._read(root, entry["path"])
            tokens = [prefix.strip("\"'").replace(PLUGIN_ROOT, "") + script for prefix, script, _ in cli_calls(text)]
            for token in tokens + fresh.cited_paths(text):
                hit = _resolved(root, entry["path"], token) if token.lower().endswith(review.CODE_SUFFIXES) else None
                if hit and os.path.isfile(os.path.join(root, hit)):
                    scripts.add(hit)
    return scripts, {os.path.dirname(s) for s in scripts if os.path.dirname(s)}


def artifact_kind(rel: str, skill_dirs: set[str], scripts: set[str], code_dirs: set[str]) -> str | None:
    """The kind of harness artifact a changed path is; None for the rest, which a code review reads.
    `review.kind_of` names what `harness review` lists; added here: the agent's settings, the team's
    checklists and gates, the other files of a skill's folder, and the code a skill calls."""
    if _left_out(rel):
        return None
    kind = review.kind_of(rel)
    if kind:
        return kind
    parts = rel.split("/")
    if parts[-1] in SETTINGS_NAMES and len(parts) > 1 and parts[-2] == ".claude":
        return "settings"
    if rel.startswith(GATES_DIR):
        return "gates"
    is_code = rel.lower().endswith(review.CODE_SUFFIXES)
    folders = {"/".join(parts[:n]) for n in range(1, len(parts))}
    if folders & skill_dirs:
        return "code" if is_code else "skill_files"
    if rel in scripts or (is_code and folders & code_dirs):
        return "code"
    return None


# --- What is measured on each side -----------------------------------------------------------------

def _harness_parser() -> argparse.ArgumentParser | None:
    try:
        import harness                    # the CLI this module is a part of: imported late, it imports us
        return harness.build_parser()
    except (ImportError, AttributeError):
        return None


def resolver() -> Callable[[str, tuple[str, ...]], bool | None]:
    """Says whether a cited call names subcommands this CLI knows: True, False, or None when the script
    is another one (not resolved here)."""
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
        return bool(words)

    return resolves


def side_facts(root: str, rel: str, kind: str, text: str | None,
               resolves: Callable[[str, tuple[str, ...]], bool | None]) -> dict[str, Any] | None:
    """What the existing collectors count in one version of an artifact; None when it is not text."""
    if text is None:
        return None
    out: dict[str, Any] = {"lines": len(text.splitlines())}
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
    resolves = resolver()
    artifacts, other = [], []
    for change in sides.changes:
        path = change["after"] or change["before"]
        kind = artifact_kind(path, skill_dirs, scripts, code_dirs)
        if kind is None:
            other.append({"path": path, "status": change["status"]})
            continue
        texts = {side: sides.text(side, change[side]) for side in ("before", "after")}
        artifacts.append({
            "path": path, "before_path": change["before"], "kind": kind, "status": change["status"],
            "hunks": sides.hunks(change),
            **{side: side_facts(sides.roots[side], change[side], kind, texts[side], resolves) if change[side] else None
               for side in ("before", "after")},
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
            "not_measured": list(SCOPE_NOT_MEASURED)}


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
    path = found.group("path").removeprefix("./")
    start, end = int(found.group("line")), int(found.group("end") or found.group("line"))
    text = sides.text(side, path)
    if text is None:
        raise ValueError(f"{who}: {side} evidence {entry}: {path} is not a text file of the {side} side")
    if not 1 <= start <= end <= len(text.splitlines()):
        raise ValueError(f"{who}: {side} evidence {entry}: {path} has {len(text.splitlines())} lines on the "
                         f"{side} side")
    change = sides.by_path[side].get(path)
    touched = bool(change) and any(_overlaps(h[side], start, end) for h in sides.hunks(change))
    return {"side": side, "path": path, "start": start, "end": end, "text": entry.strip(), "changed": touched}


def _side(grid: dict[str, Any], sides: Sides, item: dict[str, Any], side: str) -> dict[str, Any] | None:
    """One side of a piece: where it is held, its evidence checked, and its concept when it is misplaced."""
    given = item.get(side)
    name = item["piece"]
    if given is None:
        return None
    if not isinstance(given, dict) or not given.get("current"):
        raise ValueError(f"{name}: {side} is null (the piece is not there on that side) or {{current, evidence}}: "
                         "current says where the piece is held on that side")
    row = place.place_piece(grid, {"piece": name, "answers": item["answers"], "current": given["current"]})
    entries = place._evidence({"piece": name, "evidence": given.get("evidence", [])})
    if not entries:
        raise ValueError(f"{name}: {side} evidence missing (path:line on the {side} side)")
    return {"row": row, "current": row["current"], "concept": place.concept(grid, row),
            "evidence": [cite(sides, name, side, e) for e in entries]}


def _outcome(before: dict[str, Any] | None, after: dict[str, Any] | None) -> str:
    """The result of one piece, from its concept on each side. Two different concepts are not ranked:
    out of place on both sides is `same`."""
    if any(s and s["row"]["status"] != "placed" for s in (before, after)):
        return "waiting"
    if before is None:
        return "added_out_of_place" if after["concept"] else "added_in_place"
    if after is None:
        return "removed" if before["concept"] else "lost"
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
               "same": after}.get(outcome)
    return {"piece": name, "outcome": outcome, "concept": concept["concept"] if concept else None,
            "destination": row["destination"], "next": row["next"],
            "decisions": [s["question"] for s in row["path"] if s["question"] in place.DECISIONS],
            **{side: {"current": s["current"], "concept": s["concept"], "evidence": [e["text"] for e in s["evidence"]]}
               if s else None for side, s in (("before", before), ("after", after))},
            "_cited": evidence}


def overall(pieces: list[dict[str, Any]], uncovered: list[dict[str, Any]]) -> str:
    """The overall line, by `OVERALL_RULE`."""
    counts = {o: sum(p["outcome"] == o for p in pieces) for o in OUTCOMES}
    if counts["waiting"] or uncovered:
        return "not decided"
    gains, losses = sum(counts[o] for o in PROGRESS), sum(counts[o] for o in REGRESS)
    if gains and losses:
        return "mixed"
    return "progresses" if gains else "regresses" if losses else "no change of place"


def review_change(grid: dict[str, Any], data: dict[str, Any], sides: Sides, measured: dict[str, Any]) -> dict[str, Any]:
    """The pieces judged, the changed hunks no piece covers, and the overall line."""
    pieces = [judge(grid, sides, item) for item in data["pieces"]]
    cited = [e for p in pieces for e in p.pop("_cited")]
    untouched = []
    for entry in data.get("untouched", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("why"), str) or not entry["why"].strip():
            raise ValueError("each untouched entry has an evidence and a why: the reason these changed lines hold no piece")
        side = entry.get("side", "after")
        if side not in ("before", "after"):
            raise ValueError(f"untouched {entry.get('evidence')}: side is before or after")
        ref = cite(sides, "untouched", side, entry.get("evidence"))
        if not ref["changed"]:
            raise ValueError(f"untouched {ref['text']}: these lines are not touched by the change on the {side} side")
        cited.append(ref)
        untouched.append({"evidence": ref["text"], "side": side, "why": entry["why"].strip()})
    uncovered = []
    for artifact in measured["artifacts"]:
        if artifact["kind"] in UNCOVERED_KINDS:
            continue
        paths = {"before": artifact["before_path"], "after": artifact["path"]}
        for hunk in artifact["hunks"]:
            if not any(e["path"] == paths[e["side"]] and _overlaps(hunk[e["side"]], e["start"], e["end"]) for e in cited):
                uncovered.append({"path": artifact["path"], "before_path": artifact["before_path"],
                                  "change": hunk["change"], "before": hunk["before"], "after": hunk["after"]})
    verdict = overall(pieces, uncovered)
    return {"schema": SCHEMA, "purpose": data["purpose"].strip(), "start": data["start"].strip(),
            "goal": data["goal"].strip(), "goal_source": str(data.get("goal_source") or "").strip() or None,
            "overall": {"verdict": verdict, "rule": OVERALL_RULE,
                        "counts": {o: sum(p["outcome"] == o for p in pieces) for o in OUTCOMES}},
            "pieces": pieces, "uncovered": uncovered, "untouched": untouched, "judged_note": JUDGED_NOTE,
            "measured": measured, "not_measured": list(SCOPE_NOT_MEASURED + REVIEW_NOT_MEASURED)}


# --- Rendering -------------------------------------------------------------------------------------

def _span(span: list[int] | None) -> str:
    return "" if not span else f":{span[0]}" if span[0] == span[1] else f":{span[0]}-{span[1]}"


def _where(hunk: dict[str, Any]) -> str:
    sides = [f"{side} {_span(hunk[side])}" for side in ("before", "after") if hunk[side]]
    return f"{hunk['change']}, " + " → ".join(sides)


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
        (("rules", lambda s: s["rules"]["total"]), ("naming a guardrail", lambda s: s["rules"]["guarded"]),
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
        out.append("not read as text on the " + " and ".join(artifact["unreadable"]) + " side: nothing is counted there")
    return out


def _sides_line(result: dict[str, Any]) -> str:
    if result["mode"] == "folders":
        return f"Before: `{result['base']['dir']}`. After: `{result['head']['dir']}`."
    base, head = result["base"], result["head"]
    fork = "" if result["merge_base"] == base["sha"] else f", from their merge base {result['merge_base'][:7]}"
    count = len(result["commits"])
    return (f"Before: `{base['ref']}` ({base['sha'][:7]}{fork}). After: `{head['ref']}` ({head['sha'][:7]}), "
            f"{count} commit{'' if count == 1 else 's'}.")


def _named(artifact: dict[str, Any]) -> str:
    moved = f", was `{artifact['before_path']}`" if artifact["status"] == "renamed" else ""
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
    texts = [a for a in result["artifacts"] if a["kind"] != "code"]
    code = [a for a in result["artifacts"] if a["kind"] == "code"]
    out = ["# Change scope", "", _sides_line(result)]
    out += [f"Note: {note}." for note in result["notes"]]
    if result["commits"]:
        out += [""] + [f"- {_clip(s)}" for s in result["commits"][:LISTED]]
        if len(result["commits"]) > LISTED:
            out.append(f"- … and {len(result['commits']) - LISTED} more")
    out += ["", f"## Harness artifacts changed ({len(texts)})"]
    if not texts:
        out += ["", "None: the change touches no skill, agent, instruction file, rule, command, hook, setting, "
                    "workflow or gate. A change to code alone is read by a code review."]
    for artifact in texts:
        out += ["", f"### {_named(artifact)}", ""]
        out += [f"- {line}" for line in measured_lines(artifact)]
        out += ["", "Changed lines:"] if artifact["hunks"] else []
        for hunk in artifact["hunks"]:
            shown = (hunk["added"]["lines"] or hunk["removed"]["lines"] or [""])
            first = next((l for l in shown if l.strip()), "")
            out.append(f"- {_where(hunk)}" + (f" | {_clip(first)}" if first else ""))
    if code:
        out += ["", f"## Code a skill calls or carries ({len(code)})", "",
                "Its lines can be cited by a piece (a rule moved into code); they do not have to be covered."]
        for artifact in code:
            lines = _pair(artifact, lambda s: s["lines"])
            out.append(f"- `{artifact['path']}` ({artifact['status']}), {len(artifact['hunks'])} changed block"
                       f"{'' if len(artifact['hunks']) == 1 else 's'}" + (f", lines {_told(lines)}" if lines else ""))
    if result["other"]:
        out += ["", f"## Other changed files ({len(result['other'])})", "",
                "Not harness artifacts: a code review reads them."]
        out += [f"- `{o['path']}` ({o['status']})" for o in result["other"][:LISTED]]
        if len(result["other"]) > LISTED:
            out.append(f"- … and {len(result['other']) - LISTED} more")
    out += ["", "## Whole repository, before → after", ""] + render_repository_md(result)
    out += ["", "## Not measured", ""] + [f"- {line}" for line in result["not_measured"]]
    return "\n".join(out) + "\n"


def _piece_lines(grid: dict[str, Any], piece: dict[str, Any]) -> list[str]:
    names, concepts = grid["destinations"], grid["concepts"]
    before, after = piece["before"], piece["after"]
    outcome = piece["outcome"]
    if outcome == "waiting":
        question = piece["next"]
        return [f"An answer is missing: {question['text']}"] + [f"- {label}" for label in question["options"].values()]
    dest = piece["destination"]["name"]
    held = {side: names[s["current"]]["name"] for side, s in (("before", before), ("after", after)) if s}
    named = {side: concepts[s["concept"]]["name"] for side, s in (("before", before), ("after", after))
             if s and s["concept"]}
    if outcome == "better":
        return [f"Before: {named['before']}, held by {held['before']}. After: {held['after']}, where the grid puts it."]
    if outcome in ("worse", "added_out_of_place"):
        start = f"Before: in its place ({held['before']}). After" if before else "New"
        return [f"{start}: {named['after']}, held by {held['after']}; the grid puts it in {dest}.",
                concepts[piece["concept"]]["definition"]]
    if outcome == "added_in_place":
        return [f"New, held by {held['after']}, where the grid puts it."]
    if outcome == "lost":
        return [f"Removed while it was in its place ({held['before']}). Nothing in the change holds it now: the "
                "author says whether it was still needed."]
    if outcome == "removed":
        rest = "" if piece["concept"] == "dead_weight" else \
            f" The grid put it in {dest}: if it still matters, nothing in the change holds it."
        return [f"Removed; it was: {named['before']}, held by {held['before']}.{rest}"]
    if not named:
        return [f"In its place on both sides ({held['after']})."]
    return [f"Out of place on both sides. Before: {named['before']}, held by {held['before']}. After: "
            f"{named['after']}, held by {held['after']}. The grid puts it in {dest}."]


def render_review_md(grid: dict[str, Any], result: dict[str, Any]) -> str:
    measured = result["measured"]
    counts = result["overall"]["counts"]
    tally = ", ".join(f"{n} {OUTCOME_LABELS[o]}" for o, n in counts.items() if n) or "no piece"
    source = f" (source: {result['goal_source']})" if result["goal_source"] else " (source not given)"
    out = ["# Change review", "", _sides_line(measured), "",
           f"What it is for: {result['purpose']}", f"Starts from: {result['start']}",
           f"Tries to reach: {result['goal']}{source}", "",
           f"**Overall: {result['overall']['verdict']}** — {tally}"
           + (f", {len(result['uncovered'])} changed block(s) no piece covers" if result["uncovered"] else "") + ".",
           f"Rule: {OVERALL_RULE}",
           "", "## Measured", "", "Counted by the command on both sides, before → after."]
    texts = [a for a in measured["artifacts"] if a["kind"] != "code"]
    for artifact in texts:
        out.append(f"- {_named(artifact)}: " + ("; ".join(measured_lines(artifact)) or "nothing counted"))
    if not texts:
        out.append("- no harness artifact changed")
    code = [a["path"] for a in measured["artifacts"] if a["kind"] == "code"]
    if code:
        out.append(f"- code a skill calls or carries, changed: {', '.join(f'`{p}`' for p in code[:LISTED])}")
    out += render_repository_md(measured)
    out += [f"- note: {note}" for note in measured["notes"]]
    out += ["", "## Judged", "", JUDGED_NOTE]
    for number, piece in enumerate(result["pieces"], 1):
        cited = ", ".join(f"{side} {e}" for side in ("before", "after") if piece[side] for e in piece[side]["evidence"])
        out += ["", f"{number}. **{OUTCOME_LABELS[piece['outcome']]}** — {place._cell(piece['piece'])} ({cited})"]
        out += [f"   {line}" for line in _piece_lines(grid, piece)]
    if not result["pieces"]:
        out += ["", "No piece."]
    decided = [str(n) for n, p in enumerate(result["pieces"], 1) if p["decisions"]]
    if decided:
        out += ["", f"Resting on an answer that is the author's decision, not a fact read in the repository (what it "
                    f"costs, who must not go around it): piece {', '.join(decided)}."]
    if result["uncovered"]:
        out += ["", "### Changed lines no piece covers", "",
                "Each is a piece to add, or an `untouched` entry with its reason."]
        out += [f"- `{u['path']}`: {_where(u)}" for u in result["uncovered"]]
    if result["untouched"]:
        out += ["", "### Set aside by the reviewer", ""]
        out += [f"- {u['side']} {u['evidence']}: {u['why']}" for u in result["untouched"]]
    out += ["", "## Not measured", ""] + [f"- {line}" for line in result["not_measured"]]
    return "\n".join(out) + "\n"


# --- CLI -------------------------------------------------------------------------------------------

def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="change_command", required=True)
    sc = sub.add_parser("scope", help="the harness artifacts a change touches, measured before and after")
    rv = sub.add_parser("review", help="the reviewer's pieces of a change: better, worse, same, lost; one overall line")
    rv.add_argument("file", help="{purpose, start, goal, goal_source, pieces: [{piece, answers, before, after}], untouched}")
    for sp in (sc, rv):
        sp.add_argument("repo", nargs="?", default=".", help="repository path (default: .)")
        sp.add_argument("--base", default="origin/main", help="the branch the change will merge into: its merge "
                                                              "base with --head is the before side")
        sp.add_argument("--head", default="HEAD", help="the commit the change ends on (a local ref)")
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
    except ValueError as exc:
        print(f"change: {exc}", file=sys.stderr)
        return 2
    place._emit(args.format, result, render_review_md(grid, result))
    return 0 if result["overall"]["verdict"] in ("progresses", "no change of place") else REGRESSION


if __name__ == "__main__":
    sys.exit(main())
