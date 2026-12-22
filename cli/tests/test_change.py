"""Tests of `harness change`: what a change touches in a harness, measured on both sides, and the
reviewer's pieces of that change judged by the placement grid."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import warnings
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import harness  # noqa: E402
from harnesslib import change, place  # noqa: E402

SKILL = "---\nname: demo\ndescription: {description}\n---\n# Demo\n\n{body}\n"
SKILL_PATH = "skills/demo/SKILL.md"
FIRST = 7                      # the first line of a skill's body in `SKILL`
CI_PATH = ".github/workflows/ci.yml"
CI = "jobs:\n  test:\n    run: make test\n"
RULE = {"nature": "rule", "incident": "yes", "checkable": "yes", "bypass_rule": "dev"}      # → ci_check
COMPUTE = {"nature": "compute", "when": "on_demand"}                                        # → cli
PROCEDURE = {"nature": "procedure"}                                                         # → skill
KNOWN = {"nature": "knowledge", "scope": "discoverable"}                                    # → nothing
SENTENCES = {"purpose": "releases the package", "start": "the tests are asked for in a sentence",
             "goal": "the tests are run by the CI", "goal_source": "the pull request's title"}


def skill(*body: str, description: str = "Releases the package.") -> str:
    return SKILL.format(description=description, body="\n".join(body))


def write(root: str, files: dict[str, str | bytes]) -> str:
    for path, text in files.items():
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    return root


def git(repo: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8").strip()


def commit(repo: str, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = harness.main(list(argv))
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


class Folders(unittest.TestCase):
    """Two folders in a temporary place: the `--before DIR --after DIR` side of the command."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.before = os.path.join(self.tmp, "before")
        self.after = os.path.join(self.tmp, "after")
        os.makedirs(self.before)
        os.makedirs(self.after)

    def sides(self, before: dict, after: dict) -> None:
        write(self.before, before)
        write(self.after, after)

    def scope(self) -> dict:
        with change.open_sides(before=self.before, after=self.after) as sides:
            return change.scope(sides)

    def review_file(self, pieces: list, untouched: list | None = None, **more) -> str:
        path = os.path.join(self.tmp, "review.json")
        data = {**SENTENCES, "pieces": pieces, **more}
        if untouched is not None:
            data["untouched"] = untouched
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def review(self, pieces: list, untouched: list | None = None, fmt: str = "json", **more) -> tuple[int, object, str]:
        code, out, err = run("change", "review", self.review_file(pieces, untouched, **more),
                             "--before", self.before, "--after", self.after, "--format", fmt)
        return code, (json.loads(out) if fmt == "json" and out else out), err

    def artifact(self, result: dict, path: str) -> dict:
        return next(a for a in result["artifacts"] if a["path"] == path)


class HunkTests(unittest.TestCase):
    def test_each_block_carries_its_lines_on_each_side(self):
        found = change.hunks("a\nb\nc\nd\ne\n", "a\nB\nc\ne\nf\ng\n")
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in found],
                         [("modified", [2, 2], [2, 2]), ("removed", [4, 4], None), ("added", None, [5, 6])])
        self.assertEqual(found[0]["removed"]["lines"], ["b"])
        self.assertEqual(found[2]["added"], {"lines": ["f", "g"], "more": 0})

    def test_a_file_added_or_removed_is_one_block(self):
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in change.hunks(None, "a\nb\n")],
                         [("added", None, [1, 2])])
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in change.hunks("a\nb\n", None)],
                         [("removed", [1, 2], None)])
        self.assertEqual(change.hunks("a\n", "a\n"), [])

    def test_a_long_block_keeps_its_first_lines_and_says_how_many_more(self):
        added = change.hunks("", "\n".join(str(n) for n in range(change.TEXT_SHOWN + 5)))[0]["added"]
        self.assertEqual((len(added["lines"]), added["more"]), (change.TEXT_SHOWN, 5))

    def test_a_file_too_long_to_compare_is_one_changed_block(self):
        with mock.patch.object(change, "MAX_DIFF_LINES", 3):
            found = change.hunks("a\nb\nc\nd\n", "a\nb\nc\nD\n")
            self.assertEqual([(h["change"], h["before"], h["after"]) for h in found], [("modified", [1, 4], [1, 4])])
            self.assertEqual(change.hunks("a\nb\nc\nd\n", "a\nb\nc\nd\n"), [])


class ArtifactKindTests(unittest.TestCase):
    def kind(self, path: str) -> str | None:
        return change.artifact_kind(path, {"skills/demo"}, {"run.py", "cli/tool.py"}, {"cli"})

    def test_what_review_lists_and_what_a_change_also_touches(self):
        for path, kind in {
            "skills/demo/SKILL.md": "skills", "AGENTS.md": "instructions", "agents/helper.md": "agents",
            ".claude/rules/api.md": "rules", "commands/ship.md": "commands", ".claude/hooks/stop.sh": "hooks",
            ".github/workflows/ci.yml": "workflows", ".mcp.json": "mcp", ".claude/settings.json": "settings",
            ".claude/settings.local.json": "settings", "docs/agents/gates.json": "gates",
            "docs/agents/review.md": "gates", "skills/demo/references/map.md": "skill_files",
            "skills/demo/scripts/do.py": "code", "cli/tool.py": "code", "cli/lib/more.py": "code", "run.py": "code",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(self.kind(path), kind)

    def test_the_rest_is_for_a_code_review(self):
        for path in ("src/app.py", "README.md", "docs/guide.md", "cli/notes.txt", "settings.json",
                     "fixtures/repos/x/AGENTS.md", "cli/tests/test_tool.py", "node_modules/x/SKILL.md",
                     "skills/demo/__pycache__/x.py"):
            with self.subTest(path=path):
                self.assertIsNone(self.kind(path))

    def test_every_kind_has_a_name(self):
        self.assertTrue(set(change.KIND_NAMES) >= {k for k, _, _ in change.review.KINDS})


class CliCallTests(unittest.TestCase):
    def test_a_call_this_cli_knows_resolves_and_another_script_is_not_resolved(self):
        resolves = change.resolver()
        self.assertIs(resolves("harness.py", ("place", "review")), True)
        self.assertIs(resolves("harness.py", ("status", "somewhere")), True)
        self.assertIs(resolves("harness.py", ("place", "nope")), False)
        self.assertIs(resolves("harness.py", ("nope",)), False)
        self.assertIsNone(resolves("harness.py", ()))
        self.assertIsNone(resolves("ai_sdlc.py", ("qa", "gate")))

    def test_without_the_cli_nothing_is_resolved(self):
        with mock.patch.dict(sys.modules, {"harness": None}):
            self.assertIsNone(change.resolver()("harness.py", ("status",)))


class ScopeFolderTests(Folders):
    def test_artifacts_are_sorted_from_the_rest_with_their_status(self):
        calls = "Run `scripts/check.py` then `python3 \"${CLAUDE_PLUGIN_ROOT}/cli/tool.py\" x`."
        self.sides(
            {SKILL_PATH: skill("Tag.", calls), "skills/demo/references/notes.md": "one\n", "scripts/check.py": "1\n",
             "scripts/lib.py": "1\n", "src/app.py": "1\n", "agents/helper.md": "---\nname: helper\n---\nHelp.\n",
             "commands/old.md": "Ship it.\n", ".claude/settings.json": "{}\n", "docs/agents/gates.json": "{}\n",
             "fixtures/repos/x/AGENTS.md": "# x\n", "same.md": "same\n", ".git/config": "a\n"},
            {SKILL_PATH: skill("Tag now.", calls), "skills/demo/references/notes.md": "two\n",
             "scripts/check.py": "2\n", "scripts/lib.py": "2\n", "src/app.py": "2\n", "commands/new.md": "Ship it.\n",
             ".claude/settings.json": "{\"a\": 1}\n", "docs/agents/gates.json": "{\"b\": 2}\n",
             "fixtures/repos/x/AGENTS.md": "# y\n", "same.md": "same\n", "AGENTS.md": "# Demo\n",
             ".git/config": "b\n"})
        result = self.scope()
        self.assertEqual({a["path"]: (a["kind"], a["status"]) for a in result["artifacts"]}, {
            SKILL_PATH: ("skills", "modified"), "skills/demo/references/notes.md": ("skill_files", "modified"),
            "scripts/check.py": ("code", "modified"), "scripts/lib.py": ("code", "modified"),
            "agents/helper.md": ("agents", "removed"), "commands/new.md": ("commands", "renamed"),
            ".claude/settings.json": ("settings", "modified"), "docs/agents/gates.json": ("gates", "modified"),
            "AGENTS.md": ("instructions", "added")})
        self.assertEqual(result["other"], [{"path": "fixtures/repos/x/AGENTS.md", "status": "modified"},
                                           {"path": "src/app.py", "status": "modified"}])
        self.assertEqual(self.artifact(result, "commands/new.md")["before_path"], "commands/old.md")
        self.assertEqual(self.artifact(result, "commands/new.md")["hunks"], [])
        removed = self.artifact(result, "agents/helper.md")
        self.assertEqual((removed["after"], removed["before"]["lines"]), (None, 4))
        self.assertEqual((result["mode"], result["merge_base"], result["commits"]), ("folders", None, []))

    def test_a_skill_is_counted_on_both_sides(self):
        self.sides(
            {SKILL_PATH: skill("Run `python3 \"${CLAUDE_PLUGIN_ROOT}/cli/harness.py\" status .`.", "See `docs/a.md`."),
             "docs/a.md": "a\n"},
            {SKILL_PATH: skill("Run `python3 \"${CLAUDE_PLUGIN_ROOT}/cli/harness.py\" status .`.",
                               "Then `python3 \"${CLAUDE_PLUGIN_ROOT}/cli/harness.py\" nope now`.",
                               "And `python3 \"${CLAUDE_PLUGIN_ROOT}/cli/ai_sdlc.py\" qa gate .`.",
                               "See `docs/a.md` and `docs/b.md`.", description="Releases the package, twice."),
             "skills/demo/scripts/do.py": "1\n"})
        found = self.artifact(self.scope(), SKILL_PATH)
        before, after = found["before"], found["after"]
        self.assertEqual((before["lines"], after["lines"]), (8, 10))
        self.assertEqual((before["description_chars"], after["description_chars"]), (21, 28))
        self.assertEqual((before["folder"]["scripts"], after["folder"]["scripts"]), (0, 1))
        self.assertEqual(before["cli_calls"], [{"call": "harness.py status", "resolves": True}])
        self.assertEqual(after["cli_calls"], [{"call": "harness.py status", "resolves": True},
                                              {"call": "harness.py nope now", "resolves": False},
                                              {"call": "ai_sdlc.py qa gate", "resolves": None}])
        self.assertEqual((before["cited_paths"], after["cited_paths"]),
                         ({"cited": 1, "missing": []}, {"cited": 2, "missing": ["docs/a.md", "docs/b.md"]}))
        self.assertNotIn("rules", after)
        told = "\n".join(change.measured_lines(found))
        self.assertIn("lines: 8 → 10", told)
        self.assertIn("description, read at every session (characters): 21 → 28", told)
        self.assertIn("files in its folder: 1 → 2, lines of prose: 8 → 10, scripts: 0 → 1", told)
        self.assertIn("CLI calls: 1 → 3, cited paths: 1 → 2", told)
        self.assertIn("a subcommand this CLI does not know: `harness.py nope now`", told)
        self.assertIn("that were found or not cited before: `docs/a.md`, `docs/b.md`", told)

    def test_an_instruction_file_is_counted_by_the_rule_convention(self):
        rules = "# Demo\n\n## Rules\n- Tests pass. Why: incident 12. Enforced by: `ci.sh` [2026-11]\n"
        self.sides({"AGENTS.md": rules, "ci.sh": "exit 0\n"},
                   {"AGENTS.md": rules + "- No secret in the code. Enforced by: `scan/secrets.sh`\n"
                                         "- Small commits. (unverified)\n", "ci.sh": "exit 0\n"})
        result = self.scope()
        found = self.artifact(result, "AGENTS.md")
        self.assertEqual(found["before"]["rules"],
                         {"total": 1, "guarded": 1, "marked_unverified": 0, "justified": 1, "dated": 1})
        self.assertEqual(found["after"]["rules"],
                         {"total": 3, "guarded": 2, "marked_unverified": 1, "justified": 1, "dated": 1})
        self.assertEqual((found["before"]["dangling"], [d["ref"] for d in found["after"]["dangling"]]),
                         ([], ["scan/secrets.sh"]))
        told = "\n".join(change.measured_lines(found))
        self.assertIn("rules, counted as bullets under Rules or Forbidden or naming a guardrail: 1 → 3, naming a "
                      "guardrail: 1 → 2, marked unverified: 0 → 1, saying why: 1 → 1, dated: 1 → 1", told)
        self.assertNotIn("outside those sections", told)
        self.assertIn("references that lead nowhere, new: `scan/secrets.sh` (line 5)", told)
        repo = result["repository"]
        self.assertEqual((repo["before"]["instruction_lines"], repo["after"]["instruction_lines"]), (4, 6))
        self.assertEqual(repo["before"]["checks_total"], repo["after"]["checks_total"])
        self.assertGreater(repo["before"]["checks_total"], 10)
        self.assertNotIn("checks", repo["before"])

    def test_a_level_check_that_changes_side_is_named(self):
        self.sides({"README.md": "x\n"}, {"README.md": "x\n", "AGENTS.md": "# Demo\n\nMode: assistance\n"})
        result = self.scope()
        flipped = {f["check"]: (f["before"], f["after"]) for f in result["repository"]["checks_flipped"]}
        self.assertEqual(flipped.get("L1.source"), (False, True))
        self.assertIn("L1.source now holds", change.render_scope_md(result))

    def test_an_answer_key_changed_with_what_it_grades_is_said(self):
        self.sides({SKILL_PATH: skill("Tag."), "fixtures/repos/x/expected.json": "{}\n"},
                   {SKILL_PATH: skill("Tag now."), "fixtures/repos/x/expected.json": "{\"a\": 1}\n"})
        result = self.scope()
        self.assertEqual(result["answer_key"], {"keys": ["fixtures/repos/x/expected.json"], "graded": [SKILL_PATH],
                                                "together": True})
        self.assertIn("`harness keys check` refuses that", change.render_scope_md(result))

    def test_an_answer_key_changed_alone_is_said_too(self):
        self.sides({"fixtures/repos/x/traps.md": "a\n"}, {"fixtures/repos/x/traps.md": "b\n"})
        result = self.scope()
        self.assertFalse(result["answer_key"]["together"])
        self.assertIn("an answer key or a grader changes, alone", change.render_scope_md(result))

    def test_an_artifact_that_is_not_text_is_named_and_not_counted(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: b"\xff\xfe\x00bad"})
        found = self.artifact(self.scope(), SKILL_PATH)
        self.assertEqual((found["unreadable"], found["after"]), (["after"], None))
        self.assertIn("not read as text on the after side", "\n".join(change.measured_lines(found)))

    def test_the_markdown_says_what_changed_what_is_counted_and_what_is_not(self):
        self.sides({SKILL_PATH: skill("Tag.", "Run `scripts/check.py`."), "scripts/check.py": "1\n", "src/a.py": "1\n"},
                   {SKILL_PATH: skill("Tag now.", "Run `scripts/check.py`."), "scripts/check.py": "2\n",
                    "src/a.py": "2\n"})
        code, out, _ = run("change", "scope", "--before", self.before, "--after", self.after)
        self.assertEqual(code, 0)
        for expected in ("# Change scope", f"Before: `{self.before}`. After: `{self.after}`.",
                         "## Harness artifacts changed (1)", f"### `{SKILL_PATH}` — skill, modified",
                         f"- modified, before :{FIRST} → after :{FIRST} | Tag now.",
                         "## Code and guardrails (1)", "- `scripts/check.py` (code, modified), 1 changed block, lines 1 → 1",
                         "## Other changed files: not recognised as harness artifacts (1)", "- `src/a.py` (modified)",
                         "## Whole repository, before → after", "## Not measured", "only a blind run says it"):
            with self.subTest(expected=expected):
                self.assertIn(expected, out)

    def test_two_identical_folders_change_nothing(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.")})
        result = self.scope()
        self.assertEqual((result["artifacts"], result["other"]), ([], []))
        self.assertIn("None recognised: the change touches no skill", change.render_scope_md(result))

    def test_long_lists_are_cut_and_say_so(self):
        self.sides({}, {f"src/f{n:02}.py": "1\n" for n in range(change.LISTED + 2)})
        result = self.scope()
        result["commits"] = [f"feat: {n}" for n in range(change.LISTED + 3)]
        told = change.render_scope_md(result)
        self.assertIn("- … and 2 more", told)
        self.assertIn("- … and 3 more", told)

    def test_the_json_output_has_the_declared_shape(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag now.")})
        code, out, _ = run("change", "scope", "--before", self.before, "--after", self.after, "--format", "json")
        result = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(set(result), {"schema", "mode", "base", "head", "merge_base", "commits", "notes", "artifacts",
                                       "other", "repository", "answer_key", "not_measured"})
        self.assertEqual(result["schema"], change.SCHEMA)
        self.assertEqual(set(result["artifacts"][0]), {"path", "before_path", "kind", "status", "moved", "hunks",
                                                       "units", "before", "after", "bullets_elsewhere", "unreadable"})
        self.assertEqual(result["artifacts"][0]["units"], [{"change": "modified", "before": [FIRST, FIRST],
                                                            "after": [FIRST, FIRST]}])
        self.assertEqual(set(result["artifacts"][0]["hunks"][0]), {"change", "before", "after", "removed", "added"})

    def test_two_folders_are_given_together_and_exist(self):
        for argv in (("--before", self.before), ("--after", self.after),
                     ("--before", self.before, "--after", os.path.join(self.tmp, "nope"))):
            with self.subTest(argv=argv):
                code, _, err = run("change", "scope", *argv)
                self.assertEqual(code, 2)
                self.assertIn("change: ", err)


class ScopeGitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        write(self.repo, {SKILL_PATH: skill("Run the tests before tagging.", "Tag the release."),
                          "agents/helper.md": "---\nname: helper\ndescription: Helps.\n---\n" + "Help.\n" * 12,
                          "commands/old.md": "Ship it.\n", "src/app.py": "1\n", "CLAUDE.md": "x\n"})
        self.start = commit(self.repo, "feat: start")
        git(self.repo, "checkout", "-q", "-b", "work")

    def change_the_branch(self) -> str:
        os.remove(os.path.join(self.repo, "commands/old.md"))
        os.remove(os.path.join(self.repo, "src/app.py"))
        write(self.repo, {SKILL_PATH: skill("Tag the release."), CI_PATH: CI, "commands/new.md": "Ship it.\n"})
        commit(self.repo, "feat: the CI runs the tests")
        os.makedirs(os.path.join(self.repo, "agents/kept"))
        os.rename(os.path.join(self.repo, "agents/helper.md"), os.path.join(self.repo, "agents/kept/helper.md"))
        with open(os.path.join(self.repo, "agents/kept/helper.md"), "a", encoding="utf-8") as fh:
            fh.write("One more line.\n")
        return commit(self.repo, "docs: the helper moves")

    def scope(self, *argv: str) -> dict:
        code, out, err = run("change", "scope", self.repo, "--format", "json", *argv)
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def test_a_branch_is_compared_with_its_merge_base(self):
        head = self.change_the_branch()
        git(self.repo, "checkout", "-q", "main")
        write(self.repo, {"src/later.py": "1\n", "AGENTS.md": "# Later\n"})
        later = commit(self.repo, "feat: main moved on")
        git(self.repo, "checkout", "-q", "work")
        result = self.scope("--base", "main")
        self.assertEqual((result["mode"], result["base"], result["head"], result["merge_base"]),
                         ("git", {"ref": "main", "sha": later}, {"ref": "HEAD", "sha": head}, self.start))
        self.assertEqual(result["commits"], ["docs: the helper moves", "feat: the CI runs the tests"])
        self.assertEqual({a["path"]: (a["kind"], a["status"], a["before_path"]) for a in result["artifacts"]}, {
            SKILL_PATH: ("skills", "modified", SKILL_PATH), CI_PATH: ("workflows", "added", None),
            "commands/new.md": ("commands", "renamed", "commands/old.md"),
            "agents/kept/helper.md": ("agents", "renamed", "agents/helper.md")})
        self.assertEqual(result["other"], [{"path": "src/app.py", "status": "removed"}])
        moved = next(a for a in result["artifacts"] if a["path"] == "agents/kept/helper.md")
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in moved["hunks"]], [("added", None, [17, 17])])
        self.assertEqual((moved["before"]["lines"], moved["after"]["lines"]), (16, 17))
        told = run("change", "scope", self.repo, "--base", "main")[1]
        self.assertIn(f"Before: `main` ({later[:7]}, from their merge base {self.start[:7]}). After: `HEAD` "
                      f"({head[:7]}), 2 commits.", told)
        self.assertIn("### `agents/kept/helper.md` — agent, renamed, was `agents/helper.md`", told)
        self.assertIn("- feat: the CI runs the tests", told)

    def test_the_refs_and_two_folders_of_the_same_content_measure_the_same(self):
        head = self.change_the_branch()
        measured = self.scope("--base", "main")
        before, after = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        change.export(self.repo, self.start, before)
        change.export(self.repo, head, after)
        with change.open_sides(before=before, after=after) as sides:
            folders = change.scope(sides)
        by_path = {a["path"]: a for a in folders["artifacts"]}
        for artifact in measured["artifacts"]:
            if artifact["path"] == "agents/kept/helper.md":      # a rename with an edit: only git sees it as one
                continue
            with self.subTest(path=artifact["path"]):
                self.assertEqual(by_path[artifact["path"]], artifact)
        self.assertEqual(folders["repository"], measured["repository"])

    def test_one_commit_and_explicit_refs(self):
        self.change_the_branch()
        result = self.scope("--base", "work~1", "--head", "work")
        self.assertEqual([a["path"] for a in result["artifacts"]], ["agents/kept/helper.md"])
        self.assertIn("1 commit.", run("change", "scope", self.repo, "--base", "work~1", "--head", "work")[1])

    def test_uncommitted_work_is_not_read_and_the_output_says_so(self):
        self.change_the_branch()
        write(self.repo, {SKILL_PATH: skill("Not committed.")})
        result = self.scope("--base", "main")
        self.assertEqual(result["notes"], ["the working tree has uncommitted changes: they are not read, only commits are"])
        found = next(a for a in result["artifacts"] if a["path"] == SKILL_PATH)
        self.assertEqual(found["hunks"][0]["removed"]["lines"], ["Run the tests before tagging."])
        self.assertIn("Note: the working tree has uncommitted changes", run("change", "scope", self.repo, "--base", "main")[1])

    def test_what_cannot_be_read_is_refused(self):
        outside = os.path.join(self.tmp, "plain")
        os.makedirs(outside)
        git(self.repo, "checkout", "-q", "--orphan", "alone")
        commit(self.repo, "feat: no shared commit")
        for argv, said in (((self.repo, "--base", "nope"), "nope is not a commit of this repository"),
                           ((self.repo, "--base", "main", "--head", "nope"), "nope is not a commit"),
                           ((self.repo, "--base=--output=x"), "not a ref"),
                           ((self.repo, "--base", "main", "--head", "alone"), "share no commit"),
                           ((outside, "--base", "main"), "is not a git repository"),
                           ((os.path.join(self.tmp, "missing"),), "is not a directory")):
            with self.subTest(argv=argv):
                code, out, err = run("change", "scope", *argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(said, err)

    def test_a_commit_that_cannot_be_exported_is_refused(self):
        with self.assertRaisesRegex(ValueError, "git archive"):
            change.export(self.repo, "0" * 40, os.path.join(self.tmp, "x"))
        with mock.patch.object(subprocess, "run", side_effect=OSError("no git")):
            with self.assertRaisesRegex(ValueError, "no git"):
                change.export(self.repo, self.start, os.path.join(self.tmp, "y"))
        with mock.patch.object(change.progress, "_git", return_value=(1, "")):
            with self.assertRaisesRegex(ValueError, "git cannot list"):
                change.git_changes(self.repo, self.start, self.start)

    def test_a_review_reads_the_two_commits(self):
        self.change_the_branch()
        path = os.path.join(self.tmp, "review.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({**SENTENCES, "pieces": [
                {"piece": "The tests run before a tag", "answers": RULE,
                 "before": {"current": "skill", "evidence": f"{SKILL_PATH}:{FIRST}"},
                 "after": {"current": "ci_check", "evidence": f"{CI_PATH}:3"}},
                {"piece": "Ship", "answers": PROCEDURE, "before": {"current": "skill", "evidence": "commands/old.md:1"},
                 "after": {"current": "skill", "evidence": ["agents/kept/helper.md:17"]}}]}, fh)
        code, out, err = run("change", "review", path, self.repo, "--base", "main", "--format", "json")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual((result["overall"]["verdict"], [p["outcome"] for p in result["pieces"]], result["uncovered"]),
                         ("progresses", ["better", "same"], []))
        self.assertEqual(result["measured"]["mode"], "git")


class ExtractTests(unittest.TestCase):
    def archive(self) -> tarfile.TarFile:
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as tar:
            data = b"hello\n"
            info = tarfile.TarInfo("docs/a.md")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            for name, target in (("inside.md", "docs/a.md"), ("outside.md", "/etc/hostname")):
                link = tarfile.TarInfo(name)
                link.type, link.linkname = tarfile.SYMTYPE, target
                tar.addfile(link)
        raw.seek(0)
        return tarfile.open(fileobj=raw)

    def test_an_older_python_writes_files_and_no_link(self):
        with tempfile.TemporaryDirectory() as tmp, self.archive() as tar, warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)      # newer Pythons ask for the filter they have
            change._extract(tar, tmp, filtered=False)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "docs/a.md")))
            self.assertFalse(os.path.lexists(os.path.join(tmp, "inside.md")))
            self.assertFalse(os.path.lexists(os.path.join(tmp, "outside.md")))

    def test_a_link_that_leaves_the_folder_is_left_out(self):
        with tempfile.TemporaryDirectory() as tmp, self.archive() as tar:
            change._extract(tar, tmp)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "docs/a.md")))
            # a Python without the extraction filter writes no link at all, the inner one included
            self.assertEqual(os.path.islink(os.path.join(tmp, "inside.md")), hasattr(tarfile, "data_filter"))
            self.assertFalse(os.path.lexists(os.path.join(tmp, "outside.md")))


def piece(name: str, answers: dict, before: tuple | None, after: tuple | None) -> dict:
    """A piece of a review file; each side is (current, evidence) or None."""
    return {"piece": name, "answers": answers,
            **{side: {"current": given[0], "evidence": given[1]} if given else None
               for side, given in (("before", before), ("after", after))}}


LINE = f"{SKILL_PATH}:{FIRST}"


class ReviewVerdictTests(Folders):
    def one(self, item: dict) -> tuple[int, dict]:
        code, result, err = self.review([item])
        self.assertEqual(err, "")
        return code, result

    def test_better_a_rule_told_in_a_sentence_is_now_held_by_the_ci(self):
        self.sides({SKILL_PATH: skill("Run the tests before tagging.", "Tag.")}, {SKILL_PATH: skill("Tag."), CI_PATH: CI})
        code, result = self.one(piece("Tests before a tag", RULE, ("skill", LINE), ("ci_check", f"{CI_PATH}:3")))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (0, "progresses"))
        self.assertEqual((found["outcome"], found["concept"], found["destination"]["id"]),
                         ("better", "skippable_condition", "ci_check"))
        self.assertEqual((found["before"], found["after"]),
                         ({"current": "skill", "concept": "skippable_condition", "evidence": [LINE],
                           "program_unchanged": False, "unconfirmed": False},
                          {"current": "ci_check", "concept": None, "evidence": [f"{CI_PATH}:3"],
                           "program_unchanged": False, "unconfirmed": False}))
        self.assertEqual(found["notes"], [])
        self.assertEqual(found["decisions"], ["incident", "bypass_rule"])

    def test_better_when_the_sentence_stays_and_a_guard_is_added(self):
        self.sides({SKILL_PATH: skill("Run the tests before tagging.")},
                   {SKILL_PATH: skill("Run the tests before tagging."), CI_PATH: CI})
        code, result = self.one(piece("Tests before a tag", RULE, ("skill", LINE), ("ci_check", f"{CI_PATH}:1-3")))
        self.assertEqual((code, result["pieces"][0]["outcome"]), (0, "better"))

    def test_worse_a_rule_the_ci_held_is_now_only_a_sentence(self):
        self.sides({SKILL_PATH: skill("Tag."), CI_PATH: CI}, {SKILL_PATH: skill("Run the tests before tagging.", "Tag.")})
        code, result = self.one(piece("Tests before a tag", RULE, ("ci_check", f"{CI_PATH}:3"), ("skill", LINE)))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))
        self.assertEqual((found["outcome"], found["concept"]), ("worse", "skippable_condition"))

    def test_same_a_step_reworded_stays_in_its_place(self):
        self.sides({SKILL_PATH: skill("Tag the release.")}, {SKILL_PATH: skill("Tag the release with git.")})
        code, result = self.one(piece("Tag", PROCEDURE, ("skill", LINE), ("skill", LINE)))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (0, "no change of place"))
        self.assertEqual((found["outcome"], found["concept"]), ("same", None))

    def test_same_a_computation_left_to_the_model_on_both_sides(self):
        self.sides({SKILL_PATH: skill("Work out the next version.")}, {SKILL_PATH: skill("Compute the next version.")})
        code, result = self.one(piece("Next version", COMPUTE, ("skill", LINE), ("skill", LINE)))
        found = result["pieces"][0]
        self.assertEqual((code, found["outcome"], found["concept"]), (0, "same", "determinism"))

    def test_added_in_its_place(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.", "Then announce it.")})
        code, result = self.one(piece("Announce", PROCEDURE, None, ("skill", f"{SKILL_PATH}:{FIRST + 1}")))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (0, "no change of place"))
        self.assertEqual((found["outcome"], found["concept"], found["before"]), ("added_in_place", None, None))

    def test_added_out_of_place_a_rule_that_should_have_been_code(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.", "Never tag when a test fails.")})
        code, result = self.one(piece("No tag on red", RULE, None, ("skill", f"{SKILL_PATH}:{FIRST + 1}")))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))
        self.assertEqual((found["outcome"], found["concept"], found["destination"]["id"]),
                         ("added_out_of_place", "skippable_condition", "ci_check"))

    def test_added_out_of_place_a_computation_names_determinism(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.", "Count the files touched.")})
        _, result = self.one(piece("Count", COMPUTE, None, ("skill", f"{SKILL_PATH}:{FIRST + 1}")))
        self.assertEqual((result["pieces"][0]["outcome"], result["pieces"][0]["concept"]),
                         ("added_out_of_place", "determinism"))

    def test_lost_a_piece_removed_while_it_was_in_its_place(self):
        self.sides({SKILL_PATH: skill("Tag.", "Then announce it.")}, {SKILL_PATH: skill("Tag.")})
        code, result = self.one(piece("Announce", PROCEDURE, ("skill", f"{SKILL_PATH}:{FIRST + 1}"), None))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))
        self.assertEqual((found["outcome"], found["concept"], found["after"]), ("lost", None, None))

    def test_removed_dead_weight_is_progress(self):
        self.sides({SKILL_PATH: skill("Tag.", "The repository uses make.")}, {SKILL_PATH: skill("Tag.")})
        code, result = self.one(piece("Uses make", KNOWN, ("skill", f"{SKILL_PATH}:{FIRST + 1}"), None))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (0, "progresses"))
        self.assertEqual((found["outcome"], found["concept"]), ("removed", "dead_weight"))

    def test_waiting_an_answer_is_missing(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.", "Never tag when a test fails.")})
        code, result = self.one(piece("No tag on red", {"nature": "rule"}, None, ("skill", f"{SKILL_PATH}:{FIRST + 1}")))
        found = result["pieces"][0]
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual((found["outcome"], found["destination"], found["next"]["id"]), ("waiting", None, "incident"))

    def test_the_outcome_is_decided_from_the_concept_on_each_side(self):
        def side(concept: str | None, placed: bool = True) -> dict:
            return {"concept": concept, "row": {"status": "placed" if placed else "incomplete"}}
        for before, after, expected in (
                (side("determinism"), side(None), "better"), (side(None), side("weak_guard"), "worse"),
                (side(None), side(None), "same"), (side("determinism"), side("weak_guard"), "same"),
                (None, side(None), "added_in_place"), (None, side("determinism"), "added_out_of_place"),
                (side(None), None, "lost"), (side("dead_weight"), None, "removed"),
                (side(None, False), side(None, False), "waiting"), (None, side(None, False), "waiting")):
            with self.subTest(expected=expected):
                self.assertEqual(change._outcome(before, after), expected)


class OverallTests(unittest.TestCase):
    def verdict(self, *outcomes: str, uncovered: int = 0) -> str:
        return change.overall([{"outcome": o} for o in outcomes], [{}] * uncovered)

    def test_the_overall_line_follows_its_rule(self):
        for outcomes, expected in (
                (("better",), "progresses"), (("removed", "same", "added_in_place"), "progresses"),
                (("worse",), "regresses"), (("added_out_of_place",), "regresses"), (("lost", "same"), "regresses"),
                (("better", "worse"), "mixed"), (("removed", "lost"), "mixed"),
                (("same", "added_in_place"), "no change of place"), ((), "no change of place"),
                (("better", "waiting"), "not decided"), (("worse", "waiting"), "not decided")):
            with self.subTest(outcomes=outcomes):
                self.assertEqual(self.verdict(*outcomes), expected)
        self.assertEqual(self.verdict("better", uncovered=1), "not decided")

    def test_every_outcome_is_on_one_side_of_the_rule_and_the_rule_is_printed(self):
        self.assertEqual(set(change.OUTCOMES), set(change.OUTCOME_LABELS))
        self.assertFalse(set(change.PROGRESS) & set(change.REGRESS))
        for word in ("not decided", "progresses", "regresses", "mixed", "no change of place"):
            self.assertIn(word, change.OVERALL_RULE)


class ReviewCoverageTests(Folders):
    def two_changes(self) -> None:
        self.sides({SKILL_PATH: skill("Tag.", "Keep.", "Announce it.", "Old line.")},
                   {SKILL_PATH: skill("Tag now.", "Keep.", "Announce it loudly.")})

    def test_a_changed_block_no_piece_covers_is_listed_and_nothing_is_decided(self):
        self.two_changes()
        code, result, _ = self.review([piece("Tag", PROCEDURE, ("skill", LINE), ("skill", LINE))])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual(result["uncovered"], [{"path": SKILL_PATH, "before_path": SKILL_PATH, "change": "modified",
                                                "before": [FIRST + 2, FIRST + 3], "after": [FIRST + 2, FIRST + 2]}])

    def test_a_block_set_aside_with_its_reason_is_covered(self):
        self.two_changes()
        for entry in ({"evidence": f"{SKILL_PATH}:{FIRST + 2}", "why": "wording"},
                      {"evidence": f"{SKILL_PATH}:{FIRST + 3}", "side": "before", "why": " a blank line removed "}):
            with self.subTest(entry=entry):
                code, result, _ = self.review([piece("Tag", PROCEDURE, ("skill", LINE), ("skill", LINE))], [entry])
                self.assertEqual((code, result["overall"]["verdict"], result["uncovered"]), (0, "no change of place", []))
                found = result["untouched"][0]
                self.assertEqual((found["evidence"], found["side"], found["why"], found["reads_as_rule"]),
                                 (entry["evidence"], entry.get("side", "after"), entry["why"].strip(), False))
                self.assertTrue(found["line"])                      # the line set aside is quoted

    def test_no_piece_and_a_changed_artifact_is_not_decided(self):
        self.two_changes()
        code, result, _ = self.review([])
        self.assertEqual((code, result["overall"]["verdict"], len(result["uncovered"])), (3, "not decided", 2))

    def test_no_piece_and_no_artifact_is_no_change_of_place(self):
        self.sides({"src/a.py": "1\n"}, {"src/a.py": "2\n"})
        code, result, _ = self.review([], fmt="md")
        self.assertEqual(code, 0)
        self.assertIn("**Overall: no change of place** — no piece; no changed unit to cover.", result)
        self.assertIn("- no harness artifact changed", result)
        self.assertIn("No piece.", result)

    def test_code_does_not_have_to_be_covered_and_can_be_cited(self):
        self.sides({SKILL_PATH: skill("Compute the next version by hand.", "Run `scripts/next.py`."),
                    "scripts/next.py": "print(1)\n"},
                   {SKILL_PATH: skill("Run `scripts/next.py`."), "scripts/next.py": "print(1)\nprint(2)\n"})
        code, result, _ = self.review([piece("Next version", COMPUTE, ("skill", LINE), ("cli", "scripts/next.py:2"))])
        self.assertEqual((code, result["overall"]["verdict"], result["uncovered"]), (0, "progresses", []))
        self.assertEqual(result["pieces"][0]["concept"], "determinism")

    def test_a_renamed_artifact_is_cited_under_its_name_on_each_side(self):
        old = "commands/old.md"
        self.sides({old: "Ship it.\nNever on Friday.\n"}, {"commands/new.md": "Ship it.\n"})
        with change.open_sides(before=self.before, after=self.after) as sides:
            sides.changes[:] = [{"status": "renamed", "before": old, "after": "commands/new.md"}]
            sides.by_path = {"before": {old: sides.changes[0]}, "after": {"commands/new.md": sides.changes[0]}}
            data = {**SENTENCES, "pieces": [piece("No Friday", RULE, ("skill", f"{old}:2"), None)]}
            result = change.review_change(place.load_grid(), data, sides, change.scope(sides))
        self.assertEqual((result["pieces"][0]["outcome"], result["uncovered"]), ("removed_unheld", []))
        self.assertEqual(result["overall"]["verdict"], "regresses")
        self.assertIn("nothing in the change holds it there: the harness held it badly and now holds it not at all",
                      change.render_review_md(place.load_grid(), result))


class ReviewRefusalTests(Folders):
    def setUp(self):
        super().setUp()
        self.sides({SKILL_PATH: skill("Tag.", "Keep this line.", "Old line.")},
                   {SKILL_PATH: skill("Tag now.", "Keep this line.")})

    def refused(self, pieces: list, said: str, untouched: list | None = None) -> str:
        code, out, err = self.review(pieces, untouched)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(said, err)
        return err

    def test_an_evidence_that_is_not_where_it_says_is_refused_with_the_name_of_the_piece(self):
        for before, after, said in (
                (("skill", "skills/nope/SKILL.md:1"), ("skill", LINE), "skills/nope/SKILL.md is not a text file of the before side"),
                (("skill", LINE), ("skill", f"{SKILL_PATH}:9"), f"{SKILL_PATH} has 8 lines on the after side"),
                (("skill", f"{SKILL_PATH}:9-12"), ("skill", LINE), f"{SKILL_PATH} has 9 lines on the before side"),
                (("skill", f"{SKILL_PATH}:0"), ("skill", LINE), "has 9 lines"),
                (("skill", SKILL_PATH), ("skill", LINE), "expected path:line or path:line-end"),
                (("skill", "../outside.md:1"), ("skill", LINE), "is not a text file"),
                (("skill", LINE), ("skill", []), "after evidence missing"),
                (("skill", LINE), ("skill", [3]), "evidence is a text or a list of texts")):
            with self.subTest(said=said):
                err = self.refused([piece("Tag step", PROCEDURE, before, after)], said)
                self.assertIn("Tag step", err)

    def test_a_piece_the_change_does_not_touch_is_refused_and_sent_to_the_whole_review(self):
        kept = f"{SKILL_PATH}:{FIRST + 1}"
        err = self.refused([piece("Kept line", PROCEDURE, ("skill", kept), ("skill", kept))],
                           "no evidence sits on a line the change touches")
        self.assertIn("Kept line", err)
        self.assertIn("`harness place review` reads a whole artifact", err)

    def test_a_piece_badly_written_is_refused(self):
        for item, said in (
                (piece("Tag step", PROCEDURE, None, None), "Tag step: before and after are both null"),
                ({"piece": "Tag step", "answers": PROCEDURE, "before": "skill", "after": None}, "Tag step: before is null"),
                ({"piece": "Tag step", "answers": PROCEDURE, "before": {"evidence": LINE}}, "current says where"),
                (piece("Tag step", PROCEDURE, ("nowhere", LINE), None), "current=nowhere is not a destination"),
                (piece("Tag step", {"nature": "nope"}, ("skill", LINE), None), "invalid answer"),
                ({"piece": "Tag step", "before": {"current": "skill", "evidence": LINE}}, "Tag step: answers field missing"),
                ({"piece": " ", "answers": PROCEDURE}, "each piece has a piece field"),
                ("Tag step", "each piece has a piece field")):
            with self.subTest(said=said):
                self.refused([item], said)

    def test_an_untouched_entry_badly_written_is_refused(self):
        covered = [piece("Tag", PROCEDURE, ("skill", LINE), ("skill", LINE))]
        for entry, said in (({"evidence": LINE}, "each untouched entry has an evidence and a why"),
                            ("wording", "each untouched entry has an evidence and a why"),
                            ({"evidence": LINE, "why": "x", "side": "left"}, "side is before or after"),
                            ({"evidence": None, "why": "x"}, "expected path:line"),
                            ({"evidence": f"{SKILL_PATH}:{FIRST + 1}", "why": "x"}, "are not touched by the change on the after side")):
            with self.subTest(said=said):
                self.refused(covered, said, [entry])

    def test_a_review_file_that_cannot_be_read_is_refused(self):
        path = os.path.join(self.tmp, "bad.json")
        for text, said in (("{not json", "bad.json"), ("[]", "expected an object"),
                           (json.dumps({"start": "a", "goal": "b", "pieces": []}), "field purpose missing"),
                           (json.dumps({**SENTENCES, "goal": " ", "pieces": []}), "field goal missing"),
                           (json.dumps(SENTENCES), "field pieces missing"),
                           (json.dumps({**SENTENCES, "pieces": [], "untouched": {}}), "untouched is a list")):
            with self.subTest(said=said):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
                code, out, err = run("change", "review", path, "--before", self.before, "--after", self.after)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(said, err)
        code, _, err = run("change", "review", os.path.join(self.tmp, "missing.json"), "--before", self.before,
                           "--after", self.after)
        self.assertEqual(code, 2)
        self.assertIn("missing.json", err)


class ReviewOutputTests(Folders):
    def setUp(self):
        super().setUp()
        self.sides(
            {SKILL_PATH: skill("Run the tests before tagging.", "Tag.", "The repository uses make.", "Announce it.",
                               "Work out the version.", "Close the ticket."),
             "commands/ship.md": "Ship.\nCount the files.\n"},
            {SKILL_PATH: skill("Tag now.", "Never tag when a test fails.", "Compute the version.", "Close the ticket.",
                               "Pick a rule."),
             CI_PATH: CI, "commands/ship.md": "Ship.\n"})
        skill_line = lambda n: f"{SKILL_PATH}:{FIRST + n}"                                         # noqa: E731
        self.pieces = [
            piece("Tests before a tag", RULE, ("skill", skill_line(0)), ("ci_check", f"{CI_PATH}:3")),
            piece("Tag | the release", PROCEDURE, ("skill", skill_line(1)), ("skill", skill_line(0))),
            piece("Uses make", KNOWN, ("skill", skill_line(2)), None),
            piece("Announce", PROCEDURE, ("skill", skill_line(3)), None),
            piece("No tag on red", RULE, None, ("skill", skill_line(1))),
            piece("Version", COMPUTE, ("skill", skill_line(4)), ("skill", skill_line(2))),
            piece("Count the files", COMPUTE, ("agents_md", "commands/ship.md:2"), None),
            piece("Pick a rule", {"nature": "rule"}, None, ("skill", skill_line(4))),
        ]

    def test_the_json_output_has_the_declared_shape(self):
        code, result, err = self.review(self.pieces)
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(set(result), {"schema", "purpose", "start", "goal", "goal_source", "overall", "pieces",
                                       "coverage", "uncovered", "unreadable", "not_read", "untouched", "judged_note",
                                       "measured", "not_measured"})
        self.assertEqual(set(result["overall"]), {"verdict", "rule", "counts", "held_by_nothing"})
        self.assertEqual(result["overall"]["rule"], change.OVERALL_RULE)
        self.assertEqual(result["overall"]["counts"], {"better": 1, "worse": 0, "same": 2, "added_in_place": 0,
                                                       "added_out_of_place": 1, "lost": 1, "removed": 1,
                                                       "removed_unheld": 1, "waiting": 1})
        self.assertEqual(result["overall"]["held_by_nothing"], ["Count the files"])
        self.assertEqual(result["coverage"], {"units": 4, "by_pieces": 4, "set_aside": 0, "uncovered": 0})
        self.assertEqual((result["unreadable"], result["not_read"]), ([], []))
        for found in result["pieces"]:
            self.assertEqual(set(found), {"piece", "outcome", "concept", "destination", "next", "decisions", "before",
                                          "after", "notes"})
            for side in ("before", "after"):
                if found[side]:
                    self.assertEqual(set(found[side]), {"current", "concept", "evidence", "program_unchanged",
                                                        "unconfirmed"})
        self.assertEqual(result["measured"]["schema"], change.SCHEMA)
        self.assertEqual((result["purpose"], result["goal_source"]), (SENTENCES["purpose"], SENTENCES["goal_source"]))
        self.assertEqual(result["uncovered"], [])

    def test_the_markdown_has_its_three_sections_and_one_line_per_piece(self):
        code, told, _ = self.review(self.pieces, fmt="md")
        self.assertEqual(code, 3)
        sections = [line for line in told.splitlines() if line.startswith("## ")]
        self.assertEqual(sections, ["## Measured", "## Judged", "## Not measured"])
        for expected in (
                "What it is for: releases the package", "Starts from: the tests are asked for in a sentence",
                "Tries to reach: the tests are run by the CI (source: the pull request's title)",
                "**Overall: not decided** — 1 better, 2 same, 1 added, out of place, 1 lost, 1 removed, 1 removed, held "
                "by nothing, 1 waiting; 4 of 4 changed units covered by pieces, 0 set aside by the reviewer, 0 covered "
                "by nothing. Removed and held by nothing: Count the files.",
                f"Rule of the overall line: {change.OVERALL_RULE}",
                f"- `{SKILL_PATH}` — skill, modified: lines: 12 → 11",
                change.JUDGED_NOTE,
                "1. **added, out of place** — No tag on red",
                '   New: a condition that can be skipped; the reviewer places it in "skill", the grid puts it in '
                '"blocking CI check".',
                "   Something the result must respect is written as a sentence.",
                "2. **lost** — Announce",
                '   Removed while it was in its place; the reviewer placed it in "skill". Nothing in the change holds '
                "it now",
                "3. **removed, held by nothing** — Count the files",
                '   Removed while it was out of place: a determinism problem; the reviewer placed it in "a line in '
                'AGENTS.md". The grid put it in "tested CLI subcommand", and nothing in the change holds it there: the '
                "harness held it badly and now holds it not at all, which counts as a regression. If the rule no "
                'longer matters, the reviewer\'s answers send it to "nothing": it then reads as dead weight removed, '
                "which is progress.",
                "4. **waiting** — Pick a rule",
                "   An answer is missing: If the result does not respect it, what does it cost?",
                f"5. **better** — Tests before a tag (before {SKILL_PATH}:{FIRST}, after {CI_PATH}:3)",
                '   Before: a condition that can be skipped; the reviewer places it in "skill". After: the reviewer '
                'places it in "blocking CI check", where the grid puts it.',
                "6. **removed** — Uses make",
                '   Removed; it was dead weight; the reviewer placed it in "skill".',
                "7. **same** — Tag \\| the release",
                '   In its place on both sides; the reviewer places it in "skill".',
                "8. **same** — Version",
                '   Out of place on both sides. Before: a determinism problem; the reviewer places it in "skill". '
                'After: a determinism problem; the reviewer places it in "skill". The grid puts it in "tested CLI '
                'subcommand".',
                "the author's decision, not a fact read in the repository (what it costs, who must not go around it): "
                "piece 1, 5.",
                "only a blind run says it, the owner starts it",
                "whether the cut into pieces and the answers are right"):
            with self.subTest(expected=expected):
                self.assertIn(expected, told)
        self.assertLess(told.index("## Measured"), told.index("## Judged"))
        self.assertLess(told.index("8. **same**"), told.index("Rule of the overall line:"))
        self.assertNotIn("held by", told.replace("held by nothing", ""))

    def test_a_worse_piece_says_where_it_was_and_the_goal_without_a_source_says_so(self):
        self.sides({CI_PATH: CI + "    also: make lint\n"}, {CI_PATH: CI})
        worse = piece("Lint", RULE, ("ci_check", f"{CI_PATH}:4"), ("skill", f"{SKILL_PATH}:{FIRST + 1}"))
        code, told, _ = self.review(self.pieces[:5] + [worse] + self.pieces[5:7], fmt="md", goal_source=None,
                                    untouched=[{"evidence": f"{SKILL_PATH}:{FIRST + 4}", "why": "a draft line"}])
        self.assertEqual(code, 3)
        self.assertIn("**Overall: mixed** — ", told)
        self.assertIn("(source not given)", told)
        self.assertIn('   Before: in its place; the reviewer places it in "blocking CI check". After: a condition that '
                      'can be skipped; the reviewer places it in "skill", the grid puts it in "blocking CI check".', told)
        self.assertLess(told.index("**worse** — Lint"), told.index("**better** — Tests before a tag"))
        self.assertIn("1 set aside by the reviewer", told)
        self.assertIn("### Set aside by the reviewer", told)
        self.assertIn(f"- after {SKILL_PATH}:{FIRST + 4}: a draft line", told)

    def test_the_uncovered_lines_are_listed_in_the_markdown(self):
        code, told, _ = self.review(self.pieces[:3], fmt="md")
        self.assertEqual(code, 3)
        self.assertIn("; 2 of 4 changed units covered by pieces, 0 set aside by the reviewer, 2 covered by nothing.", told)
        self.assertIn("### Changed lines no piece covers", told)
        self.assertIn(f"- `{SKILL_PATH}`: added, after :{FIRST + 4}", told)
        self.assertIn("- `commands/ship.md`: removed, before :2", told)

    def test_the_same_file_gives_the_same_output_twice(self):
        self.assertEqual(self.review(self.pieces), self.review(self.pieces))

    def test_the_module_runs_alone(self):
        path = self.review_file(self.pieces[:1])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = change.main(["review", path, "--before", self.before, "--after", self.after, "--format", "json"])
        self.assertEqual((code, json.loads(out.getvalue())["overall"]["verdict"]), (3, "not decided"))


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RULES_SKILL = ("---\nname: x\ndescription: Does x.\n---\n# X\n\nA first step.\n\n## Rules\n\n"
               "- Never do one, always check it.\n- Never do two, always check it.\n\n"
               "- Never do three, always check it.\n")


class UnitTests(unittest.TestCase):
    """What a review has to cover: a changed block cut into its paragraphs."""

    def spans(self, before: str | None, after: str | None, headings: bool = True) -> list[tuple]:
        found = change.units(change.hunks(before, after), before, after, headings)
        return [(u["change"], u["before"], u["after"]) for u in found]

    def test_an_added_file_is_cut_at_blank_lines_and_headings(self):
        self.assertEqual(self.spans(None, RULES_SKILL), [
            ("added", None, [1, 4]), ("added", None, [5, 7]), ("added", None, [9, 11]), ("added", None, [12, 12]),
            ("added", None, [14, 14])])
        self.assertEqual(self.spans(None, RULES_SKILL, headings=False), [
            ("added", None, [1, 5]), ("added", None, [7, 7]), ("added", None, [9, 9]), ("added", None, [11, 12]),
            ("added", None, [14, 14])])
        self.assertEqual(self.spans(RULES_SKILL, None)[0], ("removed", [1, 4], None))

    def test_a_heading_holds_on_to_its_first_paragraph_and_headings_follow_each_other(self):
        self.assertEqual(self.spans("", "# A\n\n## B\n\ntext\nmore\n\nlast\n## C\n"),
                         [("added", None, [1, 6]), ("added", None, [8, 8]), ("added", None, [9, 9])])

    def test_a_comment_is_not_a_heading_outside_prose(self):
        self.assertEqual(self.spans("", "# one\nrun\n# two\nrun\n", headings=False), [("added", None, [1, 4])])
        self.assertEqual(len(self.spans("", "# one\nrun\n# two\nrun\n")), 2)

    def test_a_replaced_block_pairs_its_paragraphs_and_the_excess_stands_alone(self):
        before = "keep\none\n\ntwo\n\nthree\nend\n"
        self.assertEqual(self.spans(before, "keep\nONE\nend\n"), [
            ("modified", [2, 2], [2, 2]), ("removed", [4, 4], None), ("removed", [6, 6], None)])
        self.assertEqual(self.spans("keep\nONE\nend\n", before), [
            ("modified", [2, 2], [2, 2]), ("added", None, [4, 4]), ("added", None, [6, 6])])

    def test_a_block_of_blank_lines_holds_no_unit(self):
        self.assertEqual(self.spans("a\nb\n", "a\n\n\nb\n"), [])

    def test_lines_are_cut_at_the_line_feed_only(self):
        self.assertEqual(change.lines_of("a\r\nb \x0c c\x85d\n"), ["a\r", "b \x0c c\x85d"])
        self.assertEqual(change.lines_of("a\n\nb"), ["a", "", "b"])
        self.assertEqual((change.lines_of(""), change.lines_of(None)), ([], []))
        found = change.hunks("#!/bin/sh\nexit 0\n", "#!/bin/sh\r\nexit 0\n")
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in found], [("modified", [1, 1], [1, 1])])


class CoverageFixTests(Folders):
    """Findings on what counts as covered: the unit, not the block; an entry sets one unit aside."""

    def test_one_citation_does_not_cover_a_whole_added_skill(self):
        self.sides({}, {"skills/x/SKILL.md": RULES_SKILL})
        code, result, _ = self.review([piece("X", PROCEDURE, None, ("skill", "skills/x/SKILL.md:7"))])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual(result["coverage"], {"units": 5, "by_pieces": 1, "set_aside": 0, "uncovered": 4})
        self.assertEqual([(u["change"], u["after"]) for u in result["uncovered"]],
                         [("added", [1, 4]), ("added", [9, 11]), ("added", [12, 12]), ("added", [14, 14])])

    def test_each_unit_is_covered_by_a_piece_or_set_aside_and_the_overall_line_counts_both(self):
        self.sides({}, {"skills/x/SKILL.md": RULES_SKILL})
        pieces = [piece("X", PROCEDURE, None, ("skill", "skills/x/SKILL.md:7")),
                  piece("Never one or two", RULE, None, ("skill", "skills/x/SKILL.md:11-12"))]
        aside = [{"evidence": "skills/x/SKILL.md:1-4", "why": "the front matter"},
                 {"evidence": "skills/x/SKILL.md:14", "why": "a draft"}]
        code, result, _ = self.review(pieces, aside)
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))
        self.assertEqual(result["coverage"], {"units": 5, "by_pieces": 3, "set_aside": 2, "uncovered": 0})
        told = self.review(pieces, aside, fmt="md")[1]
        self.assertIn("; 3 of 5 changed units covered by pieces, 2 set aside by the reviewer, 0 covered by nothing.", told)

    def test_an_untouched_range_that_leaves_its_unit_is_refused_with_its_name(self):
        self.sides({}, {"skills/x/SKILL.md": RULES_SKILL})
        for evidence in ("skills/x/SKILL.md:1-14", "skills/x/SKILL.md:4-5", "skills/x/SKILL.md:12-13"):
            with self.subTest(evidence=evidence):
                code, out, err = self.review([], [{"evidence": evidence, "why": "all of it"}])
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"untouched {evidence}: the range leaves its changed unit", err)
                self.assertIn("one entry, with its reason, sets one unit aside", err)
        code, out, err = self.review([], [{"evidence": "skills/x/SKILL.md:8", "why": "blank"}])
        self.assertEqual(code, 2)
        self.assertIn("a changed blank line needs no entry", err)

    def test_everything_set_aside_is_said_in_the_overall_line(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag now.")})
        code, told, _ = self.review([], [{"evidence": LINE, "why": "w"}], fmt="md")
        self.assertEqual(code, 0)
        self.assertIn("**Overall: no change of place** — no piece; 0 of 1 changed unit covered by pieces, 1 set aside "
                      "by the reviewer, 0 covered by nothing.", told)

    def test_an_artifact_that_is_not_text_keeps_the_review_undecided_and_is_named(self):
        latin = "---\nname: demo\ndescription: caf\xe9\n---\n# Demo\n\nTag.\n".encode("latin-1")
        self.sides({SKILL_PATH: latin}, {SKILL_PATH: latin + b"Never tag on red.\nNever tag at night.\n"})
        code, result, _ = self.review([])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual((result["unreadable"], result["uncovered"]),
                         ([{"path": SKILL_PATH, "sides": ["before", "after"]}], []))
        told = self.review([], fmt="md")[1]
        self.assertIn(f"Not read as text, so not judged: `{SKILL_PATH}` (before and after side).", told)
        self.assertIn("### Not read as text", told)
        self.assertEqual(change.overall([], [], [{"path": "x", "sides": ["after"]}]), "not decided")

    def test_a_binary_file_among_the_code_does_not_stop_the_review(self):
        self.sides({SKILL_PATH: skill("Run `scripts/next.py`."), "scripts/next.py": "print(1)\n"},
                   {SKILL_PATH: skill("Run `scripts/next.py`."), "scripts/next.py": b"\xff\xfe"})
        code, result, _ = self.review([])
        self.assertEqual((code, result["unreadable"]), (0, []))
        code, told, _ = run("change", "scope", "--before", self.before, "--after", self.after)
        self.assertIn("- `scripts/next.py` (code, modified), 1 changed block, lines 1 → —, not read as text on the "
                      "after side", told)


class HolderFixTests(Folders):
    """A `current` is compared with where its evidence sits; a removal is progress only as dead weight."""

    def setUp(self):
        super().setUp()
        self.sides({"AGENTS.md": "# Demo\n", CI_PATH: CI, "scripts/next.py": "print(1)\n"},
                   {"AGENTS.md": "# Demo\n\n- The tests pass before a merge.\n", CI_PATH: CI + "    also: make lint\n",
                    "scripts/next.py": "print(2)\n", SKILL_PATH: skill("Run `scripts/next.py`.")})
        self.aside = [{"evidence": f"{CI_PATH}:4", "why": "a lint step"}, {"evidence": f"{SKILL_PATH}:1-4", "why": "new"},
                      {"evidence": f"{SKILL_PATH}:{FIRST}", "why": "new"}]

    def test_a_program_whose_every_evidence_is_a_sentence_is_refused(self):
        self.assertIn("ci_check", change.PROGRAM_HOLDERS)
        self.assertFalse(set(change.PROGRAM_HOLDERS) & set(place.TEXT_HOLDERS))
        for current in ("ci_check", "hook_check", "cli", "permission", "workflow"):
            with self.subTest(current=current):
                code, out, err = self.review([piece("Tests pass", RULE, None, (current, "AGENTS.md:3"))], self.aside)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"Tests pass: after current={current} (", err)
                self.assertIn("every evidence given for it sits in a text an agent reads (AGENTS.md:3)", err)

    def test_the_same_sentence_named_as_a_sentence_is_a_rule_added_out_of_place(self):
        code, result, _ = self.review([piece("Tests pass", RULE, None, ("agents_md", "AGENTS.md:3"))], self.aside)
        self.assertEqual((code, result["pieces"][0]["outcome"]), (3, "added_out_of_place"))

    def test_a_program_with_one_evidence_in_a_program_is_accepted(self):
        for evidence in ([f"{CI_PATH}:4"], ["AGENTS.md:3", f"{CI_PATH}:4"], ["AGENTS.md:3", "scripts/next.py:1"]):
            with self.subTest(evidence=evidence):
                code, result, err = self.review([piece("Tests pass", RULE, None, ("ci_check", evidence))], self.aside)
                self.assertEqual((code in (0, 3), err, result["pieces"][0]["outcome"]), (True, "", "added_in_place"))

    def test_a_text_whose_every_evidence_is_a_program_is_refused(self):
        for current, evidence in (("skill", f"{CI_PATH}:4"), ("agents_md", "scripts/next.py:1"), ("judge", f"{CI_PATH}:4")):
            with self.subTest(current=current):
                code, out, err = self.review([piece("Lint", RULE, None, (current, evidence))], self.aside)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"Lint: after current={current} (", err)
                self.assertIn("every evidence given for it sits in code, a hook, a workflow or a setting", err)

    def test_where_an_evidence_sits_is_read_from_its_kind_and_its_name(self):
        for kind, path, family in (("skills", SKILL_PATH, "text"), ("instructions", ".cursorrules", "text"),
                                   (None, "docs/guide.md", "text"), ("hooks", ".claude/hooks/stop.sh", "program"),
                                   ("workflows", CI_PATH, "program"), ("settings", ".claude/settings.json", "program"),
                                   (None, "src/app.py", "program"), ("guardrails", ".github/CODEOWNERS", "program"),
                                   ("gates", "docs/agents/gates.json", None), (None, "data.json", None)):
            with self.subTest(path=path):
                self.assertEqual(change.evidence_family(kind, path), family)

    def test_an_invalid_answer_is_refused_with_the_name_of_the_piece(self):
        for answers, said in (({"nature": "banana"}, "Tests pass: nature=banana: invalid answer"),
                              ({"nature": "rule", "forget": "yes"}, "Tests pass: ")):
            with self.subTest(answers=answers):
                code, out, err = self.review([piece("Tests pass", answers, None, ("agents_md", "AGENTS.md:3"))])
                self.assertEqual((code, out), (2, ""))
                self.assertIn(said, err)
                self.assertEqual(err.count("Tests pass:"), 1)

    def test_an_evidence_path_is_read_as_git_writes_it(self):
        for evidence in ("./AGENTS.md:3", "docs/../AGENTS.md:3", ".//AGENTS.md:3"):
            with self.subTest(evidence=evidence):
                code, result, err = self.review([piece("Tests pass", RULE, None, ("agents_md", evidence))], self.aside)
                self.assertEqual((code, err, result["uncovered"]), (3, "", []))
                self.assertEqual(result["pieces"][0]["after"]["evidence"], [evidence])
        code, result, err = self.review([piece("Tests pass", RULE, None, ("agents_md", "AGENTS.md:3"))],
                                        [{"evidence": f"skills//demo/./SKILL.md:{FIRST}", "why": "new"}] + self.aside[:2])
        self.assertEqual((err, result["uncovered"]), ("", []))


class RemovedFixTests(Folders):
    def test_a_rule_removed_while_out_of_place_is_not_progress_and_is_named(self):
        self.sides({"agents/helper.md": "---\nname: helper\n---\nNever push to main.\n"}, {"README.md": "x\n"})
        item = piece("No push to main", RULE, ("subagent", "agents/helper.md:4"), None)
        code, result, _ = self.review([item], [{"evidence": "agents/helper.md:1-3", "side": "before", "why": "gone"}])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))
        self.assertEqual((result["pieces"][0]["outcome"], result["pieces"][0]["concept"]),
                         ("removed_unheld", "skippable_condition"))
        self.assertEqual(result["overall"]["held_by_nothing"], ["No push to main"])
        told = self.review([item], [{"evidence": "agents/helper.md:1-3", "side": "before", "why": "gone"}], fmt="md")[1]
        self.assertIn("1 removed, held by nothing; ", told)
        self.assertIn("Removed and held by nothing: No push to main.", told)
        self.assertIn('The grid put it in "blocking CI check", and nothing in the change holds it there: the harness '
                      "held it badly and now holds it not at all, which counts as a regression.", told)
        self.assertIn("**Overall: regresses**", told)

    def test_the_same_removal_reads_as_dead_weight_when_the_answers_send_the_piece_to_nothing(self):
        self.sides({"agents/helper.md": "---\nname: helper\n---\nNever push to main.\n"}, {"README.md": "x\n"})
        item = piece("No push to main", KNOWN, ("subagent", "agents/helper.md:4"), None)
        code, result, _ = self.review([item], [{"evidence": "agents/helper.md:1-3", "side": "before", "why": "gone"}])
        self.assertEqual((code, result["overall"]["verdict"], result["pieces"][0]["outcome"]), (0, "progresses", "removed"))
        self.assertEqual(result["pieces"][0]["destination"]["id"], "nothing")

    def test_removed_and_held_by_nothing_is_on_neither_side_of_the_rule(self):
        """The second review moved it: it now counts on the side that regresses (the name of the test is kept)."""
        self.assertIn("removed_unheld", change.REGRESS)
        self.assertNotIn("removed_unheld", change.PROGRESS)
        self.assertEqual(set(change.TOLD_ORDER), set(change.OUTCOMES))
        self.assertLess(change.TOLD_ORDER.index("removed_unheld"), change.TOLD_ORDER.index("waiting"))
        for outcomes, expected in ((("removed_unheld",), "regresses"), (("removed_unheld", "better"), "mixed"),
                                   (("removed_unheld", "removed"), "mixed"),
                                   (("removed_unheld", "lost"), "regresses"), (("removed_unheld", "waiting"), "not decided")):
            with self.subTest(outcomes=outcomes):
                self.assertEqual(change.overall([{"outcome": o} for o in outcomes], []), expected)
        side = lambda concept: {"concept": concept, "row": {"status": "placed"}}                    # noqa: E731
        self.assertEqual(change._outcome(side("determinism"), None), "removed_unheld")
        self.assertEqual(change._outcome(side("dead_weight"), None), "removed")
        for words in ("removed as dead weight", "removed, held by nothing", "cannot be read as text", "set aside",
                      "that is not code or a guardrail", "lost or removed and held by nothing; regresses: at least one "
                      "of those four", "the harness held it badly and now holds it not at all",
                      'send it to "nothing"'):
            self.assertIn(words, change.OVERALL_RULE)


class RecognitionFixTests(Folders):
    """What `scope` recognises beyond what `harness review` lists."""

    def kind(self, path: str, guards: tuple = ()) -> str | None:
        return change.artifact_kind(path, set(), set(), set(), set(guards))

    def test_the_harness_configuration_the_guardrail_files_and_what_a_rule_names(self):
        self.assertEqual(self.kind(".harness/config.json"), "harness")
        self.assertIsNone(self.kind(".harness/state.json"))
        for path in (".github/CODEOWNERS", ".eslintrc.json", ".editorconfig", "ruff.toml"):
            with self.subTest(path=path):
                self.assertEqual(self.kind(path), "guardrails")
        guards = ("scripts/ci/verify.sh", "cli/tests/test_own_rules.py", "ci.sh", "checks/")
        for path, kind in (("scripts/ci/verify.sh", "guardrails"), ("cli/tests/test_own_rules.py", "guardrails"),
                           ("tools/ci.sh", "guardrails"), ("checks/lint/run.txt", "guardrails"),
                           ("cli/tests/test_other.py", None), ("scripts/ci/other.sh", None),
                           ("fixtures/checks/run.txt", None)):
            with self.subTest(path=path):
                self.assertEqual(self.kind(path, guards), kind)
        self.assertIsNone(self.kind("scripts/ci/verify.sh"))
        self.assertTrue(set(change.KIND_NAMES) >= set(change.UNCOVERED_KINDS) | {"harness"})
        self.assertEqual(set(change.SHORT_KINDS), set(change.UNCOVERED_KINDS))

    def test_a_folder_scope_reads_the_guardrails_and_the_scripts_a_workflow_or_a_hook_calls(self):
        agents = "# Demo\n\n## Rules\n- Tests pass. Enforced by: `scripts/ci/verify.sh` and `cli/tests/test_rules.py`\n"
        workflow = "jobs:\n  test:\n    run: sh ./tools/build.sh && python3 tools/lib/report.py\n"
        hooks = '{"hooks": {"Stop": [{"command": "\\"${CLAUDE_PLUGIN_ROOT}/hooks/guard.py\\" --strict"}]}}\n'
        files = {"AGENTS.md": agents, CI_PATH: workflow, "plugins/p/hooks/hooks.json": hooks,
                 "plugins/p/hooks/guard.py": "1\n", "plugins/p/hooks/helper.py": "1\n", "scripts/ci/verify.sh": "1\n",
                 "cli/tests/test_rules.py": "1\n", "cli/tests/test_other.py": "1\n", "tools/build.sh": "1\n",
                 "tools/lib/report.py": "1\n", ".github/CODEOWNERS": "* @a\n", ".harness/config.json": "{}\n",
                 "src/app.py": "1\n"}
        self.sides(files, {path: text.replace("1\n", "2\n").replace("@a", "@b").replace("{}", '{"target": 3}')
                           if path not in ("AGENTS.md", CI_PATH, "plugins/p/hooks/hooks.json") else text
                           for path, text in files.items()})
        result = self.scope()
        self.assertEqual({a["path"]: a["kind"] for a in result["artifacts"]}, {
            "plugins/p/hooks/guard.py": "code", "plugins/p/hooks/helper.py": "code", "tools/build.sh": "code",
            "tools/lib/report.py": "code", "scripts/ci/verify.sh": "guardrails", "cli/tests/test_rules.py": "guardrails",
            ".github/CODEOWNERS": "guardrails", ".harness/config.json": "harness"})
        self.assertEqual(result["other"], [{"path": "cli/tests/test_other.py", "status": "modified"},
                                           {"path": "src/app.py", "status": "modified"}])
        told = change.render_scope_md(result)
        for expected in ("## Harness artifacts changed (1)", "### `.harness/config.json` — harness configuration, modified",
                         "## Code and guardrails (7)", "- `scripts/ci/verify.sh` (guardrail, modified), 1 changed block",
                         "- `tools/build.sh` (code, modified), 1 changed block",
                         "## Other changed files: not recognised as harness artifacts (2)", "A code review reads them."):
            with self.subTest(expected=expected):
                self.assertIn(expected, told)
        self.assertNotIn("Not harness artifacts", told)
        code, result, _ = self.review([])
        self.assertEqual((code, [u["path"] for u in result["uncovered"]]), (3, [".harness/config.json"]))
        self.assertIn("- code and guardrails, changed: ", self.review([], fmt="md")[1])

    def test_a_hook_a_skill_declares_in_its_frontmatter_calls_its_script(self):
        skill = ("---\nname: s\ndescription: d\nhooks:\n  PreToolUse:\n    - matcher: \"Bash\"\n      hooks:\n"
                 "        - type: command\n          command: 'python3 \"${CLAUDE_PLUGIN_ROOT}/cli/guard_hook.py\"'\n---\n"
                 "Mentions `notes/plan.py` in its body.\n")
        files = {"plugins/p/skills/s/SKILL.md": skill, "plugins/p/cli/guard_hook.py": "1\n", "src/app.py": "1\n"}
        self.sides(files, {path: text.replace("1\n", "2\n") for path, text in files.items()})
        result = self.scope()
        self.assertEqual({a["path"]: a["kind"] for a in result["artifacts"]}, {"plugins/p/cli/guard_hook.py": "code"})
        self.assertEqual(result["other"], [{"path": "src/app.py", "status": "modified"}])

    def test_a_script_token_loses_its_leading_variable(self):
        self.assertEqual(change._script_tokens('run: "$CLAUDE_PROJECT_DIR/.claude/hooks/stop.sh" && ./a/b.py; a/b.py; x.txt'),
                         [".claude/hooks/stop.sh", "a/b.py"])

    def test_the_settings_names_and_the_skipped_folders_are_those_of_the_inventory(self):
        for name in ("SETTINGS_NAMES", "HOME_LEAVE", "WALK_SKIP", "_left_out"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(change, name))
        review = change.review
        self.assertEqual(review.left_dirs("skills"), review.HOME_LEAVE)
        self.assertEqual(review.left_dirs("src"), review.SKIP_DIRS)
        files = {"skills/demo/SKILL.md": skill("Tag."), "skills/demo/build/SKILL.md": skill("Tag."),
                 "build/skills/x/SKILL.md": skill("Tag."), "skills/node_modules/x/SKILL.md": skill("Tag."),
                 "fixtures/repos/x/AGENTS.md": "# x\n", ".claude/settings.json": '{"hooks": {"Stop": []}}\n',
                 "vendor/.claude/settings.local.json": '{"hooks": {"Stop": []}}\n'}
        write(self.after, files)
        listed = {e["path"] for entries in review.inventory(self.after)["kinds"].values() for e in entries}
        for path in files:
            with self.subTest(path=path):
                self.assertEqual(review.left_out(path), path not in listed)
                self.assertEqual(self.kind(path) is None, path not in listed)
        self.assertEqual(self.kind(".claude/settings.local.json"), "settings")


class RuleCountFixTests(Folders):
    def test_a_bullet_added_outside_the_rule_sections_is_counted_on_its_own_line(self):
        start = "# Demo\n\n## Rules\n- Tests pass. Enforced by: `ci.sh`\n\n## Working process\n- Ask at the end.\n"
        self.sides({"AGENTS.md": start, "ci.sh": "exit 0\n"},
                   {"AGENTS.md": start + "- A review ends with a status. (unverified) [2026-12]\n"
                                         "- It is posted by `post.sh`. Enforced by: `ci.sh`\n", "ci.sh": "exit 0\n"})
        found = self.artifact(self.scope(), "AGENTS.md")
        self.assertEqual((found["before"]["rules"]["total"], found["after"]["rules"]["total"]), (1, 2))
        self.assertEqual(found["bullets_elsewhere"], [8])
        told = "\n".join(change.measured_lines(found))
        self.assertIn("rules, counted as bullets under Rules or Forbidden or naming a guardrail: 1 → 2", told)
        self.assertIn("bullets added or rewritten outside those sections, not counted as rules: 1 (line 8)", told)
        self.assertEqual(change.bullets_elsewhere(None, []), [])

    def test_a_skill_has_no_such_line(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.", "- Never tag on red.")})
        self.assertIsNone(self.artifact(self.scope(), SKILL_PATH)["bullets_elsewhere"])

    def test_not_measured_says_what_is_true_of_the_run(self):
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag now.")})
        folders = self.scope()["not_measured"]
        self.assertNotIn(change.UNCOMMITTED, folders)
        self.assertIn(change.UNCOMMITTED, change.scope_not_measured("git"))
        self.assertEqual(len(folders) + 1, len(change.SCOPE_NOT_MEASURED))
        told = "\n".join(folders)
        self.assertIn("only that the path exists, and only in the root instruction files", told)
        self.assertIn("only the bullets under those headings or naming a guardrail are counted", told)
        self.assertIn("is not judged", told)
        code, result, _ = self.review([piece("Tag", PROCEDURE, ("skill", LINE), ("skill", LINE))])
        self.assertNotIn(change.UNCOMMITTED, result["not_measured"])
        self.assertIn("one evidence on any of its lines covers it", "\n".join(result["not_measured"]))

    def test_a_call_with_no_subcommand_word_is_not_judged(self):
        calls = ('Run `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" <command>`, `python3 cli/harness.py --help` '
                 "or `python3 cli/harness.py Review`.")
        self.assertEqual({words for _, _, words in change.cli_calls(calls)}, {()})
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill(calls)})
        found = self.artifact(self.scope(), SKILL_PATH)
        self.assertEqual(found["after"]["cli_calls"], [{"call": "harness.py", "resolves": None}])
        self.assertNotIn("does not know", "\n".join(change.measured_lines(found)))


class FolderFixTests(Folders):
    def test_a_link_that_leads_nowhere_does_not_stop_the_comparison(self):
        os.symlink("/nonexistent/x", os.path.join(self.before, "link"))
        os.symlink("/nonexistent/x", os.path.join(self.before, "CLAUDE.md"))
        os.symlink("/nonexistent/x", os.path.join(self.after, "CLAUDE.md"))
        os.symlink("/nonexistent/x", os.path.join(self.before, "now-a-file.txt"))
        write(self.after, {"new.txt": "new\n", "now-a-file.txt": "a file\n"})
        code, out, err = run("change", "scope", "--before", self.before, "--after", self.after, "--format", "json")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual((result["artifacts"], result["other"]),
                         ([], [{"path": "link", "status": "removed"}, {"path": "new.txt", "status": "added"},
                               {"path": "now-a-file.txt", "status": "modified"}]))

    def test_a_file_that_cannot_be_read_is_refused_not_a_crash(self):
        with mock.patch.object(change, "scope", side_effect=PermissionError(13, "Permission denied", "x")):
            code, out, err = run("change", "scope", "--before", self.before, "--after", self.after)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("change: ", err)
        self.assertIn("Permission denied", err)

    def test_two_folders_are_given_without_a_repository_or_refs(self):
        for argv in (("--base", "zzz"), ("--head", "yyy"), ("/nonexistent",), (self.tmp,)):
            with self.subTest(argv=argv):
                code, out, err = run("change", "scope", *argv, "--before", self.before, "--after", self.after)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--base and --head would not be read", err)
        code, _, err = run("change", "scope", "--before", "", "--after", "")
        self.assertEqual(code, 2)
        self.assertIn("is not a directory", err)

    def test_a_line_whose_ending_changed_is_a_changed_line_and_a_form_feed_cuts_nothing(self):
        hook = ".claude/hooks/stop.sh"
        self.sides({hook: "#!/bin/sh\nexit 0\nlast\n"}, {hook: b"#!/bin/sh\r\nexit 0\nlast \x0c now\n"})
        found = self.artifact(self.scope(), hook)
        self.assertEqual((found["before"]["lines"], found["after"]["lines"]), (3, 3))
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in found["hunks"]],
                         [("modified", [1, 1], [1, 1]), ("modified", [3, 3], [3, 3])])
        told = run("change", "scope", "--before", self.before, "--after", self.after)[1]
        self.assertIn("- modified, before :1 → after :1 (line endings only) | #!/bin/sh", told)
        self.assertIn("- modified, before :3 → after :3 | last now", told)
        code, _, err = self.review([piece("Stop", RULE, None, ("hook_check", f"{hook}:4"))])
        self.assertEqual(code, 2)
        self.assertIn(f"{hook} has 3 lines on the after side", err)


class GitFixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        write(self.repo, {SKILL_PATH: skill("Tag the release."), "notes/plain.txt": "A note.\n",
                          "sub/skills/in/SKILL.md": skill("Ship."), ".gitattributes": "skills/** export-ignore\n"})
        commit(self.repo, "feat: start")
        git(self.repo, "checkout", "-q", "-b", "work")

    def review(self, repo: str, pieces: list) -> tuple[int, dict]:
        path = os.path.join(self.tmp, "review.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({**SENTENCES, "pieces": pieces}, fh)
        code, out, err = run("change", "review", path, repo, "--base", "main", "--format", "json")
        self.assertEqual(err, "")
        return code, json.loads(out)

    def scope(self, repo: str) -> dict:
        code, out, err = run("change", "scope", repo, "--base", "main", "--format", "json")
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def test_an_artifact_renamed_to_a_path_that_is_not_one_is_an_artifact_removed(self):
        os.makedirs(os.path.join(self.repo, "notes"), exist_ok=True)
        git(self.repo, "mv", SKILL_PATH, "notes/demo.txt")
        commit(self.repo, "docs: the skill becomes a note")
        result = self.scope(self.repo)
        self.assertEqual([(a["path"], a["kind"], a["status"], a["moved"], a["after"]) for a in result["artifacts"]],
                         [(SKILL_PATH, "skills", "removed", "notes/demo.txt", None)])
        self.assertEqual(result["other"], [{"path": "notes/demo.txt", "status": "renamed"}])
        self.assertEqual([(u["change"], u["before"]) for u in result["artifacts"][0]["units"]],
                         [("removed", [1, 4]), ("removed", [5, 7])])
        self.assertIn(f"### `{SKILL_PATH}` — skill, removed, renamed to `notes/demo.txt`, which is not recognised as a "
                      "harness artifact", run("change", "scope", self.repo, "--base", "main")[1])
        code, reviewed = self.review(self.repo, [])
        self.assertEqual((code, reviewed["overall"]["verdict"], len(reviewed["uncovered"])), (3, "not decided", 2))
        code, reviewed = self.review(self.repo, [piece("Tag", PROCEDURE, ("skill", LINE), None),
                                                 piece("When to use", PROCEDURE, ("skill", f"{SKILL_PATH}:3"), None)])
        self.assertEqual((code, reviewed["overall"]["verdict"], reviewed["uncovered"]), (3, "regresses", []))

    def test_a_plain_file_renamed_to_an_artifact_is_an_artifact_added(self):
        os.makedirs(os.path.join(self.repo, "agents"))
        git(self.repo, "mv", "notes/plain.txt", "agents/helper.md")
        commit(self.repo, "feat: the note becomes an agent")
        result = self.scope(self.repo)
        self.assertEqual([(a["path"], a["kind"], a["status"], a["moved"], a["before"]) for a in result["artifacts"]],
                         [("agents/helper.md", "agents", "added", "notes/plain.txt", None)])
        self.assertEqual(result["other"], [{"path": "notes/plain.txt", "status": "renamed"}])
        self.assertIn("agent, added, renamed from `notes/plain.txt`, which was not recognised as a harness artifact",
                      run("change", "scope", self.repo, "--base", "main")[1])
        self.assertEqual(self.review(self.repo, [])[0], 3)

    def test_a_file_the_archive_leaves_out_is_read_all_the_same(self):
        write(self.repo, {SKILL_PATH: skill("Tag the release.", "Never tag on red.")})
        commit(self.repo, "feat: a rule")
        found = self.scope(self.repo)["artifacts"][0]
        self.assertEqual((found["path"], found["unreadable"], found["before"]["lines"], found["after"]["lines"]),
                         (SKILL_PATH, [], 7, 8))
        self.assertEqual([(h["change"], h["after"]) for h in found["hunks"]], [("added", [8, 8])])
        code, reviewed = self.review(self.repo, [])
        self.assertEqual((code, reviewed["overall"]["verdict"]), (3, "not decided"))

    def test_a_folder_inside_the_repository_is_read_from_the_top_and_the_output_says_so(self):
        write(self.repo, {SKILL_PATH: skill("Tag the release now."), "sub/skills/in/SKILL.md": skill("Ship now.")})
        commit(self.repo, "feat: both skills")
        top, inside = self.scope(self.repo), self.scope(os.path.join(self.repo, "sub"))
        self.assertEqual([a["path"] for a in inside["artifacts"]], [SKILL_PATH, "sub/skills/in/SKILL.md"])
        self.assertEqual(inside["artifacts"], top["artifacts"])
        self.assertEqual(top["notes"], [])
        self.assertEqual(len(inside["notes"]), 1)
        self.assertIn("is a folder inside the git repository", inside["notes"][0])
        self.assertIn("the whole repository is read, from its top", inside["notes"][0])
        code, reviewed = self.review(os.path.join(self.repo, "sub"), [])
        self.assertEqual((code, reviewed["overall"]["verdict"], len(reviewed["uncovered"])), (3, "not decided", 2))

    def test_what_git_cannot_give_back_is_refused(self):
        dest = os.path.join(self.tmp, "out")
        os.makedirs(dest)
        head = git(self.repo, "rev-parse", "HEAD")
        with mock.patch.object(change.progress, "_git", return_value=(1, "")):
            with self.assertRaisesRegex(ValueError, "git cannot list the files"):
                change._restore(self.repo, head, dest)
        real = subprocess.run

        def without_blobs(argv, **more):
            if "cat-file" in argv:
                raise OSError("no git")
            return real(argv, **more)

        def with_a_missing_blob(argv, **more):
            if "cat-file" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=b"0000 missing\n", stderr=b"")
            return real(argv, **more)

        with mock.patch.object(subprocess, "run", side_effect=without_blobs):
            with self.assertRaisesRegex(ValueError, "git cat-file .*no git"):
                change._restore(self.repo, head, dest)
        with mock.patch.object(subprocess, "run", side_effect=with_a_missing_blob):
            with self.assertRaisesRegex(ValueError, "leaves out \\(export-ignore\\)"):
                change._restore(self.repo, head, dest)
        change._restore(self.repo, head, dest)
        with open(os.path.join(dest, SKILL_PATH), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), skill("Tag the release."))
        change._restore(self.repo, head, dest)                       # nothing is missing any more


class WordingFixTests(unittest.TestCase):
    def test_a_name_of_the_grid_reads_inside_a_sentence(self):
        for name, told in (("Blocking CI check", "blocking CI check"), ("Skill", "skill"), ("MCP server", "MCP server"),
                           ("A line in AGENTS.md", "a line in AGENTS.md"), ("", "")):
            with self.subTest(name=name):
                self.assertEqual(change._low(name), told)

    def test_the_readme_row_says_what_the_command_does(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            row = next(line for line in fh if "harness.py change review" in line)
        for said in ("added in its place or out of place (a rule added as a sentence that a program should hold)",
                     "removed as dead weight", "removed and held by nothing (a regression", "waiting", "not decided",
                     "one evidence per piece on a changed line"):
            with self.subTest(said=said):
                self.assertIn(said, row)
        self.assertNotIn("worse (a rule added", row)
        self.assertNotIn("each evidence checked on a changed line", row)



class SecondReviewTests(Folders):
    """The eight points of the second review."""

    BULLETS = "".join(f"- Never do thing {n}, always check it.\n" for n in range(1, 201))

    def spans(self, text: str, headings: bool = True) -> list[list[int]]:
        return [u["after"] for u in change.units(change.hunks("", text), "", text, headings)]

    def again(self, before: dict, after: dict) -> None:
        """Two sides from nothing: what an earlier call wrote is gone."""
        for folder in (self.before, self.after):
            shutil.rmtree(folder)
            os.makedirs(folder)
        self.sides(before, after)

    # 1. each top-level list item is a unit
    def test_a_list_with_no_blank_line_is_one_unit_per_top_level_item(self):
        self.assertEqual(self.spans("- a\n- b\n* c\n+ d\n1. e\n2) f\n"), [[n, n] for n in range(1, 7)])
        self.assertEqual(self.spans("- a\n  more of a\n  - nested\n    1. deeper\n- b\n\n  still b\n"),
                         [[1, 4], [5, 5], [7, 7]])
        self.assertEqual(self.spans("Intro:\n- a\n- b\n"), [[1, 1], [2, 2], [3, 3]])
        self.assertEqual(self.spans("## Rules\n- a\n- b\n\n## Other\n\n1. c\n2. d\n"), [[1, 2], [3, 3], [5, 7], [8, 8]])

    def test_a_paragraph_of_plain_sentences_stays_one_unit(self):
        text = "One sentence. Another one.\nA third - with a dash.\n-not a bullet\n3.14 is no item\n---\n**bold** start\n"
        self.assertEqual(self.spans(text), [[1, 6]])
        self.assertEqual(self.spans("- a\n- b\n", headings=False), [[1, 2]])
        self.assertEqual(self.spans("---\nname: x\ndescription: d\n---\n"), [[1, 4]])

    def test_a_changed_list_pairs_its_items_in_order(self):
        before, after = "- a\n- b\n- c\n", "- A\n- B\n- c\n- d\n"
        found = change.units(change.hunks(before, after), before, after)
        self.assertEqual([(u["change"], u["before"], u["after"]) for u in found],
                         [("modified", [1, 1], [1, 1]), ("modified", [2, 2], [2, 2]), ("added", None, [4, 4])])

    def test_one_citation_does_not_cover_two_hundred_rules(self):
        path = "skills/x/SKILL.md"
        self.sides({}, {path: "---\nname: x\ndescription: Does x.\n---\n\n" + self.BULLETS})
        aside = [{"evidence": f"{path}:1-4", "why": "front matter"}]
        code, result, _ = self.review([piece("X", PROCEDURE, None, ("skill", f"{path}:6"))], aside)
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual(result["coverage"], {"units": 201, "by_pieces": 1, "set_aside": 1, "uncovered": 199})
        code, out, err = self.review([], [{"evidence": f"{path}:6-7", "why": "two rules"}])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("the range leaves its changed unit, a paragraph or one top-level list item", err)

    def test_the_scope_output_and_the_docstring_say_what_a_unit_is(self):
        self.sides({}, {"skills/x/SKILL.md": "---\nname: x\ndescription: Does x.\n---\n\n- one\n- two\n"})
        told = run("change", "scope", "--before", self.before, "--after", self.after)[1]
        self.assertIn(f"What a review has to cover, unit by unit: {change.UNIT_RULE}.", told)
        self.assertIn("Changed lines, 3 units for a review to cover:", told)
        self.assertIn("each top-level list item, bullet or numbered, is one unit", change.UNIT_RULE)
        self.assertIn("also when no blank line separates the items", change.UNIT_RULE)
        for said in ("each\ntop-level list item, bullet or numbered, is a unit of its own",
                     "a paragraph of plain sentences stays one unit"):
            self.assertIn(said, change.__doc__)
        code, told, _ = self.review([], fmt="md")
        self.assertIn(f"In full: {change.UNIT_RULE}.", told)
        self.again({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag.")})
        self.assertNotIn("unit by unit", run("change", "scope", "--before", self.before, "--after", self.after)[1])

    # 2. a file that is not text blocks only when it is the artifact that must be read
    def test_an_image_in_a_skill_folder_is_listed_as_not_read_and_does_not_block(self):
        logo = "skills/demo/assets/logo.png"
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag."), logo: b"\x89PNG\r\n\x1a\n\x00\xff"})
        code, result, err = self.review([])
        self.assertEqual((code, err, result["overall"]["verdict"]), (0, "", "no change of place"))
        self.assertEqual(result["unreadable"], [])
        self.assertEqual(result["not_read"], [{"path": logo, "kind": "skill_files", "sides": ["after"]}])
        self.assertIn(f"`{logo}` (file of a skill, after side): not text, so not read; it is not the artifact that "
                      "must be read, and does not keep the review from being decided", result["not_measured"])
        told = self.review([], fmt="md")[1]
        self.assertIn(f"- `{logo}` — file of a skill, added: not read as text on the after side: nothing is counted "
                      "there", told)
        self.assertLess(told.index("## Not measured"), told.index(f"- `{logo}` (file of a skill, after side): not text"))
        self.assertNotIn("### Not read as text", told)
        self.assertNotIn("so not judged", told)

    def test_the_artifacts_that_must_be_read_still_block_when_they_are_not_text(self):
        self.assertEqual(set(change.MUST_BE_READ), {"skills", "agents", "commands", "prompts", "instructions",
                                                    "rules", "hooks", "settings", "harness"})
        self.assertFalse(set(change.MUST_BE_READ) & set(change.UNCOVERED_KINDS))
        binary = b"\xff\xfe\x00"
        for path in (SKILL_PATH, "agents/helper.md", "commands/ship.md", "pkg/AGENTS.md", ".cursor/rules/a.mdc",
                     ".claude/hooks/stop.sh", ".claude/settings.json"):
            with self.subTest(path=path):
                self.again({"skills/kept/SKILL.md": skill("Tag.")}, {"skills/kept/SKILL.md": skill("Tag."), path: binary})
                kind = self.artifact(self.scope(), path)["kind"]
                self.assertIn(kind, change.MUST_BE_READ)
                code, result, _ = self.review([])
                self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
                self.assertEqual((result["unreadable"], result["not_read"]), ([{"path": path, "sides": ["after"]}], []))

    # 3. a sentence may document a check that already exists, and the piece's line says so
    def holder_sides(self) -> list:
        self.sides({"AGENTS.md": "# Demo\n", "scripts/verify.sh": "#!/bin/sh\nmake test\n", CI_PATH: CI},
                   {"AGENTS.md": "# Demo\n\n- The review ends with a status.\n", "scripts/verify.sh": "#!/bin/sh\nmake test\n",
                    CI_PATH: CI + "    also: make lint\n"})
        return [{"evidence": f"{CI_PATH}:4", "why": "a lint step"}]

    def test_a_program_cited_on_unchanged_lines_is_accepted_and_the_piece_says_so(self):
        aside = self.holder_sides()
        item = piece("Status", RULE, None, ("ci_check", ["AGENTS.md:3", "scripts/verify.sh:1"]))
        code, result, err = self.review([item], aside)
        found = result["pieces"][0]
        self.assertEqual((code, err, found["outcome"]), (0, "", "added_in_place"))
        self.assertEqual((found["after"]["program_unchanged"], found["after"]["unconfirmed"]), (True, False))
        said = ("After: the changed line is a sentence; the program cited was not changed by this change "
                "(scripts/verify.sh:1).")
        self.assertEqual(found["notes"], [said])
        self.assertIn(f"   {said}", self.review([item], aside, fmt="md")[1])

    def test_a_program_cited_on_a_changed_line_carries_no_such_note(self):
        aside = self.holder_sides()
        code, result, _ = self.review([piece("Status", RULE, None, ("ci_check", ["AGENTS.md:3", f"{CI_PATH}:4"]))])
        found = result["pieces"][0]
        self.assertEqual((code, found["after"]["program_unchanged"], found["notes"]), (0, False, []))
        self.assertNotIn("was not changed by this change", self.review(
            [piece("Status", RULE, None, ("ci_check", ["AGENTS.md:3", f"{CI_PATH}:4"]))], fmt="md")[1])
        self.assertEqual(aside[0]["evidence"], f"{CI_PATH}:4")

    def test_a_program_holder_with_no_program_evidence_is_still_refused(self):
        aside = self.holder_sides()
        code, out, err = self.review([piece("Status", RULE, None, ("ci_check", ["AGENTS.md:3", "AGENTS.md:1"]))], aside)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("every evidence given for it sits in a text an agent reads (AGENTS.md:3, AGENTS.md:1)", err)

    def test_a_sentence_removed_for_a_check_that_was_already_there_says_the_program_was_not_changed(self):
        self.sides({SKILL_PATH: skill("Run the tests before tagging.", "Tag."), CI_PATH: CI}, {SKILL_PATH: skill("Tag."), CI_PATH: CI})
        code, result, _ = self.review([piece("Tests", RULE, ("skill", LINE), ("ci_check", f"{CI_PATH}:3"))])
        found = result["pieces"][0]
        self.assertEqual((code, found["outcome"], found["after"]["program_unchanged"]), (0, "better", True))
        self.assertEqual(found["notes"], [f"After: the program cited was not changed by this change ({CI_PATH}:3)."])

    # 4. a holder with no file in the repository
    def test_the_holders_outside_the_repository_are_read_from_the_grid(self):
        grid = place.load_grid()
        outside = [d for d in grid["destinations"] if change.outside_repository(grid, d)]
        self.assertEqual(outside, ["server_protection"])
        self.assertTrue(grid["destinations"]["server_protection"]["where"].endswith("on the forge."))
        for inside in ("ci_check", "mcp", "pipeline", "permission", "skill", "nothing", "managed"):
            self.assertFalse(change.outside_repository(grid, inside))

    def test_a_protection_set_on_the_forge_is_not_refused_and_the_piece_says_nothing_confirms_it(self):
        aside = self.holder_sides()
        limit = {"nature": "limit", "bypass_limit": "dev"}
        item = piece("Verify is required", limit, None, ("server_protection", "AGENTS.md:3"))
        code, result, err = self.review([item], aside)
        found = result["pieces"][0]
        self.assertEqual((code, err, found["outcome"]), (0, "", "added_in_place"))
        self.assertEqual((found["after"]["unconfirmed"], found["after"]["program_unchanged"]), (True, False))
        said = 'After: "server-side protection" has no file in the repository; the command read nothing that confirms it.'
        self.assertEqual(found["notes"], [said])
        self.assertIn(f"   {said}", self.review([item], aside, fmt="md")[1])
        code, out, err = self.review([piece("Verify is required", limit, None, ("ci_check", "AGENTS.md:3"))], aside)
        self.assertEqual(code, 2)

    # 6. headings and list items from the kind as well as the suffix
    def test_a_scoped_rule_in_mdc_is_cut_like_an_instruction_file(self):
        text = "---\ndescription: d\n---\n## Style\n\nA sentence.\n\n## Safety\n\n- A bullet.\n- Another.\n"
        self.sides({}, {".cursor/rules/a.mdc": text, "AGENTS.md": text, "scripts/x.cfg": text})
        result = self.scope()
        spans = lambda path: [u["after"] for u in self.artifact(result, path)["units"]]            # noqa: E731
        self.assertEqual(self.artifact(result, ".cursor/rules/a.mdc")["kind"], "rules")
        self.assertEqual(spans(".cursor/rules/a.mdc"), [[1, 3], [4, 6], [8, 10], [11, 11]])
        self.assertEqual(spans(".cursor/rules/a.mdc"), spans("AGENTS.md"))

    def test_a_workflow_is_not_cut_at_its_comments_or_its_list_items(self):
        self.sides({}, {CI_PATH: "# one\non: push\n# two\njobs:\n- a\n- b\n"})
        self.assertEqual([u["after"] for u in self.artifact(self.scope(), CI_PATH)["units"]], [[1, 6]])

    # 7. one line numbering, and line endings
    def test_a_form_feed_does_not_shift_the_rules_from_the_changed_lines(self):
        before = "# A\n\x0c\n## Process\n- step\n\n## Other\ntext\n"
        self.sides({"AGENTS.md": before}, {"AGENTS.md": before + "- new bullet\n"})
        found = self.artifact(self.scope(), "AGENTS.md")
        self.assertEqual((found["before"]["rules"]["total"], found["after"]["rules"]["total"]), (1, 2))
        self.assertEqual(found["bullets_elsewhere"], [])
        self.assertNotIn("not counted as rules", "\n".join(change.measured_lines(found)))
        text = "# A\n\x0c\n## Rules\n- kept\n\n## Working process\n- elsewhere\n"
        self.assertEqual(change.bullets_elsewhere(text, change.hunks("", text), ""), [7])

    def test_a_bullet_whose_line_ending_alone_changed_is_not_counted_elsewhere(self):
        start = "# Demo\n\n## Rules\n- Tests pass.\n\n## Working process\n- Ask at the end.\n"
        crlf = start.replace("\n", "\r\n")
        self.sides({"AGENTS.md": start}, {"AGENTS.md": crlf + "- A new step.\r\n"})
        found = self.artifact(self.scope(), "AGENTS.md")
        self.assertEqual(found["bullets_elsewhere"], [8])
        self.sides({"AGENTS.md": crlf}, {"AGENTS.md": start})
        self.assertEqual(self.artifact(self.scope(), "AGENTS.md")["bullets_elsewhere"], [])
        self.sides({"AGENTS.md": start}, {"AGENTS.md": start.replace("- Ask at the end.", "- Ask at the very end.\r")})
        self.assertEqual(self.artifact(self.scope(), "AGENTS.md")["bullets_elsewhere"], [7])


class BareRepositoryTests(unittest.TestCase):
    """5. A bare repository has no top folder: it is read as given."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        work = write(os.path.join(self.tmp, "work"), {SKILL_PATH: skill("Tag.")})
        git(work, "init", "-q", "-b", "main")
        commit(work, "feat: a skill")
        git(work, "checkout", "-q", "-b", "br")
        write(work, {SKILL_PATH: skill("Tag.", "", "- Never tag on red.")})
        commit(work, "feat: a rule")
        self.bare = os.path.join(self.tmp, "bare.git")
        subprocess.run(["git", "clone", "-q", "--bare", work, self.bare], check=True, capture_output=True)

    def test_a_bare_repository_is_read(self):
        code, out, err = run("change", "scope", self.bare, "--base", "main", "--head", "br", "--format", "json")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(([a["path"] for a in result["artifacts"]], result["notes"], result["commits"]),
                         ([SKILL_PATH], [], ["feat: a rule"]))
        code, told, _ = run("change", "scope", self.bare, "--base", "main", "--head", "br")
        self.assertIn("# Change scope", told)
        self.assertIn("After: `br` (", told)

    def test_a_bare_repository_read_at_its_head_says_nothing_of_a_working_tree(self):
        code, out, err = run("change", "scope", self.bare, "--base", "main~0", "--head", "HEAD", "--format", "json")
        self.assertEqual((code, err, json.loads(out)["notes"]), (0, "", []))

    def test_a_plain_folder_is_still_refused(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": self.tmp}):
            code, out, err = run("change", "scope", plain)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("is not a git repository: give two folders with --before and --after", err)


class ThirdReviewTests(Folders):
    """The four points of the third review."""

    PATH = "skills/x/SKILL.md"
    FRONT = "---\nname: x\ndescription: Does x.\n---\n\n"

    def spans(self, text: str, headings: bool = True) -> list[list[int]]:
        return [u["after"] for u in change.units(change.hunks("", text), "", text, headings)]

    def rules(self, indent: str) -> str:
        return "".join(f"{indent}- Never do thing {n}, always check it.\n" for n in range(1, 201))

    # 1. the first item of a run gives the top level of its list
    def test_an_indented_list_is_one_unit_per_item(self):
        for indent in (" ", "  ", "   ", "\t"):
            with self.subTest(indent=indent):
                self.assertEqual(self.spans(f"{indent}- a\n{indent}- b\n{indent}1. c\n{indent}2. d\n"),
                                 [[n, n] for n in range(1, 5)])
        self.assertEqual(self.spans("  - a\n    - nested\n    - nested too\n  - b\n- less deep\n  - under it\n"),
                         [[1, 3], [4, 4], [5, 6]])
        self.assertEqual(self.spans("Intro:\n  - a\n  - b\n"), [[1, 1], [2, 2], [3, 3]])
        self.assertEqual(self.spans(" - a\n - b\n", headings=False), [[1, 2]])

    def test_nested_items_stay_with_their_parent_and_the_rule_says_so(self):
        self.assertEqual(self.spans("- Rules:\n" + self.rules("  ")), [[1, 201]])
        self.assertIn("is nested under it and is not a unit", change.UNIT_RULE)
        self.assertIn("The top level of a list is the indentation of its first item, spaces or a tab", change.UNIT_RULE)
        self.assertIn("the items nested under another are not units", " ".join(change.__doc__.split()))
        self.assertTrue(any("nested items are not units" in line for line in change.REVIEW_NOT_MEASURED))

    def test_one_citation_does_not_cover_two_hundred_indented_rules(self):
        for indent in (" ", "  ", "\t"):
            with self.subTest(indent=indent):
                for folder in (self.before, self.after):
                    shutil.rmtree(folder)
                    os.makedirs(folder)
                self.sides({}, {self.PATH: self.FRONT + self.rules(indent)})
                aside = [{"evidence": f"{self.PATH}:1-4", "why": "front matter"}]
                code, result, _ = self.review([piece("X", PROCEDURE, None, ("skill", f"{self.PATH}:6"))], aside)
                self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
                self.assertEqual(result["coverage"], {"units": 201, "by_pieces": 1, "set_aside": 1, "uncovered": 199})

    def test_a_nested_item_added_under_a_kept_parent_is_read_in_the_whole_text(self):
        before, after = "- Rules:\n  - one\n\nEnd.\n", "- Rules:\n  - one\n  - two\n  - three\n\nEnd.\n"
        found = change.units(change.hunks(before, after), before, after)
        self.assertEqual([(u["change"], u["after"]) for u in found], [("added", [3, 4])])

    # 2. a program holder needs one evidence of the program family
    def holder_sides(self) -> list:
        same = {"package.json": "{}\n", "Makefile": "test:\n\ttrue\n", "scripts/verify.sh": "#!/bin/sh\nmake test\n",
                CI_PATH: CI, ".mcp.json": "{}\n"}
        self.sides({"AGENTS.md": "# Demo\n", **same}, {"AGENTS.md": "# Demo\n\n- The review ends with a status.\n", **same})
        return []

    def test_a_program_holder_whose_other_evidence_is_of_no_known_family_is_refused(self):
        self.holder_sides()
        for other in ("package.json:1", "Makefile:1"):
            with self.subTest(other=other):
                self.assertIsNone(change.evidence_family(None, other.split(":")[0]))
                code, out, err = self.review([piece("Status", RULE, None, ("ci_check", ["AGENTS.md:3", other]))])
                self.assertEqual((code, out), (2, ""))
                self.assertIn("Status: after current=ci_check (blocking CI check) is a program or a setting, and no "
                              f"evidence given for it sits in code, a hook, a workflow or a setting (AGENTS.md:3, {other})", err)
        for current in ("hook_check", "cli", "workflow", "pipeline", "permission"):
            with self.subTest(current=current):
                code, out, err = self.review([piece("Status", RULE, None, (current, ["AGENTS.md:3", "package.json:1"]))])
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"Status: after current={current} (", err)

    def test_one_program_evidence_next_to_the_file_of_no_family_is_accepted_with_its_note(self):
        self.holder_sides()
        evidence = ["AGENTS.md:3", "package.json:1", "scripts/verify.sh:1"]
        code, result, err = self.review([piece("Status", RULE, None, ("ci_check", evidence))])
        found = result["pieces"][0]
        self.assertEqual((code, err, found["outcome"], found["after"]["program_unchanged"]), (0, "", "added_in_place", True))
        self.assertEqual(found["notes"], ["After: the changed line is a sentence; the program cited was not changed by "
                                          "this change (scripts/verify.sh:1)."])

    def test_an_mcp_file_is_what_a_machine_applies_and_the_forge_is_still_not_refused(self):
        self.holder_sides()
        self.assertEqual(change.evidence_family("mcp", ".mcp.json"), "program")
        self.assertIn("mcp", change.PROGRAM_KINDS)
        limit = {"nature": "limit", "bypass_limit": "dev"}
        code, result, err = self.review([piece("Required", limit, None, ("server_protection", ["AGENTS.md:3", "package.json:1"]))])
        self.assertEqual((code, err, result["pieces"][0]["after"]["unconfirmed"]), (0, "", True))

    # 3. not text on one side only: the readable side is to be covered
    RULES_PATH = "skills/demo/references/rules.md"
    FIFTY = "café\n\n" + "".join(f"- Never do thing {n}.\n" for n in range(1, 51))

    def test_a_file_converted_to_text_has_its_readable_side_cut_as_an_added_file(self):
        self.sides({SKILL_PATH: skill("Tag."), self.RULES_PATH: "caf\xe9\n".encode("latin-1")},
                   {SKILL_PATH: skill("Tag."), self.RULES_PATH: self.FIFTY})
        found = self.artifact(self.scope(), self.RULES_PATH)
        self.assertEqual((found["kind"], found["status"], found["unreadable"]), ("skill_files", "modified", ["before"]))
        self.assertEqual([(h["change"], h["before"], h["after"]) for h in found["hunks"]], [("added", None, [1, 52])])
        self.assertEqual(len(found["units"]), 51)
        code, result, _ = self.review([])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual(result["coverage"], {"units": 51, "by_pieces": 0, "set_aside": 0, "uncovered": 51})
        self.assertEqual((result["unreadable"], result["not_read"]),
                         ([], [{"path": self.RULES_PATH, "kind": "skill_files", "sides": ["before"]}]))
        said = (f"`{self.RULES_PATH}` (file of a skill, before side): not text, so not read; the two sides were not "
                "compared: the after side is cut into units as an added file, each to be covered like any other; it "
                "is not the artifact that must be read, and does not keep the review from being decided")
        self.assertIn(said, result["not_measured"])
        self.assertIn("not read as text on the before side: nothing is counted there; the two sides were not compared: "
                      "the after side is cut into units as an added file", self.review([], fmt="md")[1])

    def test_the_readable_side_is_covered_like_any_other(self):
        self.sides({SKILL_PATH: skill("Tag."), self.RULES_PATH: "caf\xe9\n".encode("latin-1")},
                   {SKILL_PATH: skill("Tag."), self.RULES_PATH: "café\n\n- Never tag on red.\n"})
        aside = [{"evidence": f"{self.RULES_PATH}:1", "why": "a word"}]
        code, result, err = self.review([piece("Red", RULE, None, ("skill", f"{self.RULES_PATH}:3"))], aside)
        self.assertEqual((err, result["coverage"]), ("", {"units": 2, "by_pieces": 1, "set_aside": 1, "uncovered": 0}))
        self.assertEqual((code, result["overall"]["verdict"]), (3, "regresses"))

    def test_a_file_that_stops_being_text_has_its_before_side_cut_as_a_removed_file(self):
        self.sides({SKILL_PATH: skill("Tag."), self.RULES_PATH: self.FIFTY},
                   {SKILL_PATH: skill("Tag."), self.RULES_PATH: b"\xff\xfe\x00"})
        found = self.artifact(self.scope(), self.RULES_PATH)
        self.assertEqual([(u["change"], u["after"]) for u in found["units"]][:2], [("removed", None), ("removed", None)])
        code, result, _ = self.review([])
        self.assertEqual((code, result["overall"]["verdict"], result["coverage"]["uncovered"]), (3, "not decided", 51))
        self.assertTrue(any("the before side is cut into units as a removed file" in line for line in result["not_measured"]))

    def test_a_file_that_is_text_on_no_side_or_has_one_side_says_nothing_of_a_comparison(self):
        logo = "skills/demo/assets/logo.png"
        self.sides({SKILL_PATH: skill("Tag."), logo: b"\x89PNG\x00\xff"}, {SKILL_PATH: skill("Tag."), logo: b"\x89PNG\x00\xfe"})
        code, result, _ = self.review([])
        self.assertEqual((code, result["coverage"]["units"]), (0, 0))
        self.assertFalse(any("not compared" in line for line in result["not_measured"]))

    def test_a_prompt_file_is_an_artifact_that_must_be_read(self):
        path = ".github/prompts/a.prompt.md"
        self.assertIn("prompts", change.MUST_BE_READ)
        self.assertIn("a prompt file", change.OVERALL_RULE)
        self.sides({SKILL_PATH: skill("Tag.")}, {SKILL_PATH: skill("Tag."), path: b"\xff\xfe\x00"})
        self.assertEqual(self.artifact(self.scope(), path)["kind"], "prompts")
        code, result, _ = self.review([])
        self.assertEqual((code, result["overall"]["verdict"]), (3, "not decided"))
        self.assertEqual((result["unreadable"], result["not_read"]), ([{"path": path, "sides": ["after"]}], []))

    # 4. the front matter is one unit; a numbered line is an item at 1 or inside a list
    def test_a_front_matter_is_one_unit_whatever_it_lists(self):
        front = "---\nname: x\ndescription: d\nallowed-tools:\n- Read\n- Bash\n\nglobs:\n  - a\n---\n"
        self.assertEqual(self.spans(front + "Body.\n- a\n"), [[1, 10], [11, 11], [12, 12]])
        self.assertEqual(self.spans(front + "# X\n\ntext\n"), [[1, 10], [11, 13]])
        self.assertEqual(self.spans("---\nno closing fence\n- a\n- b\n"), [[1, 2], [3, 3], [4, 4]])
        self.assertEqual(self.spans("Text.\n\n---\n- a\n- b\n---\n"), [[1, 1], [3, 3], [4, 4], [5, 6]])
        self.assertIn("A front matter, a first line `---` to the next `---`, is one unit", change.UNIT_RULE)

    def test_the_whole_front_matter_is_set_aside_by_one_entry(self):
        text = "---\nname: x\ndescription: Does x.\nallowed-tools:\n- Read\n- Bash\n---\n\nTag.\n"
        self.sides({}, {self.PATH: text})
        code, result, err = self.review([piece("X", PROCEDURE, None, ("skill", f"{self.PATH}:9"))],
                                        [{"evidence": f"{self.PATH}:1-7", "why": "front matter"}])
        self.assertEqual((code, err, result["coverage"]), (0, "", {"units": 2, "by_pieces": 1, "set_aside": 1, "uncovered": 0}))

    def test_a_numbered_line_is_an_item_at_one_or_after_a_list_line(self):
        self.assertEqual(self.spans("The plan was written in\n2026. It costs 3 tokens per run, about\n145. Then more.\n"),
                         [[1, 3]])
        self.assertEqual(self.spans("Steps:\n1. a\n2. b\n10) c\n"), [[1, 1], [2, 2], [3, 3], [4, 4]])
        self.assertEqual(self.spans("- a\n2. b\n"), [[1, 1], [2, 2]])
        self.assertEqual(self.spans("3. c\n4. d\n"), [[1, 2]])
        self.assertEqual(self.spans("1. a\n\n2. b\n"), [[1, 1], [3, 3]])
        self.assertIn("A numbered line starts an item only when its number is 1 or when it follows a list line",
                      change.UNIT_RULE)

    def test_the_fenced_block_limit_is_stated(self):
        self.assertEqual(self.spans("```yaml\nsteps:\n- run: a\n- run: b\n```\n"), [[1, 2], [3, 3], [4, 5]])
        self.assertTrue(any("a list item written inside a fenced code block is cut like any other" in line
                            for line in change.REVIEW_NOT_MEASURED))



class FourthReviewTests(unittest.TestCase):
    def marks(self, text: str) -> list[str]:
        return change._marks(text.split("\n"), True)

    def test_an_item_indented_less_than_the_text_of_the_one_above_is_a_sibling(self):
        self.assertEqual(self.marks("- one\n - two\n - three"), ["item", "item", "item"])
        self.assertEqual(self.marks("1. one\n  - two\n   - three"), ["item", "item", "item"])

    def test_an_item_indented_as_far_as_the_text_above_stays_nested(self):
        self.assertEqual(self.marks("- one\n  - under\n    - deeper\n- two"), ["item", "", "", "item"])
        self.assertEqual(self.marks("1. one\n   - under\n2. two"), ["item", "", "item"])

    def test_a_byte_order_mark_does_not_hide_the_front_matter(self):
        self.assertEqual(self.marks("\ufeff---\ntools:\n- Read\n---\n- rule"), ["front"] * 4 + ["item"])

    def test_the_front_matter_limit_and_the_build_file_way_out_are_stated(self):
        self.assertIn("down to the next `---` line", " ".join(change.REVIEW_NOT_MEASURED))
        self.assertIn("as far as the text", change._marks.__doc__)



class SkillTests(unittest.TestCase):
    """The skill `harness-change` gives one review file as its example: the command takes it."""
    SKILL = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "skills", "harness-change", "SKILL.md")

    def example(self) -> dict:
        with open(self.SKILL, encoding="utf-8") as handle:
            text = handle.read()
        return json.loads(text.split("```json\n", 1)[1].split("```", 1)[0])

    def test_the_example_of_the_skill_is_a_review_file_the_command_decides(self):
        """The example is run as it is printed: the two folders are built to hold its lines."""
        given = self.example()
        body = [f"line {n}" for n in range(9)]
        skill = "\n".join(["---", "name: notes", "description: Writes the notes.", "---", "", "# Notes", ""] + body
                          + ["", "- Always give every entry its issue link."]) + "\n"
        after = "\n".join(["---", "name: notes", "description: Writes the notes.", "---", "", "# Release notes", ""]
                          + body) + "\n"
        workflow = "\n".join(["on: push", "jobs:", "  notes:", "    steps:"] + ["      # step"] * 7
                             + ["      - run: scripts/links.sh"]) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            for side, files in (("b", {"skills/notes/SKILL.md": skill}),
                                ("a", {"skills/notes/SKILL.md": after, ".github/workflows/notes.yml": workflow})):
                for rel, text in files.items():
                    path = os.path.join(tmp, side, rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as out:
                        out.write(text)
            review_file = os.path.join(tmp, "review.json")
            with open(review_file, "w", encoding="utf-8") as out:
                json.dump(given, out)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = change.main(["review", review_file, "--before", os.path.join(tmp, "b"),
                                    "--after", os.path.join(tmp, "a"), "--format", "json"])
        told = json.loads(out.getvalue())
        self.assertEqual((code, told["overall"]["verdict"], told["overall"]["counts"]["better"]), (0, "progresses", 1))
        self.assertEqual(told["coverage"]["uncovered"], 0)

    def test_the_skill_names_every_overall_line_the_command_can_give(self):
        with open(self.SKILL, encoding="utf-8") as handle:
            text = handle.read()
        for word in ("progresses", "regresses", "mixed", "no change of place", "not decided"):
            self.assertIn(word, text)



class PlayedReviewTests(unittest.TestCase):
    """What a reader who played the skill on a real merge found the command let pass in silence."""

    def run_review(self, before: str, after: str, data: dict, extra: dict | None = None) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            for side, files in (("b", {"skills/n/SKILL.md": before}), ("a", {"skills/n/SKILL.md": after, **(extra or {})})):
                for rel, text in files.items():
                    path = os.path.join(tmp, side, rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as out:
                        out.write(text)
            review_file = os.path.join(tmp, "review.json")
            with open(review_file, "w", encoding="utf-8") as out:
                json.dump({"purpose": "p", "start": "s", "goal": "g", **data}, out)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = change.main(["review", review_file, "--before", os.path.join(tmp, "b"), "--after", os.path.join(tmp, "a")])
        return code, out.getvalue()

    HEAD = "---\nname: n\ndescription: d.\n---\n\n# N\n\nSteps.\n\n"

    def test_a_rule_set_aside_is_quoted_and_told_in_the_overall_line(self):
        code, told = self.run_review(self.HEAD + "- Step one.\n", self.HEAD + "- Step one.\n- Never push to main.\n",
                                     {"pieces": [], "untouched": [{"evidence": "skills/n/SKILL.md:11", "why": "rewording"}]})
        self.assertEqual(code, 0)
        self.assertIn("Set aside while holding a word that forbids or requires: 1", told)
        self.assertIn("rewording | - Never push to main. — holds a word that forbids or requires", told)

    def test_a_plain_line_set_aside_is_quoted_and_not_flagged(self):
        code, told = self.run_review(self.HEAD + "- Step one.\n", self.HEAD + "- Step one.\n- Step two.\n",
                                     {"pieces": [], "untouched": [{"evidence": "skills/n/SKILL.md:11", "why": "a step"}]})
        self.assertIn("a step | - Step two.", told)
        self.assertNotIn("forbids or requires", told.split("Rule of the overall line")[0])

    def test_a_gain_resting_on_a_program_the_change_did_not_touch_is_named_in_the_overall_line(self):
        script = "#!/bin/sh\nexit 0\n"
        with tempfile.TemporaryDirectory() as tmp:
            for side in ("b", "a"):
                for rel, text in (("skills/n/SKILL.md", self.HEAD + ("- Step one.\n" if side == "b" else "- Step one.\n- Never push to main.\n")),
                                  ("skills/n/scripts/check.sh", script)):
                    path = os.path.join(tmp, side, rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as out:
                        out.write(text)
            review_file = os.path.join(tmp, "review.json")
            with open(review_file, "w", encoding="utf-8") as out:
                json.dump({"purpose": "p", "start": "s", "goal": "g", "pieces": [
                    {"piece": "No push to main", "answers": {"nature": "rule", "incident": "yes", "checkable": "yes", "bypass_rule": "dev"},
                     "before": None, "after": {"current": "ci_check", "evidence": ["skills/n/SKILL.md:11", "skills/n/scripts/check.sh:1"]}}]}, out)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                change.main(["review", review_file, "--before", os.path.join(tmp, "b"), "--after", os.path.join(tmp, "a")])
        self.assertIn("by a program this change did not touch or by a holder nothing read confirms: No push to main", out.getvalue())

    def test_the_scope_says_where_each_unit_of_a_block_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            for side, text in (("b", self.HEAD), ("a", self.HEAD + "- One.\n- Two.\n- Three.\n")):
                path = os.path.join(tmp, side, "skills/n/SKILL.md")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as out:
                    out.write(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                change.main(["scope", "--before", os.path.join(tmp, "b"), "--after", os.path.join(tmp, "a")])
        self.assertIn("- the units: after :10; after :11; after :12", out.getvalue())


if __name__ == "__main__":
    unittest.main()
