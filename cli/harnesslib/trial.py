"""Is this skill, agent or instruction file better than before? Agents play both versions, a program grades.

  harness trial plan <plan.json>                  what would be played and what it would cost; starts no agent
  harness trial run <plan.json> --agreed <code>   plays the plan the user agreed to; spends tokens
  harness trial report <folder>                   both versions side by side, and one verdict; starts no agent
  harness trial gate                              the skill's hook: asks the user before `trial run`

`harness change` compares two texts; this compares what an agent does with each. The same requests are given,
several times, to a fresh agent holding the version before and to one holding the version after, and the
checks written in the plan are read by code.

Two things stand between a plan and its cost. The code: `plan` prints one, computed from everything that
would be played (the requests, the checks, the input files, both versions, the number of draws, the budget),
and `run` refuses any other, so that what is played is what was shown. The hook: the skill has Claude Code ask
the user before `trial run`. The code does not prove that a person said yes; the hook asks the person, in the
sessions where the skill was used."""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
from typing import Any

from . import bench, trial_checks, trial_snapshot

DEFAULT_DRAWS = 3
MAX_DRAWS = 20
MAX_CASES = 30
DEFAULT_PARALLEL = 2
MAX_PARALLEL = 6
DEFAULT_TIMEOUT = 1800
# No trial has been recorded yet: the estimate is the one the bench uses for a task on a sample project.
DEFAULT_TOKENS_PER_RUN = bench.COST["task"]
# That figure is above the mean of the runs it comes from, not a ceiling: a budget equal to the estimate would
# stop most trials before their last runs.
BUDGET_MARGIN = 1.5
DATA_KINDS = {
    "invented": "files written for the test; nothing of the user's",
    "provided": "a folder the user gives",
    "repository": "a copy of the repository's last commit",
}
INVOKES = ("named", "auto")
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
HEADER = re.compile(r"---[ \t]*\r?\n(.*?)\n---", re.S)
OWN_POWER = re.compile(r"[\"']?(?:hooks|allowed-tools|mcpServers|permissionMode)[\"']?\s*:")
TOP_KEY = re.compile(r"[^\s#\-\]})][^:]*:")
PLAN_KEYS = {"repo", "artifact", "before", "after", "invoke", "draws", "data", "cases", "bash", "model", "parallel",
             "tokens_per_run", "budget", "timeout"}
CASE_KEYS = {"id", "prompt", "files", "checks", "source"}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
FRONT_NAME = re.compile(r"^name:\s*[\"']?([\w-]+)", re.M)
RUN_CALL = re.compile(r"\btrial[\s\"'\\]+run\b")
NOT_DECIDED = 3


class NotAgreed(ValueError):
    """`run` without the code of the plan as it stands."""


def _need(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def inside(rel: Any) -> bool:
    """A relative path that stays in the folder it is laid in."""
    return (isinstance(rel, str) and bool(rel.strip()) and not os.path.isabs(rel)
            and ".." not in rel.replace("\\", "/").split("/"))


def _count(data: dict[str, Any], key: str, default: int, top: int | None = None) -> int:
    value = data.get(key, default)
    _need(isinstance(value, int) and not isinstance(value, bool) and value >= 1 and (top is None or value <= top),
          f"{key}: a whole number from 1" + (f" to {top}" if top else ""))
    return value


def _files(entries: Any, who: str, folder: str) -> list[dict[str, str]]:
    """`[{from, to}]`: `from` is read from the plan's folder, `to` is where the agent finds it."""
    _need(isinstance(entries, list), f"{who}: a list of {{from, to}}")
    read = []
    for entry in entries:
        _need(isinstance(entry, dict) and set(entry) == {"from", "to"} and isinstance(entry["from"], str),
              f"{who}: each file is {{from, to}}")
        _need(inside(entry["to"]), f"{who}: `to` stays inside the working folder: {entry['to']}")
        source = os.path.join(folder, os.path.expanduser(entry["from"]))
        _need(os.path.isfile(source), f"{who}: no such file: {source}")
        read.append({"from": os.path.abspath(source), "to": entry["to"]})
    return read


def _side(value: Any, name: str, folder: str) -> dict[str, str]:
    if value == "none" and name == "before":
        return {"none": "no such artifact"}
    _need(isinstance(value, dict) and len(value) == 1 and set(value) <= {"ref", "path"}
          and all(isinstance(v, str) and v for v in value.values()),
          f'{name}: {{"ref": "<commit>"}}, {{"path": "<file or folder>"}}' + (' or "none"' if name == "before" else ""))
    if "path" in value:
        return {"path": os.path.abspath(os.path.join(folder, os.path.expanduser(value["path"])))}
    return dict(value)


def _case(case: Any, number: int, folder: str) -> dict[str, Any]:
    who = f"case {number}"
    _need(isinstance(case, dict), f"{who}: an object")
    _need(set(case) <= CASE_KEYS, f"{who}: unknown key: {', '.join(sorted(set(case) - CASE_KEYS))}")
    _need(isinstance(case.get("id"), str) and ID.fullmatch(case["id"]), f"{who}: id in lower case, digits and dashes")
    who = f"case {case['id']}"
    _need(isinstance(case.get("prompt"), str) and case["prompt"].strip(), f"{who}: prompt is missing")
    checks = case.get("checks")
    _need(isinstance(checks, list) and checks, f"{who}: no check, so nothing would tell the two versions apart")
    read = [trial_checks.load(check, who) for check in checks]
    ids = [check["id"] for check in read]
    _need(len(ids) == len(set(ids)), f"{who}: two checks have the same id")
    _need(any(check["kind"] != "human" for check in read), f"{who}: at least one check must be read by code")
    read = [{**check, "hidden": _files(check.get("hidden", []), f"{who}, check {check['id']}", folder)} for check in read]
    return {"id": case["id"], "prompt": case["prompt"], "checks": read, "source": str(case.get("source") or "proposed"),
            "files": _files(case.get("files", []), who, folder)}


def artifact_of(repo: str, rel: Any) -> dict[str, str]:
    """What is tried: its path in the repository, its kind, and the name an agent calls it by."""
    _need(inside(rel), "artifact: a path inside the repository")
    rel = os.path.normpath(rel).replace(os.sep, "/")
    if os.path.basename(rel) == "SKILL.md":
        rel = os.path.dirname(rel)
    base = os.path.basename(rel)
    if base in INSTRUCTION_FILES:
        return {"path": rel, "kind": "instructions", "name": base}
    if "agents" in rel.split("/")[:-1] and base.endswith(".md"):
        return {"path": rel, "kind": "agent", "name": base[:-3]}
    _need(base not in ("", ".") and not os.path.isfile(os.path.join(repo, rel)),
          f"artifact: {rel} is not a skill folder, an agent of an `agents/` folder, an AGENTS.md or a CLAUDE.md")
    return {"path": rel, "kind": "skill", "name": base}


def load_plan(path: str) -> dict[str, Any]:
    """The plan with its defaults written out and its paths resolved from its own folder."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    _need(isinstance(data, dict), "the plan is a JSON object")
    _need(set(data) <= PLAN_KEYS, f"unknown key: {', '.join(sorted(set(data) - PLAN_KEYS))}")
    folder = os.path.dirname(os.path.realpath(path))
    _need(isinstance(data.get("repo"), str), "repo: the path of the repository")
    repo = os.path.realpath(os.path.join(folder, os.path.expanduser(data["repo"])))
    _need(os.path.isdir(repo), f"repo: no such folder: {repo}")
    _need(not (folder + os.sep).startswith(repo + os.sep), "the plan and its results stay outside the repository: "
          "the agents that are tested must not find the checks. Move the plan to a temporary folder")
    artifact = artifact_of(repo, data.get("artifact"))
    source = data.get("data", {"kind": "invented"})
    _need(isinstance(source, dict) and source.get("kind") in tuple(DATA_KINDS) and set(source) <= {"kind", "path"},
          f"data: kind is one of {', '.join(DATA_KINDS)}")
    if source["kind"] == "provided":
        _need(isinstance(source.get("path"), str) and source["path"], "data: `provided` needs the path of a folder")
        given = os.path.realpath(os.path.join(folder, os.path.expanduser(source["path"])))
        _need(os.path.isdir(given), "data: `provided` needs the path of an existing folder")
        _need(not (given + os.sep).startswith(folder + os.sep) and not (folder + os.sep).startswith(given + os.sep),
              "data: the folder given holds the plan, or lies in its folder: the agents would find the checks. Keep the plan "
              "in a folder of its own")
        source = {"kind": "provided", "path": given}
    else:
        _need("path" not in source, f"data: `{source['kind']}` takes no path")
    invoke = data.get("invoke", "named")
    _need(invoke in INVOKES, f"invoke: one of {', '.join(INVOKES)}")
    bash = data.get("bash", [])
    _need(isinstance(bash, list) and all(isinstance(rule, str) and rule.strip() and "\n" not in rule for rule in bash),
          "bash: a list of the commands the agents may run, such as \"npm test\" or \"python3 *\"")
    model = data.get("model")
    _need(model is None or (isinstance(model, str) and re.fullmatch(r"[\w.\[\]-]+", model) and not model.startswith("-")),
          "model: a model name")
    cases = data.get("cases")
    _need(isinstance(cases, list) and 1 <= len(cases) <= MAX_CASES, f"cases: from 1 to {MAX_CASES} requests to play")
    read = [_case(case, number, folder) for number, case in enumerate(cases, 1)]
    ids = [case["id"] for case in read]
    _need(len(ids) == len(set(ids)), "two cases have the same id")
    draws = _count(data, "draws", DEFAULT_DRAWS, MAX_DRAWS)
    each = _count(data, "tokens_per_run", DEFAULT_TOKENS_PER_RUN)
    return {"folder": folder, "repo": repo, "artifact": artifact, "before": _side(data.get("before"), "before", folder),
            "after": _side(data.get("after", {"path": os.path.join(repo, artifact["path"])}), "after", folder),
            "invoke": invoke, "draws": draws, "data": source, "cases": read, "bash": bash, "model": model,
            "parallel": _count(data, "parallel", DEFAULT_PARALLEL, MAX_PARALLEL), "tokens_per_run": each,
            "budget": _count(data, "budget", round(len(read) * draws * 2 * each * BUDGET_MARGIN)),
            "timeout": _count(data, "timeout", DEFAULT_TIMEOUT)}


def agent_name(plan: dict[str, Any], installed: str) -> str:
    """The name a sub-agent is called by: the one its header gives, its file name otherwise."""
    if plan["artifact"]["kind"] != "agent":
        return plan["artifact"]["name"]
    with open(installed, encoding="utf-8", errors="replace") as fh:
        found = FRONT_NAME.search(fh.read())
    return found.group(1) if found else plan["artifact"]["name"]


def total_runs(plan: dict[str, Any]) -> int:
    return len(plan["cases"]) * plan["draws"] * 2


def _side_text(side: dict[str, str]) -> str:
    if "none" in side:
        return "without it (it did not exist)"
    return f"commit {side['ref']}" if "ref" in side else side["path"]


def _tokens(number: int) -> str:
    return f"{number:,}"


def own_powers(plan: dict[str, Any], folder: str) -> list[str]:
    """What a version gives itself in its header: hooks run commands, allowed tools widen what the plan allows."""
    found = []
    for side in ("before", "after"):
        path = trial_snapshot.version_path(plan, folder, side)
        if path and plan["artifact"]["kind"] != "instructions":
            path = os.path.join(path, "SKILL.md") if plan["artifact"]["kind"] == "skill" else path
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                header = HEADER.match(fh.read())
            lines = header.group(1).splitlines() if header else []
            told, within = [], False
            for line in lines:                       # a power and every line of its value, up to the next key
                if TOP_KEY.match(line):
                    within = bool(OWN_POWER.match(line))
                if within and line.strip():
                    told.append(" ".join(line.split()))
            if told:
                found.append(f"The version {side} gives itself hooks or tools in its header, on top of the commands allowed "
                             f"above, and they run on this machine: `{' '.join(told)}`")
    return found


def warnings(plan: dict[str, Any]) -> list[str]:
    runs, found = total_runs(plan), []
    if not trial_checks.can_decide(len(plan["cases"]), plan["draws"]):
        found.append(f"{plan['draws']} draw(s) of {len(plan['cases'])} request(s) cannot decide anything: even if every "
                     "check failed before and passed after, it could be luck. Add draws or requests.")
    if runs * plan["tokens_per_run"] > plan["budget"]:
        found.append("The budget is below the estimate: the last runs may not start, and the comparison would then be "
                     "incomplete.")
    if plan["data"]["kind"] != "invented":
        found.append("The agents read this data and send it to the model: no secret and no personal data in it.")
    if plan["bash"]:
        found.append("The commands allowed run on this machine with the user's rights: one that can run any code "
                     "(`python3 *`) can also read or write outside the throwaway copy.")
    if any(check["kind"] == "command" for case in plan["cases"] for check in case["checks"]):
        found.append("The `command` checks run on this machine, on what the agents wrote.")
    if plan["invoke"] == "auto":
        found.append("The requests do not name it: a difference may come from the agent not using it at all, and "
                     "whether it did is not recorded.")
    already = [f"{case['id']}/{check['id']}" for case in plan["cases"] for check in case["checks"]
               if trial_checks.true_at_start(check, case["files"])]
    if already:
        found.append(f"Already true before any agent works, so it tells little: {', '.join(already)}.")
    return found


def render_plan(plan: dict[str, Any], code: str, path: str, powers: list[str]) -> str:
    runs, kind = total_runs(plan), plan["artifact"]["kind"]
    out = [f"# Test plan: {kind} {plan['artifact']['name']}, before against after", "",
           f"- Before: {_side_text(plan['before'])}", f"- After: {_side_text(plan['after'])}",
           f"- Data: {plan['data']['kind']} ({plan['data'].get('path') or DATA_KINDS[plan['data']['kind']]})",
           f"- Runs: {len(plan['cases'])} request(s) x {plan['draws']} draw(s) x 2 versions = {runs} agent runs, "
           f"{plan['parallel']} at a time, model: {plan['model'] or 'the default one'}",
           f"- Cost: about {_tokens(runs * plan['tokens_per_run'])} fresh tokens ({_tokens(plan['tokens_per_run'])} per run, "
           "an estimate; cache reads come on top)",
           f"- Budget: {_tokens(plan['budget'])} fresh tokens, the most you agree to; no run starts whose estimate would pass it",
           f"- What the agents may do: read and write in a throwaway copy, and run: {', '.join(plan['bash']) or 'no command'}",
           "", "## Requests"]
    for case in plan["cases"]:
        out += ["", f"### {case['id']} (from: {case['source']})", "", "> " + case["prompt"].strip().replace("\n", "\n> "), ""]
        out += [f"- Input: {entry['to']}" for entry in case["files"]]
        out += [f"- Check `{check['id']}`: {check['what']} ({trial_checks.told(check)})" for check in case["checks"]]
    found = powers + warnings(plan)
    if found:
        out += ["", "## To know before agreeing", ""] + [f"- {line}" for line in found]
    out += ["", "## What you can change", "",
            "- the number of draws (`draws`): more settles smaller differences and costs more",
            "- the data (`data`): " + "; ".join(f"`{name}`, {what}" for name, what in DATA_KINDS.items()),
            "- the requests and the checks (`cases`): edit, remove or add; a test book of yours can replace them all",
            "- what it is compared with (`before`): another commit, another copy, or nothing",
            "- whether the requests name it (`invoke`: `named`) or leave the agent to find it (`auto`)",
            "- the budget, the model, how many runs at a time, the commands allowed", "",
            "## To start", "", "Nothing has been started. Any change above gives a new code, and the old one is then refused.",
            "", f"Code of this plan: {code}", f"`trial run {shlex.quote(path)} --agreed {code}`"]
    return "\n".join(out) + "\n"


def gate(payload: Any) -> dict[str, Any] | None:
    """The answer to the PreToolUse hook of the skill: ask the user before `trial run`, silence for the rest.
    The question gives the size and the budget when the plan can be read; it is asked all the same otherwise."""
    call = payload.get("tool_input") if isinstance(payload, dict) else None
    command = call.get("command") if isinstance(call, dict) else None
    found = RUN_CALL.search(command) if isinstance(command, str) else None
    if not found:
        return None
    reason = "This starts agents that spend tokens."
    try:
        words = shlex.split(command[found.end():])
        path = next(word for word in words if word.endswith(".json"))
        plan = load_plan(os.path.join(str(payload.get("cwd") or "."), os.path.expanduser(path)))
        reason = (f"Test of {plan['artifact']['name']}, before against after: {total_runs(plan)} agent runs, about "
                  f"{_tokens(total_runs(plan) * plan['tokens_per_run'])} fresh tokens, budget {_tokens(plan['budget'])}.")
    except (ValueError, OSError, StopIteration):
        pass
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": reason}}


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="trial_command", required=True)
    pl = sub.add_parser("plan", help="what would be played, what it would cost, what can be changed; starts no agent")
    pl.add_argument("plan", help="the plan (JSON), outside the repository")
    rn = sub.add_parser("run", help="plays the plan the user agreed to; spends tokens")
    rn.add_argument("plan")
    rn.add_argument("--agreed", metavar="CODE", help="the code `trial plan` printed for the plan the user agreed to")
    rp = sub.add_parser("report", help="both versions side by side and one verdict; starts no agent")
    rp.add_argument("folder", help="the results folder `trial run` printed")
    rp.add_argument("--format", choices=["md", "json"], default="md")
    sub.add_parser("gate", help="the hook the skill declares: reads a tool call on its input, asks the user before `trial run`")
    return p


def _gate_main() -> int:
    try:
        answer = gate(json.load(sys.stdin))
    except ValueError:
        answer = None
    if answer:
        print(json.dumps(answer))
    return 0


def main(argv: list[str] | None = None, args: argparse.Namespace | None = None) -> int:
    from . import trial_run
    args = args or build_parser().parse_args(argv)
    if args.trial_command == "gate":
        return _gate_main()
    try:
        if args.trial_command == "report":
            result = trial_checks.compare(args.folder)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.format == "json"
                  else trial_checks.render(result), end="")
            return 0 if result["verdict"] in ("better", "no difference seen") else NOT_DECIDED
        plan = load_plan(args.plan)
        if args.trial_command == "plan":
            with tempfile.TemporaryDirectory() as tmp:
                agreed, _ = trial_snapshot.codes(trial_snapshot.take(plan, tmp), tmp)
                print(render_plan(plan, agreed, args.plan, own_powers(plan, tmp)), end="")
            return 0
        done = trial_run.play(plan, args.agreed)
    except (ValueError, OSError, bench.OverBudget) as exc:
        print(f"harness trial: {exc}", file=sys.stderr)
        return 2
    print(f"{done['played']} run(s) played, {done['kept']} already there, {done['missing']} missing; "
          f"{_tokens(done['spent'])} fresh tokens.")
    if done["stopped"]:
        print(f"Stopped: {done['stopped']}")
    print(f"Results: {done['folder']}")
    return NOT_DECIDED if done["missing"] else 0
