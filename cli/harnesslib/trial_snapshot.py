"""Everything a `harness trial` plan would play, copied once, and the code computed from that copy.

The user agrees to a code. What is played is the copy the code was computed from, never the live files: a
commit or an edit made while the runs go on reaches no agent, and both sides keep the same data."""
from __future__ import annotations

import copy as copying
import hashlib
import json
import os
import shutil
import tempfile
from typing import Any

from . import change, progress

CODE_LENGTH = 8
PLUGIN_ROOT = "CLAUDE_PLUGIN_ROOT"
SKIPPED = frozenset({".git", "__pycache__"})
# What changes what is spent or how fast, not what is played: runs already paid stay good when it changes.
SPENDING = ("budget", "parallel")


def _walk(path: str) -> list[str]:
    """Every file and link under a folder, links not followed, what is never copied left out."""
    found = []
    for root, dirs, files in os.walk(path):
        links = [name for name in dirs if os.path.islink(os.path.join(root, name))]
        dirs[:] = sorted(name for name in dirs if name not in SKIPPED and name not in links)
        found += [os.path.join(root, name) for name in files + links if name not in SKIPPED]
    return sorted(found)


def copy(source: str, dest: str) -> None:
    """A file or a folder. A link that leaves the folder is refused: it would show an agent what the user did
    not name, and what is behind it could change after they agreed."""
    source = os.path.realpath(source)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isfile(source):
        shutil.copy(source, dest)
        return
    for path in _walk(source):
        if os.path.islink(path) and (os.path.isabs(os.readlink(path))
                                     or not (os.path.realpath(path) + os.sep).startswith(source + os.sep)):
            raise ValueError(f"{path} is a link that leaves its folder: replace it with a copy, or leave it out")
    shutil.copytree(source, dest, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*SKIPPED))


def _file_hash(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror}") from exc


def tree_hash(path: str) -> str:
    """The content of a file or a folder: names, contents, and where the links point."""
    if os.path.isfile(path):
        return _file_hash(path)
    rows = [[os.path.relpath(file, path), "link " + os.readlink(file) if os.path.islink(file) else _file_hash(file)]
            for file in _walk(path)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=True).encode()).hexdigest()


def commit_of(repo: str, ref: str) -> str:
    if ref.startswith("-"):
        raise ValueError(f"not a commit: {ref}")
    code, sha = progress._git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if code != 0 or not sha.strip():
        raise ValueError(f"not a commit of {repo}: {ref}")
    return sha.strip()


def version_path(plan: dict[str, Any], folder: str, side: str) -> str | None:
    return None if "none" in plan[side] else os.path.join(folder, "versions", side, plan["artifact"]["name"])


def _version(plan: dict[str, Any], side: str, target: str) -> None:
    given, rel = plan[side], plan["artifact"]["path"]
    if "ref" in given:
        with tempfile.TemporaryDirectory() as tmp:
            tree = os.path.join(tmp, "tree")
            change.export(plan["repo"], commit_of(plan["repo"], given["ref"]), tree)
            source = os.path.join(tree, rel)
            if not os.path.exists(source):
                raise ValueError(f"{side}: {rel} does not exist at {given['ref']}"
                                 + ('; for a new one, "before": "none"' if side == "before" else ""))
            copy(source, target)
    elif os.path.exists(given["path"]):
        copy(given["path"], target)
    else:
        raise ValueError(f"{side}: no such path: {given['path']}")
    is_skill = plan["artifact"]["kind"] == "skill"
    if is_skill != os.path.isdir(target) or (is_skill and not os.path.isfile(os.path.join(target, "SKILL.md"))):
        raise ValueError(f"{side}: not {'a folder with a SKILL.md' if is_skill else 'a file'}: {given}")
    for file in _walk(target) if is_skill else [target]:
        if not os.path.islink(file):
            with open(file, "rb") as fh:
                if PLUGIN_ROOT.encode() in fh.read():
                    raise ValueError(f"{side}: it calls programs through ${{{PLUGIN_ROOT}}}, which exist only once its "
                                     "plugin is installed: a trial lays the skill's own folder and nothing else, so its "
                                     "commands would fail on both sides. This kind of skill cannot be tried this way yet")


def take(plan: dict[str, Any], dest: str) -> dict[str, Any]:
    """Copies both versions, the data and the input files under `dest`. Returns the plan that plays from there."""
    for side in ("before", "after"):
        target = version_path(plan, dest, side)
        if target:
            _version(plan, side, target)
    before, after = version_path(plan, dest, "before"), version_path(plan, dest, "after")
    if before and after and tree_hash(before) == tree_hash(after):
        raise ValueError("both versions are identical: nothing to compare")
    base = os.path.join(dest, "base")
    if plan["data"]["kind"] == "repository":
        change.export(plan["repo"], commit_of(plan["repo"], "HEAD"), base)
    elif plan["data"]["kind"] == "provided":
        copy(plan["data"]["path"], base)
    frozen, number = copying.deepcopy(plan), 0
    seen = {_file_hash(path) for path in _walk(base) if not os.path.islink(path)}
    for case in frozen["cases"]:
        for entry in case["files"] + [h for check in case["checks"] for h in check["hidden"]]:
            is_hidden = not any(entry is given for given in case["files"])
            if is_hidden and _file_hash(entry["from"]) in seen | {_file_hash(os.path.join(dest, g["from"])) for g in case["files"]}:
                raise ValueError(f"case {case['id']}: the hidden file {entry['to']} is also in what the agent is given")
            kept = os.path.join("inputs", str(number))
            number += 1
            copy(entry["from"], os.path.join(dest, kept))
            entry["from"] = kept
    return frozen


def codes(frozen: dict[str, Any], dest: str) -> tuple[str, str]:
    """(what the user agrees to, what is played). Only the first moves with the budget and the pace."""
    def code(content: dict[str, Any]) -> str:
        text = json.dumps([content, tree_hash(dest)], sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(text.encode()).hexdigest()[:CODE_LENGTH]
    return code(frozen), code({key: value for key, value in frozen.items() if key not in SPENDING})
