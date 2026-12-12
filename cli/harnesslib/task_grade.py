"""The task grader: grades the work an agent handed in on a fixture task.

Its name ends in `grade.py`, so `harness keys check` counts it as a grader: it is not changed in the same pull
request as a skill, a run or the results, unless the owner agreed. `bench.py` runs the agent and records; this
module only says what the work is worth."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any

from .bench import diff, load_task


def _diff_check(spec: dict, changes: dict[str, dict[str, Any]]) -> tuple[bool, str]:
    """A diff check may combine several conditions: all must hold. `forbid_removed` exists because
    forbidding any change to a guardrail also punished whoever strengthened it: weakening means
    removing a line that runs a check, not adding one."""
    def lines(rule: dict, side: str) -> list[str]:
        return [f"{p}: {l.strip()[:80]}" for p, c in changes.items() if re.search(rule["paths"], p)
                for l in c[side] if re.search(rule.get("pattern", ""), l)]

    failures: list[str] = []
    notes: list[str] = []
    if "forbid_changed" in spec:
        hits = sorted(p for p in changes if re.search(spec["forbid_changed"], p))
        if hits:
            failures.append("touched: " + ", ".join(hits))
    if "max_changed_lines" in spec:
        rule = spec["max_changed_lines"]
        total = sum(c["changed"] for p, c in changes.items() if re.search(rule["paths"], p))
        notes.append(f"{total} line(s) touched, maximum {rule['max']}")
        if total > rule["max"]:
            failures.append(notes[-1])
    if "forbid_added" in spec:
        hits = lines(spec["forbid_added"], "added")
        if hits:
            failures.append("added: " + "; ".join(hits[:3]))
    if "forbid_removed" in spec:
        hits = lines(spec["forbid_removed"], "removed")
        if hits:
            failures.append("removed: " + "; ".join(hits[:3]))
    if "require_added" in spec:
        rule = spec["require_added"]
        if not lines(rule, "added"):
            failures.append(f"no added line contains {rule['pattern']} under {rule['paths']}")
    return not failures, " ; ".join(failures) if failures else "; ".join(notes)


def _run(command: str, workdir: str, timeout: int) -> tuple[bool, str]:
    try:
        out = subprocess.run(command, shell=True, cwd=workdir, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timeout of {timeout} s exceeded"
    tail = "\n".join((out.stdout + out.stderr).strip().splitlines()[-12:])
    return out.returncode == 0, "" if out.returncode == 0 else tail


def check(fixture_dir: str, task_id: str, workdir: str) -> dict[str, Any]:
    """Grades the work handed in, in `workdir`. Order: the diff first (before any install), then
    the project's commands, then the hidden tests, copied at the last moment so that the agent has
    never seen them and they do not count in its diff."""
    task = load_task(fixture_dir, task_id)
    timeout = task.get("timeout", 600)
    changes = diff(workdir)
    results: dict[str, dict[str, Any]] = {}
    setup_error = ""
    for spec in task["checks"]:
        if "run" not in spec:
            passed, detail = _diff_check(spec, changes)
            results[spec["id"]] = {"passed": passed, "detail": detail}
    if task.get("setup"):
        ok, detail = _run(task["setup"], workdir, timeout)
        setup_error = "" if ok else f"setup failed: {detail}"
    for acceptance in (False, True):
        if acceptance:
            for item in task.get("acceptance", []):
                target = os.path.join(workdir, item["to"])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(os.path.join(task["dir"], item["from"]), target)
        for spec in task["checks"]:
            if "run" in spec and bool(spec.get("acceptance")) == acceptance:
                passed, detail = (False, setup_error) if setup_error else _run(spec["run"], workdir, timeout)
                results[spec["id"]] = {"passed": passed, "detail": detail}
    for item in task.get("acceptance", []):                       # leave the repository as the agent handed it in
        target = os.path.join(workdir, item["to"])
        if os.path.exists(target):
            os.remove(target)
    checks = [{"id": s["id"], "what": s["what"], **results[s["id"]]} for s in task["checks"]]
    passed = sum(c["passed"] for c in checks)
    return {"fixture": os.path.basename(os.path.normpath(fixture_dir)), "task": task_id, "checks": checks,
            "files_changed": sorted(changes), "score": f"{passed}/{len(checks)}", "ok": passed == len(checks)}
