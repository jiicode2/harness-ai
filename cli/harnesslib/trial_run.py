"""Plays the runs of a `harness trial` plan: one fresh agent per run, in a throwaway folder.

Both sides of a pair differ by the artifact under test and by nothing else. The agent never sees which side
it plays, the checks, or that it is a test: the folder has a neutral name, and reading the user's repository
and the plan's folder is denied to its file tools. A command the plan allows is not held by that."""
from __future__ import annotations

import copy as copying
import glob
import json
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import bench, trial, trial_checks, trial_process, trial_snapshot
from .trial_snapshot import copy

SIDES = ("before", "after")
RUNS_FOLDER = "runs"
LEDGER = "ledger.jsonl"
FROZEN_PLAN = "plan.json"
SNAPSHOT = "played"
BULK = frozenset({"node_modules", ".venv", "venv"})     # installed, not written: not kept for reading
GIT_PLAIN = ("-c", "commit.gpgsign=false", "-c", f"core.hooksPath={os.devnull}", "-c", f"core.excludesFile={os.devnull}")
# The settings of the copied repository could allow a command the user did not agree to, or start its hooks.
SETTINGS = (".claude/settings.json", ".claude/settings.local.json")


class DidNotStart(RuntimeError):
    """The agent never worked (not signed in, no such model): the next ones would not either."""


class Interrupted(RuntimeError):
    """The run was cut from outside: it says nothing of the version, is not kept, and will be played again.
    `tokens` is what it spent, None when that is not known."""

    def __init__(self, message: str, tokens: int | None = None):
        super().__init__(message)
        self.tokens = tokens


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def installed_path(artifact: dict[str, str]) -> str:
    """Where Claude Code finds the artifact in the working folder."""
    if artifact["kind"] == "skill":
        return f".claude/skills/{artifact['name']}"
    if artifact["kind"] == "agent":
        return f".claude/agents/{artifact['name']}.md"
    return artifact["path"]


def first_commit(workdir: str) -> None:
    """One commit of everything laid, whatever the user's git settings sign, check or ignore."""
    env = {**os.environ, **bench.GIT_ENV}
    for args in (["init", "-q", "-b", "main"], ["add", "-A", "-f"], ["commit", "-q", "-m", "import"]):
        done = subprocess.run(["git", "-C", workdir, *GIT_PLAIN, *args], env=env, capture_output=True, text=True)
        if done.returncode:
            raise ValueError(f"git {args[0]}: {done.stderr.strip()[-300:]}")


def _includes(pointer: str) -> bool:
    if not os.path.isfile(pointer):
        return False
    with open(pointer, encoding="utf-8", errors="replace") as fh:
        return "@AGENTS.md" in fh.read().replace("@./", "@")


def lay(plan: dict[str, Any], case: dict[str, Any], version: str | None, snapshot: str, workdir: str) -> dict[str, str]:
    """The working folder of one run: the data, the case's files, one version. Returns its content."""
    if os.path.isdir(os.path.join(snapshot, "base")):
        copy(os.path.join(snapshot, "base"), workdir)
    os.makedirs(workdir, exist_ok=True)
    artifact = plan["artifact"]
    for rel in (*SETTINGS, artifact["path"], installed_path(artifact)):
        _remove(os.path.join(workdir, rel))
    for entry in case["files"]:
        copy(os.path.join(snapshot, entry["from"]), os.path.join(workdir, entry["to"]))
    if version:
        copy(version, os.path.join(workdir, installed_path(artifact)))
        pointer = os.path.join(workdir, os.path.dirname(artifact["path"]), "CLAUDE.md")
        if artifact["name"] == "AGENTS.md" and not _includes(pointer):
            with open(pointer, "a", encoding="utf-8") as fh:
                fh.write("\n@AGENTS.md\n")               # the file Claude Code loads
    with open(os.path.join(workdir, ".gitignore"), "a", encoding="utf-8"):
        pass                                             # a commit needs a file
    first_commit(workdir)
    return contents(workdir)


def message(plan: dict[str, Any], case: dict[str, Any], version: str | None) -> str:
    """The request as the user would type it. A version that is not there cannot be named."""
    if version is None or plan["invoke"] == "auto" or plan["artifact"]["kind"] == "instructions":
        return case["prompt"]
    name = trial.agent_name(plan, version)
    if plan["artifact"]["kind"] == "skill":
        return f"/{name} {case['prompt']}"
    return f"Use the {name} sub-agent for this.\n\n{case['prompt']}"


def agent_command(plan: dict[str, Any], prompt: str) -> list[str]:
    """No permission bypass: writing is allowed in the working folder, a command only if the plan names it, and
    everything else is denied without a question."""
    tools = ["Edit(*)", "Write(*)", "Skill", *(f"Bash({rule})" for rule in plan["bash"])]
    if plan["artifact"]["kind"] == "agent":
        tools.append("Agent")
    return ["claude", "-p", prompt, "--output-format", "json", "--no-session-persistence", "--setting-sources", "project",
            "--strict-mcp-config", "--permission-mode", "dontAsk", *(["--model", plan["model"]] if plan["model"] else []),
            "--allowedTools", *tools,
            "--disallowedTools", *(f"{tool}(/{folder}/**)" for folder in (plan["repo"], plan["folder"])
                                   for tool in ("Read", "Edit"))]


def _fresh(usage: Any, keys: tuple[str, str, str]) -> int:
    return sum(usage.get(key) or 0 for key in keys) if isinstance(usage, dict) else 0


def fresh_tokens(data: dict[str, Any]) -> int:
    """The fresh tokens of a run. The per-model totals also count the sub-agents, where they are given."""
    models = data.get("modelUsage")
    by_model = sum(_fresh(m, ("inputTokens", "cacheCreationInputTokens", "outputTokens")) for m in models.values()) \
        if isinstance(models, dict) else 0
    return max(by_model, _fresh(data.get("usage"), ("input_tokens", "cache_creation_input_tokens", "output_tokens")))


def run_agent(workdir: str, prompt: str, plan: dict[str, Any]) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if k not in bench.AGENT_ENV_SCRUB}
    try:
        _, out, err = trial_process.run(agent_command(plan, prompt), workdir, plan["timeout"], env=env)
    except subprocess.TimeoutExpired:
        return {"reply": "", "error": "timeout exceeded", "usage": {}}
    except OSError as exc:
        raise DidNotStart(f"claude cannot be run: {exc.strerror}") from exc
    if trial_process.STOPPING.is_set():
        raise Interrupted("stopped on request")
    try:
        data = json.loads(out)
        fresh, reply = fresh_tokens(data), str(data.get("result") or "")
    except (ValueError, AttributeError) as exc:
        # It may have worked before it died: what it spent is not known, so it is not counted as free.
        raise Interrupted((err or out or "unreadable output").strip()[-500:]) from exc
    if not fresh:
        raise DidNotStart(reply[-500:] or str(data.get("subtype") or "no token was used"))
    failed = data.get("subtype") not in (None, "success")
    if data.get("is_error") and not failed:      # the service gave up (a limit, an outage), not the agent
        raise Interrupted(reply[-500:] or "the service returned an error", fresh)
    return {"reply": reply, "error": data["subtype"] if failed else None,
            "usage": {"tokens": fresh, "cache_read_tokens": (data.get("usage") or {}).get("cache_read_input_tokens") or 0,
                      "duration_s": round((data.get("duration_ms") or 0) / 1000),
                      "denied": [str((d.get("tool_input") or {}).get("command") or d.get("tool_name"))[:160]
                                 for d in data.get("permission_denials") or []]}}


def contents(workdir: str) -> dict[str, str]:
    """What is in the working folder, by content. Read without git, so that an ignored file or a repository the
    agent created inside is seen like the rest."""
    found = {os.path.relpath(path, workdir): path for path in trial_snapshot._walk(workdir) if not os.path.islink(path)}
    return {rel: trial_snapshot.tree_hash(path) for rel, path in found.items() if not BULK & set(rel.split(os.sep))}


def keep_outputs(workdir: str, before: dict[str, str], dest: str) -> list[str]:
    """Copies what the agent added or changed, so that a person can read it. Lists what it deleted too."""
    after = contents(workdir)
    changed = sorted(rel for rel in before.keys() | after.keys() if before.get(rel) != after.get(rel))
    for rel in changed:
        if rel in after:
            copy(os.path.join(workdir, rel), os.path.join(dest, rel))
    return changed


def one_run(plan: dict[str, Any], case: dict[str, Any], side: str, snapshot: str, dest: str, runner: Callable
            ) -> dict[str, Any]:
    version = trial_snapshot.version_path(plan, snapshot, side)
    parent = os.path.realpath(tempfile.mkdtemp(prefix="w-"))
    try:
        workdir = os.path.join(parent, "project")
        try:
            before = lay(plan, case, version, snapshot, workdir)
        except (OSError, ValueError) as exc:
            raise DidNotStart(f"the working folder cannot be prepared: {exc}") from exc
        agent = runner(workdir, message(plan, case, version), plan)
        return _result(case, agent, workdir, before, snapshot, dest)
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def _result(case: dict[str, Any], agent: dict[str, Any], workdir: str, before: dict[str, str], snapshot: str, dest: str
            ) -> dict[str, Any]:
    """What is kept of a run and its grade. The agent is already paid: a failure here still counts its tokens."""
    try:
        os.makedirs(dest, exist_ok=True)
        changed = keep_outputs(workdir, before, os.path.join(dest, "files"))
        with open(os.path.join(dest, "reply.md"), "w", encoding="utf-8") as fh:
            fh.write(agent["reply"])
        return {"error": agent["error"], "usage": agent["usage"], "changed": changed,
                "checks": trial_checks.grade(case["checks"], workdir, agent["reply"], bool(agent["error"]), snapshot)}
    except (OSError, ValueError) as exc:
        raise Interrupted(f"what the agent left cannot be read: {exc}", agent["usage"].get("tokens")) from exc


def schedule(plan: dict[str, Any]) -> list[tuple[str, int, str]]:
    """Every pair once before any second draw, and each side first in turn: a trial stopped half-way still
    compares like with like."""
    return [(case["id"], draw, side) for draw in range(1, plan["draws"] + 1) for case in plan["cases"]
            for side in (SIDES if draw % 2 else SIDES[::-1])]


def _reserve(plan: dict[str, Any], ledger: str, name: str) -> None:
    with bench._Locked(ledger):
        spent = bench.ledger_spent(ledger)
        if spent + plan["tokens_per_run"] > plan["budget"]:
            raise bench.OverBudget(f"{spent:,} fresh tokens spent or reserved, and one more run is estimated at "
                                   f"{plan['tokens_per_run']:,}: past the budget of {plan['budget']:,}")
        bench._write(ledger, {"run": name, "tokens": plan["tokens_per_run"], "reserved": True})


def _settle(plan: dict[str, Any], ledger: str, name: str, real: int | None) -> None:
    """The real count replaces the estimate. A run that reports none (a timeout) keeps its estimate."""
    if real is not None:
        with bench._Locked(ledger):
            bench._write(ledger, {"run": name, "tokens": real - plan["tokens_per_run"], "settles": name})


def _frozen(folder: str) -> dict[str, Any]:
    with open(os.path.join(folder, FROZEN_PLAN), encoding="utf-8") as fh:
        return json.load(fh)


def _settings(plan: dict[str, Any]) -> dict[str, Any]:
    """What the user reads and adjusts in a plan, without where its input files were read from."""
    content = copying.deepcopy(plan)
    for case in content["cases"]:
        for entry in case["files"] + [h for check in case["checks"] for h in check["hidden"]]:
            del entry["from"]
    return content


def _already_agreed(plan: dict[str, Any], agreed: str) -> tuple[dict[str, Any], str] | None:
    """The trial this code started, when a version or an input file changed since. What was agreed to is still in
    its folder, whole: the code is computed again from it, so a folder that was edited is not taken. A plan whose
    settings moved (the budget, the requests, the draws) is another plan: the earlier code does not serve it."""
    for folder in sorted(glob.glob(os.path.join(glob.escape(plan["folder"]), "trial-*"))):
        try:
            frozen = _frozen(folder)
            if _settings(frozen) == _settings(plan) and trial_snapshot.codes(frozen, os.path.join(folder, SNAPSHOT))[0] == agreed:
                return frozen, folder
        except (OSError, ValueError):
            continue
    return None


def play(plan: dict[str, Any], agreed: str | None, runner: Callable = run_agent) -> dict[str, Any]:
    """Plays what is missing of the agreed plan, from a copy made once. The same command goes on where a stopped
    trial left, and so does a new agreement that only changes the budget or the pace."""
    with tempfile.TemporaryDirectory() as tmp:
        code, played = None, None
        try:
            frozen = trial_snapshot.take(plan, tmp)
            code, played = trial_snapshot.codes(frozen, tmp)
        except ValueError:                       # a live version is gone or unusable: only an earlier copy can serve
            if not agreed or not _already_agreed(plan, agreed):
                raise
        folder = os.path.join(plan["folder"], f"trial-{played}")
        if not agreed or agreed != code:
            earlier = _already_agreed(plan, agreed) if agreed else None
            if earlier is None:
                raise trial.NotAgreed("no agent was started: " + (
                    "the plan, a version or an input changed since it was agreed to" if agreed
                    else "this plan was not agreed to")
                    + ". Show the user what `trial plan` prints now, and start with its code once they say yes")
            frozen, folder = earlier
        with bench._Locked(os.path.join(folder, "trial")):       # a second command waits, then finds the runs done
            snapshot = os.path.join(folder, SNAPSHOT)
            if not os.path.isfile(os.path.join(folder, FROZEN_PLAN)):
                shutil.rmtree(snapshot, ignore_errors=True)      # a copy cut short
                shutil.copytree(tmp, snapshot, symlinks=True)
            with open(os.path.join(folder, FROZEN_PLAN), "w", encoding="utf-8") as fh:
                json.dump(frozen, fh, ensure_ascii=False, indent=2)
            with trial_process.stoppable():
                return _play_all(frozen, folder, runner)


def _play_all(plan: dict[str, Any], folder: str, runner: Callable) -> dict[str, Any]:
    ledger, cases = os.path.join(folder, LEDGER), {case["id"]: case for case in plan["cases"]}
    wanted = schedule(plan)
    results = {run: os.path.join(folder, RUNS_FOLDER, "{}-{}-{}".format(*run)) for run in wanted}
    todo = [run for run in wanted if not os.path.isfile(os.path.join(results[run], "result.json"))]
    stop, reasons = threading.Event(), []

    def one(run: tuple[str, int, str]) -> bool:
        if stop.is_set() or trial_process.STOPPING.is_set():
            return False
        name = os.path.basename(results[run])
        try:
            _reserve(plan, ledger, name)
            shutil.rmtree(results[run], ignore_errors=True)
            try:
                result = one_run(plan, cases[run[0]], run[2], os.path.join(folder, SNAPSHOT), results[run], runner)
                if trial_process.STOPPING.is_set():      # its checks may have been cut
                    raise Interrupted("stopped on request", result["usage"].get("tokens"))
            except DidNotStart:
                _settle(plan, ledger, name, 0)
                raise
            except Interrupted as exc:
                _settle(plan, ledger, name, exc.tokens)
                raise
            _settle(plan, ledger, name, result["usage"].get("tokens"))
            partial = os.path.join(results[run], "result.json.part")
            with open(partial, "w", encoding="utf-8") as fh:
                json.dump({"case": run[0], "draw": run[1], "side": run[2], **result}, fh, ensure_ascii=False, indent=2)
            os.replace(partial, partial[:-len(".part")])
        except (bench.OverBudget, DidNotStart, Interrupted, OSError, ValueError, subprocess.SubprocessError) as exc:
            reasons.append(f"{name}: {exc}")
            stop.set()                           # the runs under way end by themselves: they are already paid
            return False
        return True

    with ThreadPoolExecutor(max_workers=plan["parallel"]) as pool:
        played = sum(pool.map(one, todo))
    if not reasons and played < len(todo):
        reasons.append("stopped on request")
    return {"folder": folder, "played": played, "kept": len(wanted) - len(todo), "missing": len(todo) - played,
            "spent": bench.ledger_spent(ledger), "stopped": reasons[0] if reasons else None}
