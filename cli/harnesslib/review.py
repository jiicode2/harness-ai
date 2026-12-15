"""`harness review`: what the AI setup of a repository holds, and what is wrong with it, level by level.

A review is not a step and not an audit: it writes nothing, sets nothing up and asks for no target. It
answers three questions in one screen:

- **what is there**: every instruction file, skill, agent, command, hook, MCP file and CI workflow, counted
  by code, with its size and what it says of itself. On a large setup this replaces dozens of file
  listings by one call;
- **what is wrong, level by level**: each failing check of the ladder becomes a finding with a priority
  (P1, P2, P3) fixed by the table below, never by the caller;
- **what a reader found**: a findings file (`--findings`) written by whoever read the files. Each of its
  findings is refused unless it names a level, a priority and an evidence that exists in the repository,
  line included. What passes is merged with the measured findings under the same levels.

`--level` and `--priority` cut the list down to what the user asked to fix ("the P1 of level 2").
Python 3.10+, standard library only."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from typing import Any

from . import facts, maturity

SCHEMA = "harness-review/1"
PRIORITIES = ("P1", "P2", "P3")
PRIORITY_PLAIN = {
    "P1": "misleads the agent or lets a mandatory step be skipped today",
    "P2": "weakens the setup and will end up costing",
    "P3": "housekeeping",
}
# The priority of a measured finding. A judgement, written once here so that two reviews of the same
# repository say the same thing.
CHECK_PRIORITY = {
    "L1.source": "P1", "L1.single_source": "P2", "L1.short": "P2", "L1.forbidden": "P2", "L1.mode": "P3",
    "L2.maintenance": "P2", "L2.signal": "P2", "L2.rule_convention": "P3", "L2.marker_fresh": "P3",
    "L3.ci": "P1", "L3.guarded": "P2", "L3.audit": "P2", "L3.justified": "P3",
    "L4.cut_the_agent": "P1", "L4.process": "P2", "L4.contracts": "P2", "L4.clean_prs": "P2", "L4.mode": "P3",
}
DANGLING_PLAIN = {"contract": "a delegated task is named but its procedure file does not exist",
                  "guard": "a rule says it is enforced by a file that does not exist",
                  "job": "a rule says it is enforced by a CI job that no workflow defines"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "vendor", "dist", "build", "target",
             "fixtures", "testdata", "runs", ".harness", "tests", "test", "__tests__", "evals", "worktrees"}
# Directly inside one of these, a folder named `build` or `test` is a skill or a command of that name, not
# an output. One level only: a sample project kept deeper, under a skill's own `evals/` or `tests/`, is skipped.
ARTIFACT_HOMES = {"skills", "agents", "agent", "commands", "command", "rules"}
# Inside an artifact home a folder named `build` or `tests` is an artifact's own: only these are left.
HOME_LEAVE = {".git", "__pycache__", "node_modules", ".venv"}
SETTINGS_NAMES = ("settings.json", "settings.local.json")     # the agent's settings, under `.claude/`
DOC_DIRS = {"docs", "doc", "docs-site", "website"}     # a page about an agent is not an agent
NOT_AN_ARTIFACT = {"readme.md", "changelog.md", "license.md", "contributing.md", "code_of_conduct.md", "security.md"}
CODE_SUFFIXES = (".py", ".sh", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".rb", ".go", ".ps1")
PROSE_SUFFIXES = (".md", ".mdx", ".txt")
MAX_FILES = 50000              # beyond this the walk stops, and the output says so
MAX_READ_BYTES = 400_000       # a file larger than this is counted, not read
DEFAULT_LISTED = 40            # entries listed per kind without --all
DESCRIPTION_SHOWN = 110
MAX_TITLE = 200
MAX_EVIDENCE = 6               # a finding is one problem: the proofs that decide, not every place it shows
INSTRUCTION_NAMES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules", ".windsurfrules", "copilot-instructions.md"}
WORKFLOW_HOSTS = {".github", ".forgejo", ".gitea"}
OTHER_CI = {".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", "bitbucket-pipelines.yml"}
HOOK_FILES = {"hooks.json", ".pre-commit-config.yaml", "lefthook.yml", "lefthook.yaml"}
KINDS = (
    ("instructions", "instruction files", "read by the agent at the start of every session"),
    ("rules", "scoped rules", "read when the agent touches the files they name"),
    ("skills", "skills", "procedures the agent loads on demand; their descriptions are read every session"),
    ("agents", "agents", "sub-agents with their own prompt"),
    ("commands", "commands", "prompts a person starts by name"),
    ("prompts", "prompt files", "prompts kept as files"),
    ("hooks", "hooks", "code that runs around the agent's actions, whatever the agent thinks"),
    ("mcp", "MCP files", "external tools given to the agent"),
    ("plugins", "plugin manifests", "how the setup is packaged for others"),
    ("workflows", "CI workflows", "what runs on the forge, with or without an agent"),
)
DESCRIBED = {"skills", "agents", "commands"}
EVIDENCE_RE = re.compile(r"^(?P<path>.+?)(?::(?P<line>[0-9]{1,7})(?:-(?P<end>[0-9]{1,7}))?)?$")


def kind_of(rel: str) -> str | None:
    """The kind of AI artifact a path is, from where it sits and how it is named; None when it is not one."""
    parts = rel.split("/")
    name, dirs = parts[-1], parts[:-1]
    low = name.lower()
    if name == "SKILL.md":
        return "skills"
    if name in INSTRUCTION_NAMES:
        return "instructions"
    if "rules" in dirs and (".cursor" in dirs or ".claude" in dirs or ".windsurf" in dirs):
        return "rules"
    if low.endswith(".instructions.md") and ".github" in dirs:
        return "rules"
    if low.endswith((".md", ".toml")) and low not in NOT_AN_ARTIFACT and not DOC_DIRS & set(dirs):
        if low.endswith(".md") and ("agents" in dirs or "agent" in dirs and ".opencode" in dirs):
            return "agents"
        if "commands" in dirs and (low.endswith(".md") or ".gemini" in dirs) or "command" in dirs and ".opencode" in dirs:
            return "commands"
    if low.endswith(".prompt.md") or ("prompts" in dirs and low.endswith((".md", ".txt"))):
        return "prompts"
    if name in HOOK_FILES or ".husky" in dirs and not name.startswith(".") and "_" not in dirs:
        return "hooks"
    if ".githooks" in dirs or "hooks" in dirs and ".claude" in dirs:
        return "hooks"
    if name in (".mcp.json", "mcp.json"):
        return "mcp"
    if name in ("plugin.json", "marketplace.json") and ".claude-plugin" in dirs:
        return "plugins"
    if "workflows" in dirs and WORKFLOW_HOSTS & set(dirs) and low.endswith((".yml", ".yaml")):
        return "workflows"
    if rel in OTHER_CI or rel == ".circleci/config.yml":
        return "workflows"
    return None


def _front_matter(text: str) -> dict[str, str]:
    """`name` and `description` of a front matter, read without a YAML parser: a value on its line, or
    folded on the indented lines that follow."""
    found = facts.FRONT_MATTER_RE.match(text)
    if not found:
        return {}
    out: dict[str, str] = {}
    lines = found.group(1).splitlines()
    for i, line in enumerate(lines):
        key = re.match(r"^(name|description)\s*:\s*(.*)$", line)
        if not key:
            continue
        value = key.group(2).strip()
        if value in ("", ">", "|", ">-", "|-"):
            folded = []
            for more in lines[i + 1:]:
                if more.strip() and not more.startswith((" ", "\t")):
                    break
                folded.append(more.strip())
            value = " ".join(x for x in folded if x)
        out[key.group(1)] = value.strip().strip("\"'")
    return out


def _text(path: str) -> str:
    """The text of a file, or nothing when it cannot be read as text."""
    try:
        return facts._read(path) or ""
    except (UnicodeError, ValueError):
        return ""


def _json(path: str) -> Any:
    try:
        return facts.load_json(path)
    except (UnicodeError, ValueError):
        return None


def _settings_hooks(path: str) -> bool:
    data = _json(path)
    return isinstance(data, dict) and bool(data.get("hooks"))


def _skill_folder(folder: str) -> dict[str, int]:
    """What a skill carries next to its SKILL.md: how many files, how much prose, how many scripts. A
    skill folder with no script holds nothing by code of its own: what it asks is told."""
    files = prose = scripts = 0
    for root, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            files += 1
            low = name.lower()
            if low.endswith(CODE_SUFFIXES):
                scripts += 1
            elif low.endswith(PROSE_SUFFIXES):
                try:
                    if os.path.getsize(os.path.join(root, name)) <= MAX_READ_BYTES:
                        prose += len(_text(os.path.join(root, name)).splitlines())
                except OSError:
                    pass
            if files >= 2000:
                return {"files": files, "prose_lines": prose, "scripts": scripts}
    return {"files": files, "prose_lines": prose, "scripts": scripts}


def left_dirs(folder: str) -> set[str]:
    """The folder names the walk does not enter under a folder of this name."""
    return HOME_LEAVE if folder in ARTIFACT_HOMES else SKIP_DIRS


def left_out(rel: str) -> bool:
    """A path the walk of `inventory` does not reach: a sample project, vendored code, a build output."""
    dirs = rel.split("/")[:-1]
    return any(name in left_dirs(dirs[index - 1] if index else "") for index, name in enumerate(dirs))


def inventory(repo: str) -> dict[str, Any]:
    """Every AI artifact of the repository, by kind, with its size. Sample projects, vendored code and
    build outputs are left out and named."""
    repo = os.path.abspath(repo)
    kinds: dict[str, list[dict[str, Any]]] = {k: [] for k, _, _ in KINDS}
    skipped: set[str] = set()
    seen, truncated = 0, False
    for root, dirs, files in os.walk(repo):
        rel_root = os.path.relpath(root, repo).replace(os.sep, "/")
        leave = left_dirs(os.path.basename(root))
        for d in sorted(dirs):
            if d in leave and d not in (".git", "__pycache__", ".harness"):
                skipped.add(d if rel_root == "." else f"{rel_root}/{d}")
        dirs[:] = sorted(d for d in dirs if d not in leave)
        for name in sorted(files):
            seen += 1
            if seen > MAX_FILES:
                truncated = True
                break
            rel = name if rel_root == "." else f"{rel_root}/{name}"
            kind = kind_of(rel)
            path = os.path.join(root, name)
            if kind is None and name in SETTINGS_NAMES and rel_root.endswith(".claude") \
                    and _settings_hooks(path):
                kind = "hooks"
            if kind is None:
                continue
            entry: dict[str, Any] = {"path": rel, "lines": 0}
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            text = _text(path) if size <= MAX_READ_BYTES else ""
            entry["lines"] = len(text.splitlines())
            if os.path.islink(path):
                entry["link"] = True          # the same text under a second name: listed, not counted twice
            if size > MAX_READ_BYTES:
                entry["too_large"] = True
            if kind in DESCRIBED:
                meta = _front_matter(text)
                entry["name"] = meta.get("name") or (rel.split("/")[-2] if name == "SKILL.md" else name[:-3])
                entry["description"] = meta.get("description", "")
            if kind == "skills":
                entry.update(_skill_folder(root))
            kinds[kind].append(entry)
        if truncated:
            break
    described = [e for k in DESCRIBED for e in kinds[k]]
    families: dict[str, dict[str, int]] = {}
    for e in kinds["skills"]:
        family = "/".join(e["path"].split("/")[:-2]) or "."
        row = families.setdefault(family, {"skills": 0, "prose_lines": 0, "scripts": 0, "without_script": 0})
        row["skills"] += 1
        row["prose_lines"] += e["prose_lines"]
        row["scripts"] += e["scripts"]
        row["without_script"] += not e["scripts"]
    return {"kinds": kinds, "skill_families": families, "skipped": sorted(skipped), "truncated": truncated,
            "always_read": {"instruction_lines": sum(e["lines"] for e in kinds["instructions"] if not e.get("link")),
                            "descriptions": len(described),
                            "description_chars": sum(len(e.get("description") or "") for e in described),
                            "undescribed": sorted(e["path"] for e in described if not e.get("description"))}}


def _finding(level: int, priority: str, title: str, source: str, **more: Any) -> dict[str, Any]:
    return {"level": level, "priority": priority, "title": title, "source": source, **more}


# Without an instruction file, the checks that read it measure nothing: only these two say something.
WITHOUT_FILE = {"L1.source", "L3.ci"}
# Two checks fail the same way when no audit ever ran and when one ran and found something. The first
# is something nobody looked at, not a defect: it is said in those words, one priority lower.
NEVER_AUDITED = {"L3.audit": "P3", "L4.cut_the_agent": "P2"}
REFUSED_AUDIT_PRIORITY = "P2"     # a file is there and counts for nothing: something to repair, not something missing


def measured_findings(state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """The failing checks of the ladder as findings, apart those that only time brings, and whether an
    instruction file was there to measure. A check that waits for its instruction file, or that the
    owner set aside, is not a finding."""
    findings, waiting = [], []
    f = state.get("facts") or {}
    source = maturity.source_name(f) if f else maturity.DEFAULT_SOURCE
    has_file = bool(((f.get("instructions") or {}).get("source") or {}).get("path"))
    audited = bool(f.get("audit"))
    for lvl in state["levels"]:
        for check in lvl["checks"]:
            if maturity.holds(check) or check.get("follows") or (not has_file and check["id"] not in WITHOUT_FILE):
                continue
            what, action = maturity._plain(state, check)
            priority = CHECK_PRIORITY.get(check["id"], "P2")
            if not audited and check["id"] in NEVER_AUDITED:
                priority = REFUSED_AUDIT_PRIORITY if maturity._audit_refused(state) else NEVER_AUDITED[check["id"]]   # the words are the map's
            elif check["id"] == "L3.audit":
                open_p1 = ((f.get("audit") or {}).get("priorities") or {}).get("P1") or 0
                priority, what = "P1", f"the last audit left {open_p1} urgent finding(s) open"
                action = "fix the urgent findings of the last audit, or run it again if they are fixed"
            item = _finding(lvl["level"], priority, what, "measured", check=check["id"], fix=action, evidence=[])
            if check.get("waits") and not maturity._never_harvested(state, check):
                waiting.append(item)
            else:
                findings.append(item)
    for ref in state.get("dangling") or []:
        findings.append(_finding(1, "P1", f"{DANGLING_PLAIN.get(ref.get('kind'), 'a reference leads nowhere')}: `{ref.get('ref')}`",
                                 "measured", check="dangling", evidence=[f"{source}:{ref.get('line')}"],
                                 fix="fix the reference, or remove the sentence that cites it"))
    return findings, waiting, has_file


def _evidence_problem(repo: str, raw: Any, cache: dict[str, int | None]) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or any(ord(c) < 32 or c == "\x7f" for c in raw):
        return "an evidence must be a path relative to the repository, or path:line, on one line"
    found = EVIDENCE_RE.match(raw.strip())
    path, line, end = found.group("path"), found.group("line"), found.group("end")
    target = os.path.normpath(os.path.join(repo, path))
    try:
        inside = (os.path.realpath(target) + os.sep).startswith(os.path.realpath(repo) + os.sep)
        exists = os.path.exists(target)
    except (OSError, ValueError):
        inside = exists = False
    first = os.path.relpath(target, repo).replace(os.sep, "/").split("/")[0]
    if os.path.isabs(path) or not (target + os.sep).startswith(repo + os.sep) or target == repo or (exists and not inside) \
            or first == ".git":
        return f"the evidence {raw} is not a path inside the repository"
    if not exists:
        return f"the evidence {raw} names a file that does not exist"
    if line and not os.path.isfile(target):
        return f"the evidence {raw} gives a line number to a folder"
    if line:
        if target not in cache:
            cache[target] = len(_text(target).splitlines())
        last = int(end) if end else int(line)
        if not 1 <= int(line) <= last <= cache[target]:
            return f"the evidence {raw} names line {last if last > cache[target] else line} of a file of {cache[target]} line(s)"
    return None


def check_findings(data: Any, repo: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The findings a reader wrote, and what refuses them. One problem refuses the whole file: a
    finding dropped in silence would be a finding nobody decided to drop."""
    repo = os.path.abspath(repo)
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return [], ["the file must be a JSON object with a `findings` list"]
    problems, kept, cache = [], [], {}
    for i, raw in enumerate(data["findings"], 1):
        if not isinstance(raw, dict):
            problems.append(f"finding {i}: not an object")
            continue
        said = []
        if type(raw.get("level")) is not int or raw["level"] not in (1, 2, 3, 4):
            said.append("`level` must be 1, 2, 3 or 4")
        if raw.get("priority") not in PRIORITIES:
            said.append("`priority` must be P1, P2 or P3")
        title = raw.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE or len(title.splitlines()) > 1:
            said.append(f"`title` must be one line of at most {MAX_TITLE} characters")
        if not isinstance(raw.get("why"), str) or not raw["why"].strip():
            said.append("`why` must say what goes wrong if nothing changes")
        if "fix" in raw and not isinstance(raw["fix"], str):
            said.append("`fix` must be a sentence")
        evidence = raw.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            said.append("`evidence` must list at least one path or path:line")
        elif len(evidence) > MAX_EVIDENCE:
            said.append(f"`evidence` lists {len(evidence)} places: keep at most {MAX_EVIDENCE}, the ones that decide, "
                        "and say in `why` that there are others")
        else:
            said += [p for p in (_evidence_problem(repo, ev, cache) for ev in evidence) if p]
        if said:
            problems.append(f"finding {i}: " + "; ".join(said))
            continue
        kept.append(_finding(raw["level"], raw["priority"], title.strip(), "read", evidence=[e.strip() for e in evidence],
                             why=" ".join(raw["why"].split()), fix=" ".join((raw.get("fix") or "").split())))
    return ([] if problems else kept), problems


def _number(findings: list[dict[str, Any]]) -> None:
    """A short handle per finding, `2.P1.a`: the level, the priority, a letter. It is what the user
    quotes back ("fix 2.P1.a")."""
    counts: dict[tuple[int, str], int] = {}
    for f in findings:
        key = (f["level"], f["priority"])
        counts[key] = counts.get(key, 0) + 1
        n, letters = counts[key], ""
        while n:
            n, rest = divmod(n - 1, 26)
            letters = chr(97 + rest) + letters
        f["id"] = f"{f['level']}.{f['priority']}.{letters}"


def build(repo: str, findings_path: str | None = None, today: date | None = None,
          harness_dir: str = ".harness") -> tuple[dict[str, Any] | None, list[str]]:
    """The whole review as data, or the problems that refuse the findings file."""
    repo = os.path.abspath(repo)
    state = maturity.evaluate(facts.collect(repo, harness_dir, today=today))
    measured, waiting, has_file = measured_findings(state)
    read: list[dict[str, Any]] = []
    if findings_path:
        data = _json(findings_path)
        if data is None:
            return None, [f"{findings_path} is not a readable JSON file"]
        read, problems = check_findings(data, repo)
        if problems:
            return None, problems
    order = {p: i for i, p in enumerate(PRIORITIES)}
    findings = sorted(measured + read, key=lambda f: (f["level"], order[f["priority"]], f["source"] != "measured"))
    _number(findings)
    levels = []
    for lvl in state["levels"]:
        if not lvl["level"]:
            continue
        mine = [f for f in findings if f["level"] == lvl["level"]]
        held = sum(1 for c in lvl["checks"] if maturity.holds(c))
        passed = sum(1 for c in lvl["checks"] if c["passed"])
        levels.append({"level": lvl["level"], "name": lvl["name"], "plain": maturity.LEVEL_PLAIN[lvl["level"]],
                       "held": held, "passed": passed, "total": lvl["total_checks"], "set_aside": lvl["ignored_checks"],
                       "measurable": has_file or lvl["level"] == 1,
                       "counts": {p: sum(1 for f in mine if f["priority"] == p) for p in PRIORITIES},
                       "findings": mine, "waiting": [w for w in waiting if w["level"] == lvl["level"]]})
    return {"schema": SCHEMA, "repo": os.path.basename(repo), "date": state["date"],
            "level_reached": state["level"]["reached"], "inventory": inventory(repo), "levels": levels,
            "read_findings": len(read)}, []


def select(review: dict[str, Any], level: int | None, priority: str | None) -> list[dict[str, Any]]:
    return [f for lvl in review["levels"] for f in lvl["findings"]
            if (level is None or f["level"] == level) and (priority is None or f["priority"] == priority)]


NOT_MEASURABLE = "nothing to measure yet: its checks read the instruction file, and there is none"


def _state_of(lvl: dict[str, Any]) -> str:
    if not lvl.get("measurable", True):
        return "not there at all"
    aside = f", {lvl['set_aside']} set aside by you" if lvl["set_aside"] else ""
    if lvl["held"] == lvl["total"]:
        return "holds" + (f" ({aside[2:]})" if aside else "")
    passed = lvl.get("passed", lvl["held"])
    if passed == 0:
        return f"not there at all (0 of {lvl['total']}{aside})"
    return f"partly there ({passed} of {lvl['total']}{aside})"


def _finding_lines(f: dict[str, Any]) -> list[str]:
    where = f" — {', '.join(f['evidence'])}" if f.get("evidence") else ""
    origin = "read" if f["source"] != "measured" else "measured" + (f": check {f['check']}" if str(f.get("check", "")).startswith("L") else "")
    out = [f"- **{f['id']}** {f['title']}{where} [{origin}]"]
    if f.get("why"):
        out.append(f"  - why it matters: {f['why']}")
    if f.get("fix"):
        out.append(f"  - fix: {f['fix']}")
    return out


def _thousands(n: int) -> str:
    return f"{n:,}"


def render_inventory(inv: dict[str, Any], show_all: bool = False) -> list[str]:
    out = ["## What is there", "", "| Kind | Count | Lines | Biggest | What it is |", "|---|---|---|---|---|"]
    for key, label, what in KINDS:
        entries = inv["kinds"][key]
        if not entries:
            continue
        top = max(entries, key=lambda e: e["lines"])
        out.append(f"| {label} | {len(entries)} | {_thousands(sum(e['lines'] for e in entries if not e.get('link')))} "
                   f"| `{top['path']}` ({top['lines']}) | {what} |")
    if not any(inv["kinds"].values()):
        out = ["## What is there", "", "No instruction file, skill, agent, command, hook, MCP file or CI workflow was found."]
    always = inv["always_read"]
    out += ["", f"Instruction files hold {_thousands(always['instruction_lines'])} line(s) in all: an agent reads, at the start of "
            "every session, those of its own tool and of the folder it works in. The descriptions of "
            f"{always['descriptions']} skill(s), agent(s) and command(s) add {_thousands(always['description_chars'])} "
            "characters: those that are installed are read at every session too."]
    if always["undescribed"]:
        shown = always["undescribed"] if show_all else always["undescribed"][:5]
        out.append(f"Without a description, so nothing tells the agent when to use them: {len(always['undescribed'])} "
                   f"({', '.join('`' + p + '`' for p in shown)}{'' if len(shown) == len(always['undescribed']) else ', …'}).")
    families = inv.get("skill_families") or {}
    if families:
        total = {k: sum(f[k] for f in families.values()) for k in ("skills", "prose_lines", "scripts", "without_script")}
        out += ["", f"Skill folders hold {_thousands(total['prose_lines'])} line(s) of prose and {total['scripts']} script(s); "
                f"{total['without_script']} of {total['skills']} skill(s) carry no script of their own: what those ask is told to "
                "the agent, and held by code only if they call a tool kept elsewhere."]
        if len(families) > 1:
            out += ["", "| Skill family | Skills | Prose lines | Scripts | Skills without a script |", "|---|---|---|---|---|"]
            out += [f"| `{name}/` | {f['skills']} | {_thousands(f['prose_lines'])} | {f['scripts']} | {f['without_script']} |"
                    for name, f in sorted(families.items())]
    for key, label, _ in KINDS:
        entries = inv["kinds"][key]
        if not entries or key in ("instructions",) and len(entries) == 1:
            continue
        shown = entries if show_all else entries[:DEFAULT_LISTED]
        out += ["", f"### {label[0].upper() + label[1:]} ({len(entries)})"]
        for e in shown:
            said = (e.get("description") or "").replace("\n", " ")
            said = (said[:DESCRIPTION_SHOWN] + "…") if len(said) > DESCRIPTION_SHOWN and not show_all else said
            name = f"{e['name']} — " if e.get("name") else ""
            folder = f"; its folder: {e['files']} file(s), {_thousands(e['prose_lines'])} lines of prose, {e['scripts']} script(s)" \
                if e.get("files", 1) > 1 else ""
            size = "a link to another file, counted once" if e.get("link") else f"{e['lines']} lines"
            out.append(f"- {name}`{e['path']}` ({size}{', too large to read' if e.get('too_large') else ''}{folder})"
                       + (f": {said}" if said else ""))
        if len(shown) < len(entries):
            out.append(f"- … and {len(entries) - len(shown)} more: `--all` lists them")
    if inv["skipped"]:
        out += ["", "No AI artifact was looked for under (sample projects, tests, vendored code, build outputs): "
                + ", ".join(f"`{p}/`" for p in inv["skipped"][:8]) + (", …" if len(inv["skipped"]) > 8 else "") + "."]
    if inv["truncated"]:
        out.append(f"The walk stopped after {_thousands(MAX_FILES)} files: this list is incomplete.")
    return out


def render(review: dict[str, Any], level: int | None = None, show_all: bool = False) -> str:
    out = [f"# Review of {review['repo']}: what is there, and what is wrong", "",
           "Nothing is written and nothing is set up by this review. A level is a place where you can stay: "
           "a level \"not there at all\" is a fact, not a debt.", ""]
    out += render_inventory(review["inventory"], show_all)
    out += ["", "## What is wrong, level by level", "", "| Level | Where it stands | P1 | P2 | P3 |", "|---|---|---|---|---|"]
    for lvl in review["levels"]:
        c = lvl["counts"]
        out.append(f"| {lvl['level']} {lvl['name']}: {lvl['plain']} | {_state_of(lvl)} | {c['P1']} | {c['P2']} | {c['P3']} |")
    out += ["", "P1: " + PRIORITY_PLAIN["P1"] + ". P2: " + PRIORITY_PLAIN["P2"] + ". P3: " + PRIORITY_PLAIN["P3"] + ".",
            "[measured]: counted by this command. [read]: found by whoever read the files, with the evidence checked."]
    lowest_open = next((l["level"] for l in review["levels"] if l["held"] < l["total"]), None)
    for lvl in review["levels"]:
        if level is not None and lvl["level"] != level:
            continue
        has_read = any(f["source"] == "read" for f in lvl["findings"])
        detailed = level is not None or lvl.get("passed", lvl["held"]) > 0 or lvl["level"] == lowest_open or has_read
        out += ["", f"### Level {lvl['level']} — {lvl['name']}: {_state_of(lvl)}"]
        if not lvl.get("measurable", True) and not has_read:
            for f in lvl["findings"]:
                out += _finding_lines(f)
            said = NOT_MEASURABLE if not lvl["findings"] else "the other checks of this level: " + NOT_MEASURABLE
            out.append(said[0].upper() + said[1:] + ".")
            continue
        if not lvl["findings"] and not lvl["waiting"]:
            out.append("Nothing to fix here.")
            continue
        if not detailed:
            urgent = [f for f in lvl["findings"] if f["priority"] == "P1"]
            for f in urgent:
                out += _finding_lines(f)
            rest = len(lvl["findings"]) - len(urgent)
            if rest:
                out.append(f"{rest} {'other ' if urgent else ''}thing(s) missing, none urgent while the levels below are open: "
                           f"`--level {lvl['level']}` lists them.")
            continue
        for f in lvl["findings"]:
            out += _finding_lines(f)
        for w in lvl["waiting"]:
            out.append(f"- comes with time, nothing to write: {w['title']}")
    total = sum(len(l["findings"]) for l in review["levels"])
    out += ["", "## What you can ask next", ""]
    if total:
        first = next(f for l in review["levels"] for f in l["findings"])
        out += [f"- \"fix {first['id']}\", or \"fix the {first['priority']} of level {first['level']}\": one finding or one group, nothing else is touched;",
                "- \"show level 3\": the detail of one level;",
                "- \"set aside <finding>\": a check you do not want is recorded with your reason and no longer asked for;"]
    out += ["- \"guide me through the whole setup\": the step-by-step path, one level at a time (`harness-init`, then `harness-step`);",
            "- \"audit everything\": one verdict per file, with a written report (`harness-audit`)."]
    return "\n".join(out) + "\n"


def render_selection(review: dict[str, Any], picked: list[dict[str, Any]], level: int | None, priority: str | None) -> str:
    what = " ".join(x for x in (priority, f"of level {level}" if level else None) if x) or "all findings"
    out = [f"# To fix in {review['repo']}: {what} ({len(picked)} finding(s))", ""]
    if not picked:
        out.append("Nothing matches: there is nothing to fix under that level and priority.")
    for f in picked:
        out += _finding_lines(f)
    return "\n".join(out) + "\n"


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repo", nargs="?", default=".", help="the repository to review (default: the current folder)")
    p.add_argument("--findings", help="a JSON file of findings written by whoever read the files; refused unless "
                                      "each one has a level, a priority and an evidence that exists")
    p.add_argument("--level", type=int, choices=[1, 2, 3, 4], help="only this level")
    p.add_argument("--priority", choices=PRIORITIES, help="only this priority: the list of what to fix")
    p.add_argument("--inventory", action="store_true", help="only what is there, without the findings")
    p.add_argument("--all", action="store_true", help="list every artifact and its whole description")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--today", help="YYYY-MM-DD for a reproducible output")
    return p


def main(argv: list[str] | None = None, args: argparse.Namespace | None = None) -> int:
    if args is None:
        args = build_parser().parse_args(argv)
    if not os.path.isdir(args.repo):
        print(f"harness review: {args.repo} is not a folder", file=sys.stderr)
        return 2
    if args.inventory:
        inv = inventory(args.repo)
        if args.format == "json":
            json.dump(inv, sys.stdout, ensure_ascii=False, indent=2)
            sys.stdout.write("\n")
        else:
            sys.stdout.write("\n".join(render_inventory(inv, args.all)) + "\n")
        return 0
    try:
        today = date.fromisoformat(args.today) if args.today else None
    except ValueError:
        print(f"harness review: --today {args.today} is not a day written YYYY-MM-DD", file=sys.stderr)
        return 2
    review, problems = build(args.repo, args.findings, today)
    if review is None:
        print("harness review: the findings file is refused, nothing is shown from it:", file=sys.stderr)
        for p in problems:
            print(f"- {p}", file=sys.stderr)
        return 1
    picked = select(review, args.level, args.priority) if args.priority else None
    if args.format == "json" and picked is None and args.level:
        picked = select(review, args.level, None)
    if args.format == "json":
        json.dump({**review, "selected": picked} if picked is not None else review, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    elif picked is not None:
        sys.stdout.write(render_selection(review, picked, args.level, args.priority))
    else:
        sys.stdout.write(render(review, args.level, args.all))
    return 0
