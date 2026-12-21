"""The body of a PR opened by `/dev`: what changes, why, the plan, what is verified and what is not.

The definition of done asks the description to say these things. They are required here, not in the
skill's text: an incomplete body is not rendered, and neither is a size L change without its plan in
the diff. The size shown is the one the CLI computes, not the one the agent estimates.

With the accepted ticket and the criteria → tests mapping `/qa` leaves, the body also carries that mapping,
checked here by the rule `qa gate` applies: each agreed criterion with its tests, or the reason it has none."""
from __future__ import annotations

import os
import re
from typing import Any

from . import qa, size as size_mod, ticket
from .context import Refused, _git, _read_at

MAPPING_KEYS = ("criteria", "not_covered")
_BULLET = re.compile(r"^\s*(?:[-*+#]+|\d+[.)])\s+(?:\[[ xX]?\]\s*)?")     # the bullet `ticket check` reads a criterion after


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _texts(value: Any, empty_ok: bool = False) -> bool:
    return isinstance(value, list) and all(_text(v) for v in value) and (empty_ok or bool(value))


def validate(data: Any, sized: dict[str, Any], plans_dir: str) -> list[str]:
    """What the body lacks to be rendered, given the size of the change."""
    if not isinstance(data, dict):
        return ["the body is a JSON object: title, ticket, changes, why, plan, checked, not_verified"]
    errors = []
    carried = [key for key in MAPPING_KEYS if key in data]
    if carried:
        errors.append(f"{', '.join(carried)}: the criteria → tests mapping is not written in the body, where nothing checks it; "
                      "give it with --ticket <accepted ticket> --trace <mapping.json>")
    if not _text(data.get("title")) or "\n" in data["title"].strip():
        errors.append("title: one line, only one")
    if data.get("ticket") is not None and not _text(data.get("ticket")):
        errors.append("ticket: its key or link, or null if there is none")
    if not _texts(data.get("changes")):
        errors.append("changes: the list of what changes, at least one line")
    if not _text(data.get("why")):
        errors.append("why: the reason for the change")
    checks = data.get("checked")
    if not isinstance(checks, list) or not all(
            isinstance(c, dict) and _text(c.get("command")) and _text(c.get("result")) for c in checks):
        errors.append("checked: a list of {command, result}, empty if nothing was run")
        checks = None
    unchecked = data.get("not_verified")
    if not _texts(unchecked, empty_ok=True):
        errors.append("not_verified: a list of sentences, empty if everything is verified")
    elif checks == [] and not unchecked:
        errors.append("checked and not_verified are empty: say what was run, or what was not")
    plan = data.get("plan", [])
    if not _texts(plan, empty_ok=True):
        errors.append("plan: a list of steps")
    elif sized["size"] == "S-M" and not plan:
        errors.append("plan: a size S-M change carries its plan in the description")
    if sized["size"] == "L":
        plan_file = data.get("plan_file")
        if not _text(plan_file) or not plan_file.startswith(plans_dir + "/") or plan_file not in sized["paths"]:
            errors.append(f"plan_file: a size L change has its plan in {plans_dir}/, committed in "
                          "this branch and approved by a human before the code")
    return errors


def _uncommitted(repo: str, named: list[str]) -> str:
    """The first named test file the commit does not carry as the gate of `/qa` reads it, or "". The gate reads the
    disk; the pull request carries HEAD. So a named path must be the file itself (no `.` or `..` part, no link on the
    way, which the disk and HEAD could resolve differently), a regular file of HEAD, and the same object once git's
    own conversions (eol, clean filters) are applied: what is untracked, ignored, changed, hidden by assume-unchanged
    or skip-worktree, in a submodule, a nested repository or `.git/` is not. A path that leaves the repository or
    does not exist is the gate's to refuse."""
    root = os.path.realpath(repo)
    code, top = _git(root, "rev-parse", "--show-toplevel")    # the gate reads from `repo`, HEAD's paths start at the top
    if code:
        raise Refused(f"PR body refused:\n- criteria: {repo} is not in a work tree git can read, so nothing shows the "
                      "test files the mapping names are committed")
    top = os.path.realpath(top.decode("utf-8", "surrogateescape").rstrip("\n"))
    prefix = "" if top == root else os.path.relpath(root, top).replace(os.sep, "/") + "/"
    for name in named:
        if "\0" in name or len(name) > 300 or os.path.isabs(name):
            continue
        parts = name.replace(os.sep, "/").split("/")
        if any(part in ("", ".", "..") for part in parts):
            return f"{name} is not written as the file's own path from the repository root"
        walked = root
        for part in parts:
            walked = os.path.join(walked, part)
            if os.path.islink(walked):
                return f"{name} goes through the link {os.path.relpath(walked, root)}: name the file itself"
        if not os.path.isfile(walked):
            continue                                                  # the gate says it does not exist
        rel = prefix + "/".join(parts)
        code, tree = _git(top, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", "HEAD", "--", rel)
        entry, _, path = tree.rstrip(b"\0").partition(b"\t")
        if code or path != rel.encode("utf-8", "surrogateescape") or entry.split(b" ")[:2] not in ([b"100644", b"blob"], [b"100755", b"blob"]):
            return f"{rel} is not a file of HEAD"
        code, disk = _git(top, "hash-object", f"--path={rel}", "--", walked)
        if code or disk.strip() != entry.split(b" ")[2]:
            return f"{rel} differs from HEAD"
    return ""


def traced(repo: str, ticket_text: str, mapping: Any) -> dict[str, Any]:
    """The criteria of the ticket with what the mapping gives each, once the gate of `/qa` accepts it. Refused when
    the gate fails or the ticket lists no criterion: a body does not show a mapping `qa gate` would turn down."""
    if not isinstance(mapping, dict):
        raise Refused("PR body refused:\n- criteria: the mapping is not an object {criteria: [...], not_covered: [...]}")
    named = sorted({ref.partition("::")[0].strip() for row in (mapping.get("criteria") if isinstance(mapping, dict) else None) or []
                    if isinstance(row, dict) and isinstance(row.get("tests"), list) for ref in row["tests"] if isinstance(ref, str)} - {""})
    dirty = _uncommitted(repo, named)
    if dirty:     # the gate reads these files on the disk; the pull request carries what is committed
        raise Refused("PR body refused:\n- criteria: a test file the mapping names is not one the commit carries (" + dirty
                      + "): commit it first, so the body shows only the tests the pull request carries")
    gate = qa.gate_criteria(repo, ticket_text, mapping)
    criteria = ticket.check(ticket_text, [])["criteria"]
    if gate["status"] == qa.FAIL or not criteria:
        raise Refused(f"PR body refused:\n- criteria: {gate['evidence']}. {gate['action']}")
    rows = []
    for number, text in enumerate(criteria, 1):
        tests = [t.strip() for row in mapping["criteria"] if row["criterion"] == number for t in row["tests"]]
        reason = next((r["reason"].strip() for r in mapping.get("not_covered", [])        # the reason that excused it in the gate
                       if isinstance(r, dict) and type(r.get("criterion")) is int and r["criterion"] == number
                       and isinstance(r.get("reason"), str)
                       and len(r["reason"].strip()) >= qa.MIN_REASON), None)
        rows.append({"criterion": number, "text": _BULLET.sub("", text, count=1).strip(), "tests": tests, "reason": reason})
    return {"status": gate["status"], "evidence": gate["evidence"], "rows": rows}


def checked(table: dict[str, Any], data: Any, repo: str, base: str) -> tuple[dict[str, Any], dict[str, Any]]:
    sized = size_mod.classify(table, repo, base)
    errors = validate(data, sized, table["plans_dir"])
    if not errors and sized["size"] == "L":
        try:
            plan = _read_at(repo, "HEAD", data["plan_file"])
        except Refused:
            plan = None
        if not plan or not plan.strip():
            errors.append(f"plan_file: {data['plan_file']} is missing or empty in this branch")
    if errors:
        raise Refused("PR body refused:\n- " + "\n- ".join(errors))
    return data, sized


def _line(text: str) -> str:
    """One line and one only, with no HTML and no mention: a text can neither open a section of its
    own, nor hide the rest of the body, nor notify anyone."""
    return " ".join(text.split()).replace("&", "&amp;").replace("<", "&lt;").replace("@", "@​")


_CLOSING = re.compile(r"#(?=\d)")


def _span(text: str) -> str:
    """A text written by someone else (a criterion of the ticket, a reason, a test name), shown as one code span: GitHub
    renders no HTML, link, image, autolink or mention inside one. Backticks become quotes so the span cannot be closed,
    and `#` before a digit gets a zero-width space, in case a closing keyword were read there."""
    return "`" + _CLOSING.sub("#\u200b", " ".join(text.split()).replace("`", "'")) + "`"


def render_criteria(trace: dict[str, Any]) -> list[str]:
    out = ["", "## Acceptance criteria"]
    for row in trace["rows"]:
        held = ", ".join(_span(t) for t in row["tests"]) if row["tests"] else f"no test — {_span(row['reason'])}"
        held += f"; a human checks — {_span(row['reason'])}" if row["tests"] and row["reason"] else ""
        out.append(f"{row['criterion']}. {_span(row['text'])}: {held}")
    out.append("")
    evidence = _span(trace["evidence"])                                 # it may quote the mapping: shown as the rest of it is
    out.append(f"Each named test exists in a test file of the repository: {evidence}." if trace["status"] == qa.OK
               else f"Waiting for a human: {evidence}.")
    return out


def render_md(data: dict[str, Any], sized: dict[str, Any], trace: dict[str, Any] | None = None) -> str:
    out = ["## What changes", *[f"- {_line(q)}" for q in data["changes"]], "", "## Why", f"> {_line(data['why'])}", ""]
    out.append(f"Ticket: {_line(data['ticket'])}" if data.get("ticket") else "Ticket: none.")
    plan = [f"- {_line(p)}" for p in data.get("plan", [])]
    if data.get("plan_file") and sized["size"] == "L":
        plan.insert(0, f"Written plan: `{_line(data['plan_file'])}`.")
    if plan:
        out += ["", "## Plan", *plan]
    if trace:
        out += render_criteria(trace)
    checks = [f"- `{_line(c['command']).replace('`', chr(39))}`: {_line(c['result'])}" for c in data["checked"]]
    out += ["", "## Verified", *(checks or ["Nothing was run."])]
    out += ["", "## Not verified", *([f"- {_line(u)}" for u in data["not_verified"]] or ["Nothing reported."])]
    out += ["", "---", f"Computed size: {sized['size']} — {sized['files']} files, {sized['lines']} lines changed."]
    out += [f"Sensitive zone: `{hit['path']}` (`{hit['glob']}`, {hit['origin']})." for hit in sized["sensitive"]]
    return "\n".join(out) + "\n"
