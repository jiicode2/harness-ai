"""The checks of a `harness trial` plan, read by code, and the comparison of both versions.

A check passes or fails on what a run left: its files, its reply, the exit code of a command. What only a
person can judge is a `human` check: listed with what to read, never counted.

A few draws are easily luck. So the verdict comes from one exact test over all the runs (`chance_of`): "better"
is said when two versions that are the same would give such a gap at most one time in twenty, and "worse" the
same way. Each check is also told alone, "up" or "down" by the same bar (Fisher's exact test), "leans" below it:
that shows where to look, and with many checks one of them moves by luck."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import statistics
import subprocess
import tempfile
from math import comb
from typing import Any

from . import trial_process

KINDS = {   # kind -> the keys it needs
    "file_exists": ("path",), "file_contains": ("path", "pattern"), "file_lacks": ("path", "pattern"),
    "reply_contains": ("pattern",), "reply_lacks": ("pattern",), "command": ("run",), "human": (),
}
COMMON_KEYS = {"id", "what", "kind", "hidden"}
COMMAND_TIMEOUT = 300
LUCK = 0.05
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


def load(check: Any, who: str) -> dict[str, Any]:
    """One check of a plan, refused when a run could not be graded with it."""
    if not isinstance(check, dict) or not isinstance(check.get("id"), str) or not ID.fullmatch(check["id"]):
        raise ValueError(f"{who}: each check has an id in lower case, digits and dashes")
    who = f"{who}, check {check['id']}"
    if check.get("kind") not in KINDS:
        raise ValueError(f"{who}: kind is one of {', '.join(KINDS)}")
    if not isinstance(check.get("what"), str) or not check["what"].strip():
        raise ValueError(f"{who}: `what` says in plain words what it checks")
    needed = KINDS[check["kind"]]
    if any(not isinstance(check.get(key), str) or not check[key].strip() for key in needed):
        raise ValueError(f"{who}: {check['kind']} needs {' and '.join(needed)}")
    unknown = set(check) - COMMON_KEYS - set(needed)
    if unknown or ("hidden" in check and check["kind"] != "command"):
        raise ValueError(f"{who}: {', '.join(sorted(unknown)) or 'hidden'} does not go with {check['kind']}")
    if "path" in needed and (os.path.isabs(check["path"]) or ".." in check["path"].replace("\\", "/").split("/")):
        raise ValueError(f"{who}: the path stays inside the working folder")
    if "pattern" in needed:
        try:
            re.compile(check["pattern"])
        except re.error as exc:
            raise ValueError(f"{who}: the pattern is not a valid regular expression: {exc}") from exc
    return dict(check)


def told(check: dict[str, Any]) -> str:
    """How a check is read, for the person who agrees to the plan."""
    kind = check["kind"]
    if kind == "human":
        return "read by you, not counted"
    if kind == "command":
        return f"`{check['run']}` succeeds" + (", with files the agent does not see" if check["hidden"] else "")
    if kind == "file_exists":
        return f"`{check['path']}` exists"
    where = "the reply" if kind.startswith("reply") else f"`{check['path']}`"
    return f"{where} {'does not contain' if kind.endswith('lacks') else 'contains'} `{check['pattern']}`"


def true_at_start(check: dict[str, Any], files: list[dict[str, str]]) -> bool:
    """A check on a file that the case's own input files already satisfy."""
    if check["kind"] not in ("file_exists", "file_contains"):
        return False
    given = next((entry["from"] for entry in files if os.path.normpath(entry["to"]) == os.path.normpath(check["path"])), None)
    if given is None:
        return False
    return check["kind"] == "file_exists" or bool(re.search(check["pattern"], _text(given), re.M))


def _text(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _command(check: dict[str, Any], workdir: str, inputs: str) -> bool:
    """Played in a copy: neither its hidden files nor what it writes is there for the next check."""
    with tempfile.TemporaryDirectory(prefix="w-") as tmp:
        place = os.path.join(tmp, "project")
        shutil.copytree(workdir, place, symlinks=True)
        for entry in check["hidden"]:
            target = os.path.join(place, entry["to"])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy(os.path.join(inputs, entry["from"]), target)
        try:
            return trial_process.run(check["run"], place, COMMAND_TIMEOUT, shell=True)[0] == 0
        except subprocess.TimeoutExpired:
            return False


def grade(checks: list[dict[str, Any]], workdir: str, reply: str, failed: bool, inputs: str) -> dict[str, bool | None]:
    """The checks of one run. A run that failed (a timeout, too many turns) fails them all: an empty reply that
    "does not contain" an error is not a success."""
    return {check["id"]: None if check["kind"] == "human" else not failed and passed(check, workdir, reply, inputs)
            for check in checks}


def passed(check: dict[str, Any], workdir: str, reply: str, inputs: str = "") -> bool | None:
    """Whether a run passes a check; None for what a person must read."""
    kind = check["kind"]
    if kind == "human":
        return None
    if kind == "command":
        return _command(check, workdir, inputs)
    if kind.startswith("reply"):
        return bool(re.search(check["pattern"], reply, re.M)) == (kind == "reply_contains")
    found = [path for path in glob.glob(os.path.join(glob.escape(workdir), check["path"]), recursive=True)
             if os.path.isfile(path)]
    if kind == "file_exists" or not found:
        return bool(found)                       # nothing to read: neither "contains" nor "does not contain" is shown
    held = any(re.search(check["pattern"], _text(path), re.M) for path in found)
    return held == (kind == "file_contains")


def luck(low: int, low_of: int, high: int, high_of: int) -> float:
    """The chance of a gap at least this wide if both versions were the same (Fisher's exact test, one-sided)."""
    total = low + high
    return sum(comb(high_of, k) * comb(low_of, total - k) for k in range(high, min(high_of, total) + 1)
               if total - k <= low_of) / comb(low_of + high_of, total)


def moved(before: list[bool], after: list[bool]) -> str:
    """up, down, leans up, leans down or same."""
    if not before or not after:
        return "not played"
    b, a = sum(before), sum(after)
    if b * len(after) == a * len(before):
        return "same"
    up = b * len(after) < a * len(before)
    chance = luck(b, len(before), a, len(after)) if up else luck(a, len(after), b, len(before))
    return ("" if chance <= LUCK + 1e-9 else "leans ") + ("up" if up else "down")


Runs = dict[str, list[int]]      # side -> how many checks each run of one request passed


def chance_of(cases: list[Runs]) -> tuple[float, float]:
    """If both versions were the same, which run got which would be a toss: the share of the ways to deal the runs
    of each request between both sides that give the version after a total at least as high (first figure), or at
    least as low (second), as the one seen. One exact test for all the checks, so more checks do not mean more
    false alarms; whole runs are dealt, so checks that pass or fail together do not count twice."""
    totals = {0: 1}
    for case in cases:
        ways: dict[tuple[int, int], int] = {(0, 0): 1}           # (runs given to "after", their total) -> count
        for score in case["before"] + case["after"]:
            for (size, total), count in list(ways.items()):
                key = (size + 1, total + score)
                ways[key] = ways.get(key, 0) + count
        dealt = {total: count for (size, total), count in ways.items() if size == len(case["after"])}
        new: dict[int, int] = {}
        for total, count in totals.items():
            for more, times in dealt.items():
                new[total + more] = new.get(total + more, 0) + count * times
        totals = new
    seen, every = sum(sum(case["after"]) for case in cases), sum(totals.values())
    return (sum(n for total, n in totals.items() if total >= seen) / every,
            sum(n for total, n in totals.items() if total <= seen) / every)


def can_decide(cases: int, draws: int) -> bool:
    """Whether the widest gap possible would be told from luck."""
    return comb(2 * draws, draws) ** cases * LUCK >= 1 - 1e-9


def verdict(rows: list[dict[str, Any]], cases: list[Runs], missing: int) -> tuple[str, str]:
    """One word for the whole, and why."""
    if missing:
        return "not decided", f"{missing} run(s) of the plan are missing."
    moves = {row["moved"] for row in rows}
    if moves == {"same"}:
        if all(row["before"][0] == row["before"][1] for row in rows):
            return "no difference seen", ("Every check passed every time with both versions: these requests are too easy to "
                                          "tell them apart.")
        return "no difference seen", "Each check passed as often with both versions."
    higher, lower = chance_of(cases)
    if min(higher, lower) > LUCK + 1e-9:
        return "not decided", "Taken together, the gaps seen are small enough to be luck: more draws would tell."
    word, against = ("better", "down") if higher < lower else ("worse", "up")
    text = f"Taken together, the version after passes {'more' if word == 'better' else 'fewer'} checks, by more than luck explains."
    if against in moves:
        return "mixed", text + f" But at least one check clearly went {against}: look at it before concluding."
    return word, text + (f" A check leans {against}: look at it too." if f"leans {against}" in moves else "")


def _read(folder: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        with open(os.path.join(folder, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        cases, runs = plan["cases"], []
        for path in sorted(glob.glob(os.path.join(glob.escape(folder), "runs", "*", "result.json"))):
            with open(path, encoding="utf-8") as fh:
                runs.append({**json.load(fh), "folder": os.path.dirname(path)})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"{folder} is not a results folder of `trial run`: {exc}") from exc
    if not cases:
        raise ValueError(f"{folder}: the plan has no case")
    return plan, runs


def _cost(runs: list[dict[str, Any]]) -> dict[str, int | None]:
    def median(key: str) -> int | None:
        values = [run["usage"][key] for run in runs if run["usage"].get(key) is not None]
        return round(statistics.median(values)) if values else None
    return {"tokens": median("tokens"), "duration_s": median("duration_s"), "failed": sum(1 for run in runs if run["error"]),
            "denied": sum(len(run["usage"].get("denied") or []) for run in runs)}


def compare(folder: str) -> dict[str, Any]:
    plan, runs = _read(folder)
    rows, to_read = [], []
    scores: list[Runs] = []
    for case in plan["cases"]:
        scores.append({side: [sum(1 for held in run["checks"].values() if held) for run in runs
                              if run["case"] == case["id"] and run["side"] == side] for side in ("before", "after")})
        for check in case["checks"]:
            if check["kind"] == "human":
                to_read.append({"case": case["id"], "what": check["what"],
                                "folders": [run["folder"] for run in runs if run["case"] == case["id"]]})
                continue
            got = {side: [run["checks"][check["id"]] for run in runs if run["case"] == case["id"] and run["side"] == side]
                   for side in ("before", "after")}
            rows.append({"case": case["id"], "check": check["id"], "what": check["what"], "moved": moved(**got),
                         **{side: [sum(values), len(values)] for side, values in got.items()}})
    word, why = verdict(rows, scores, len(plan["cases"]) * plan["draws"] * 2 - len(runs))
    return {"artifact": plan["artifact"], "draws": plan["draws"], "verdict": word, "why": why,
            "checks": rows, "to_read": to_read,
            "cost": {side: _cost([run for run in runs if run["side"] == side]) for side in ("before", "after")}}


def render(result: dict[str, Any]) -> str:
    out = [f"# {result['artifact']['name']}, before against after: {result['verdict']}", "", result["why"], "",
           "| Request | Check | Before | After | |", "|---|---|---|---|---|"]
    out += ["| {} | {} | {} of {} | {} of {} | {} |".format(row["case"], row["what"].replace("|", "\\|"), *row["before"],
                                                          *row["after"], row["moved"]) for row in result["checks"]]
    out += ["", "| Median per run | Before | After |", "|---|---|---|"]
    for key, name in (("tokens", "Fresh tokens"), ("duration_s", "Seconds")):
        out.append(f"| {name} | " + " | ".join("not known" if result["cost"][side][key] is None else f"{result['cost'][side][key]:,}"
                                              for side in ("before", "after")) + " |")
    for key, text in (("failed", "ended in an error or a timeout, which fails all their checks"),
                      ("denied", "tool calls refused, because the plan does not allow them")):
        counts = [result["cost"][side][key] for side in ("before", "after")]
        if any(counts):
            out += ["", f"{counts[0]} before, {counts[1]} after: {text}."]
    for item in result["to_read"]:
        out += ["", f"To read yourself ({item['case']}): {item['what']}"] + [f"- {path}" for path in item["folders"]]
    out += ["", "What this does not say: it holds for these requests, this data and this model. The verdict "
            "weighs all the checks together; a single line of the table can still be luck."]
    return "\n".join(out) + "\n"
