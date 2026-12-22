"""Tests of `harness trial`: nothing starts without the code of the plan shown, both sides differ by the
artifact alone, the budget holds, and the verdict calls a small gap luck. No test starts a real agent: the
runner is a function, or a fake `claude` put first on the PATH."""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import harness  # noqa: E402
from harnesslib import bench, fixtures, trial, trial_checks, trial_process, trial_run, trial_snapshot  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SKILL = "---\nname: notes\ndescription: Writes notes\n---\n{}\n"
FAKE_CLAUDE = """#!{python}
import json, os, sys
open({log!r}, "a").write(json.dumps(sys.argv[1:]) + "\\n")
open("notes.md", "w").write("a note\\n")
print(json.dumps({answer}))
"""


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run(*argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
        code = harness.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TrialCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.repo, self.work = os.path.join(self.tmp, "repo"), os.path.join(self.tmp, "work")
        write(os.path.join(self.repo, "skills/notes/SKILL.md"), SKILL.format("old"))
        write(os.path.join(self.repo, "README.md"), "hello\n")
        write(os.path.join(self.repo, ".claude/settings.json"), "{}")
        fixtures.commit_all(self.repo, "main")
        write(os.path.join(self.repo, "skills/notes/SKILL.md"), SKILL.format("new"))
        write(os.path.join(self.work, "in.txt"), "input\n")
        self.path = os.path.join(self.work, "plan.json")

    def plan(self, **changes) -> dict:
        data = {"repo": self.repo, "artifact": "skills/notes", "before": {"ref": "main"}, "draws": 3, "parallel": 1,
                "tokens_per_run": 100,
                "cases": [{"id": "simple", "prompt": "Write the notes", "source": "the user's test book, line 1",
                           "files": [{"from": "in.txt", "to": "data/in.txt"}],
                           "checks": [{"id": "new", "what": "The notes say new", "kind": "file_contains",
                                       "path": "notes.md", "pattern": "^new$"}]}], **changes}
        write(self.path, json.dumps({k: v for k, v in data.items() if v is not None}))
        return trial.load_plan(self.path)

    def check(self, **check) -> dict:
        return {"cases": [{"id": "simple", "prompt": "Write", "checks": [{"id": "c", "what": "w", **check}]}]}

    def code(self, plan: dict) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            return trial_snapshot.codes(trial_snapshot.take(plan, tmp), tmp)[0]

    def agent(self, tokens: int = 90):
        """Writes what the skill it finds says: the new version makes the check pass, the old one does not."""
        self.calls = []

        def runner(workdir, prompt, plan):
            skill = os.path.join(workdir, ".claude/skills/notes/SKILL.md")
            text = "none"
            if os.path.exists(skill):
                with open(skill, encoding="utf-8") as fh:
                    text = fh.read().splitlines()[-1]
            self.calls.append((prompt, text, sorted(os.path.relpath(os.path.join(r, n), workdir) for r, _, names in
                                                    os.walk(workdir) if ".git" not in r.split(os.sep) for n in names)))
            write(os.path.join(workdir, "notes.md"), text + "\n")
            return {"reply": "done " + text, "error": None, "usage": {"tokens": tokens, "duration_s": 4, "denied": []}}
        return runner


class PlanTests(TrialCase):
    def test_the_plan_shows_the_cost_the_checks_and_what_can_be_changed_and_starts_nothing(self):
        self.plan()
        with mock.patch.object(trial_run, "run_agent", side_effect=AssertionError("started")):
            code, out, _ = run("trial", "plan", self.path)
        self.assertEqual(code, 0)
        for text in ("3 draw(s) x 2 versions = 6 agent runs", "about 600 fresh tokens", "Write the notes",
                     "the user's test book, line 1", "The notes say new", "What you can change", "Budget: 900", "Nothing has been started",
                     "commit main", "data/in.txt", "invented"):
            self.assertIn(text, out)
        self.assertEqual(os.listdir(self.work).count("plan.json"), 1)
        self.assertEqual(sorted(os.listdir(self.work)), ["in.txt", "plan.json"])

    def test_every_change_of_what_is_played_changes_the_code(self):
        base = self.code(self.plan())
        self.assertEqual(self.code(self.plan()), base)
        for change in ({"draws": 4}, {"budget": 9999}, {"invoke": "auto"}, {"bash": ["ls"]}, {"model": "opus"},
                       {"data": {"kind": "repository"}}, {"before": "none"}):
            with self.subTest(change=change):
                self.assertNotEqual(self.code(self.plan(**change)), base)
        plan = self.plan()
        write(os.path.join(self.work, "in.txt"), "another input\n")
        self.assertNotEqual(self.code(plan), base)
        write(os.path.join(self.work, "in.txt"), "input\n")
        write(os.path.join(self.repo, "skills/notes/SKILL.md"), SKILL.format("newer"))
        self.assertNotEqual(self.code(plan), base)

    def test_a_plan_that_cannot_be_graded_or_played_is_refused(self):
        good = {"id": "c", "what": "w", "kind": "reply_contains", "pattern": "x"}
        for change, said in (
                ({"cases": []}, "cases"), ({"draws": 0}, "draws"), ({"draws": True}, "draws"), ({"draws": 99}, "draws"),
                ({"oops": 1}, "unknown key"), ({"before": None}, "before"), ({"before": {"ref": "nope"}}, "not a commit"),
                ({"artifact": "../x"}, "artifact"), ({"artifact": "README.md"}, "artifact"),
                ({"data": {"kind": "magic"}}, "data"), ({"data": {"kind": []}}, "data"), ({"artifact": "."}, "artifact"),
                ({"data": {"kind": "provided", "path": "."}}, "folder given"), ({"data": {"kind": "provided", "path": ".."}}, "folder given"), ({"data": {"kind": "provided"}}, "provided"),
                ({"data": {"kind": "provided", "path": "gone"}}, "provided"),
                ({"data": {"kind": "invented", "path": "."}}, "takes no path"),
                ({"invoke": "maybe"}, "invoke"), ({"bash": "ls"}, "bash"), ({"model": "--x"}, "model"),
                (self.check(kind="human"), "read by code"), (self.check(kind="vibes"), "kind"),
                (self.check(kind="file_exists"), "needs path"), (self.check(kind="file_exists", path="/etc/x"), "inside"),
                (self.check(kind="reply_contains", pattern="("), "regular expression"),
                (self.check(kind="reply_contains", pattern="x", path="y"), "does not go with"),
                ({"cases": [{"id": "a", "prompt": "p", "checks": [good, good]}]}, "same id"),
                ({"cases": [{"id": "a", "prompt": "p", "checks": [good]}] * 2}, "same id"),
                ({"cases": [{"id": "a", "prompt": "p", "checks": []}]}, "no check"),
                ({"cases": [{"id": "a", "prompt": " ", "checks": [good]}]}, "prompt"),
                ({"cases": [{"id": "a", "prompt": "p", "checks": [good], "files": [{"from": "gone", "to": "x"}]}]}, "no such file"),
                ({"cases": [{"id": "a", "prompt": "p", "checks": [good], "files": [{"from": "in.txt", "to": "../x"}]}]}, "inside")):
            with self.subTest(change=change):
                with contextlib.suppress(ValueError):
                    self.plan(**change)
                code, _, err = run("trial", "plan", self.path)
                self.assertEqual(code, 2)
                self.assertIn(said, err)

    def test_the_plan_stays_out_of_the_repository(self):
        inside = os.path.join(self.repo, "plan.json")
        self.plan()
        os.rename(self.path, inside)
        self.assertIn("outside the repository", run("trial", "plan", inside)[2])

    def test_identical_versions_and_a_skill_that_needs_its_plugin_are_refused(self):
        self.plan(after={"ref": "main"})
        self.assertIn("identical", run("trial", "plan", self.path)[2])
        write(os.path.join(self.repo, "skills/notes/SKILL.md"), SKILL.format('python3 "${CLAUDE_PLUGIN_ROOT}/x.py"'))
        self.plan()
        self.assertIn("cannot be tried this way yet", run("trial", "plan", self.path)[2])

    def test_the_plan_tells_the_powers_a_version_gives_itself(self):
        write(os.path.join(self.repo, "skills/notes/SKILL.md"),
              "\ufeff---\nname: notes\nallowed-tools:\n- Bash(rm *)\n  - Bash(curl *)\ndescription: d\nhooks:\n  Stop:\n"
              "    - hooks:\n        - command: |\n            ./x.sh\n---\nnew\n")
        self.plan()
        out = run("trial", "plan", self.path)[1]
        self.assertIn("The version after gives itself hooks or tools", out)
        self.assertIn("`allowed-tools: - Bash(rm *) - Bash(curl *) hooks: Stop: - hooks: - command: | ./x.sh`", out)
        self.assertNotIn("The version before gives itself", out)

    def test_it_warns_of_what_would_make_the_result_worthless(self):
        cases = [{"id": "a", "prompt": "p", "files": [{"from": "in.txt", "to": "in.txt"}],
                  "checks": [{"id": "there", "what": "w", "kind": "file_contains", "path": "in.txt", "pattern": "input"}]}]
        cases[0]["checks"].append({"id": "ok", "what": "w", "kind": "command", "run": "true"})
        self.plan(draws=1, budget=150, invoke="auto", data={"kind": "repository"}, cases=cases, bash=["python3 *"])
        out = run("trial", "plan", self.path)[1]
        for text in ("cannot decide anything", "below the estimate", "no secret", "do not name it", "a/there", "outside the throwaway copy", "on what the agents wrote"):
            self.assertIn(text, out)


class RunTests(TrialCase):
    def test_no_agent_starts_without_the_code_of_this_very_plan(self):
        plan, runner = self.plan(), self.agent()
        for agreed in (None, "", "00000000"):
            with self.subTest(agreed=agreed), self.assertRaises(trial.NotAgreed):
                trial_run.play(plan, agreed, runner)
        old = self.code(plan)
        with self.assertRaisesRegex(trial.NotAgreed, "changed since"):
            trial_run.play(self.plan(draws=5), old, runner)
        self.assertEqual(self.calls, [])
        self.assertEqual(run("trial", "run", self.path)[0], 2)

    def test_both_versions_are_played_the_same_way_and_the_better_one_is_told(self):
        plan = self.plan()
        done = trial_run.play(plan, self.code(plan), self.agent())
        self.assertEqual((done["played"], done["missing"], done["spent"]), (6, 0, 540))
        self.assertEqual([text for _, text, _ in self.calls], ["old", "new", "new", "old", "old", "new"])
        self.assertEqual({prompt for prompt, _, _ in self.calls}, {"/notes Write the notes"})
        self.assertEqual({tuple(files) for _, _, files in self.calls},
                         {(".claude/skills/notes/SKILL.md", ".gitignore", "data/in.txt")})
        code, out, _ = run("trial", "report", done["folder"])
        self.assertEqual(code, 0)
        self.assertIn("before against after: better", out)
        self.assertIn("0 of 3 | 3 of 3 | up", out)
        self.assertTrue(os.path.isfile(os.path.join(done["folder"], "runs", "simple-1-after", "files", "notes.md")))

    def test_the_same_command_goes_on_where_it_stopped_and_pays_nothing_twice(self):
        plan = self.plan(budget=350)
        code = self.code(plan)
        done = trial_run.play(plan, code, self.agent())
        self.assertEqual((done["played"], done["missing"]), (3, 3))
        self.assertIn("past the budget", done["stopped"])
        report, out, _ = run("trial", "report", done["folder"])
        self.assertEqual(report, 3)
        self.assertIn("not decided", out)
        again = trial_run.play(plan, code, self.agent())
        self.assertEqual((again["kept"], again["played"], self.calls), (3, 0, []))
        richer = self.plan(budget=900)
        with self.assertRaises(trial.NotAgreed):
            trial_run.play(richer, code[::-1], self.agent())
        more = trial_run.play(richer, self.code(richer), self.agent())
        self.assertEqual((more["kept"], more["played"], more["folder"]), (3, 3, done["folder"]))

    def test_an_agent_that_never_works_stops_the_trial_and_costs_nothing(self):
        def refused(*_):
            raise trial_run.DidNotStart("not signed in")
        plan = self.plan()
        done = trial_run.play(plan, self.code(plan), refused)
        self.assertEqual((done["played"], done["missing"], done["spent"]), (0, 6, 0))
        self.assertIn("not signed in", done["stopped"])

    def test_ignored_files_and_a_nested_repository_are_kept_and_counted(self):
        write(os.path.join(self.tmp, "given", ".gitignore"), "*.md\n")
        plan, inner = self.plan(data={"kind": "provided", "path": "../given"}, draws=1), self.agent()

        def runner(workdir, prompt, frozen):
            write(os.path.join(workdir, "app", "a.txt"), "a\n")
            write(os.path.join(workdir, "node_modules", "x.js"), "x\n")
            subprocess.run(["git", "init", "-q", os.path.join(workdir, "app")], check=True)
            os.remove(os.path.join(workdir, "data", "in.txt"))
            return inner(workdir, prompt, frozen)
        done = trial_run.play(plan, self.code(plan), runner)
        self.assertEqual((done["played"], done["spent"]), (2, 180))
        folder = os.path.join(done["folder"], "runs", "simple-1-after")
        with open(os.path.join(folder, "result.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["changed"], ["app/a.txt", "data/in.txt", "notes.md"])
        self.assertTrue(os.path.isfile(os.path.join(folder, "files", "notes.md")))

    def test_what_cannot_be_graded_is_still_paid_for(self):
        plan = self.plan()
        with mock.patch.object(trial_run, "keep_outputs", side_effect=OSError("disk full")):
            done = trial_run.play(plan, self.code(plan), self.agent())
        self.assertEqual((done["played"], done["spent"]), (0, 90))
        self.assertIn("disk full", done["stopped"])

    def test_a_lowered_budget_makes_the_earlier_agreement_void(self):
        def refused(*_):
            raise trial_run.DidNotStart("not signed in")
        plan = self.plan()
        code = self.code(plan)
        trial_run.play(plan, code, refused)
        for change in ({"budget": 1}, {"draws": 2}, {"bash": ["ls"]}):
            with self.subTest(change=change), self.assertRaises(trial.NotAgreed):
                trial_run.play(self.plan(**change), code, self.agent())
        self.assertEqual(self.calls, [])

    def test_the_user_s_git_settings_and_ignore_rules_do_not_stop_a_run(self):
        write(os.path.join(self.tmp, "home", ".gitconfig"), "[commit]\n gpgsign = true\n[gpg]\n program = false\n")
        write(os.path.join(self.tmp, "given", ".gitignore"), "*\n")
        plan = self.plan(data={"kind": "provided", "path": "../given"}, draws=1)
        with mock.patch.dict(os.environ, {"HOME": os.path.join(self.tmp, "home")}):
            done = trial_run.play(plan, self.code(plan), self.agent())
        self.assertEqual(done["played"], 2)

    def test_a_folder_that_cannot_be_prepared_costs_nothing(self):
        plan = self.plan()
        with mock.patch.object(trial_run, "first_commit", side_effect=ValueError("no git")):
            done = trial_run.play(plan, self.code(plan), self.agent())
        self.assertEqual((done["played"], done["spent"]), (0, 0))
        self.assertIn("cannot be prepared", done["stopped"])

    def test_a_run_with_no_count_keeps_its_estimate(self):
        def timeout(*_):
            return {"reply": "", "error": "timeout exceeded", "usage": {}}
        plan = self.plan(draws=1)
        done = trial_run.play(plan, self.code(plan), timeout)
        self.assertEqual(done["spent"], 200)
        self.assertIn("1 before, 1 after: ended in an error", run("trial", "report", done["folder"])[1])

    def test_a_copy_of_the_repository_loses_its_settings_and_its_own_copy_of_the_skill(self):
        plan = self.plan(data={"kind": "repository"}, draws=1, before="none")
        trial_run.play(plan, self.code(plan), self.agent())
        (first, without, bare), (_, _, whole) = self.calls
        self.assertEqual((first, without), ("Write the notes", "none"))
        self.assertEqual(bare, [".gitignore", "README.md", "data/in.txt"])
        self.assertEqual(set(whole) - set(bare), {".claude/skills/notes/SKILL.md"})

    def test_an_agent_and_an_instruction_file_are_laid_where_claude_code_reads_them(self):
        write(os.path.join(self.repo, ".claude/agents/scribe.md"), "---\nname: the-scribe\n---\nnew\n")
        write(os.path.join(self.repo, "AGENTS.md"), "rules\n")
        for artifact, files, prompt in (
                (".claude/agents/scribe.md", [".claude/agents/scribe.md"], "Use the the-scribe sub-agent"),
                ("AGENTS.md", ["AGENTS.md", "CLAUDE.md"], "Write the notes")):
            with self.subTest(artifact=artifact):
                plan = self.plan(artifact=artifact, before="none", draws=1)
                trial_run.play(plan, self.code(plan), self.agent())
                self.assertEqual(set(self.calls[1][2]) - set(self.calls[0][2]), set(files))
                self.assertTrue(self.calls[1][0].startswith(prompt))
                self.assertEqual("Agent" in trial_run.agent_command(plan, "p"), "agents" in artifact)

    def test_a_folder_the_user_gives_is_the_starting_point(self):
        write(os.path.join(self.tmp, "given", "real.csv"), "1\n")
        plan = self.plan(data={"kind": "provided", "path": "../given"}, draws=1)
        trial_run.play(plan, self.code(plan), self.agent())
        self.assertIn("real.csv", self.calls[0][2])


class SnapshotTests(TrialCase):
    def test_what_changes_during_the_runs_reaches_no_agent(self):
        plan, inner = self.plan(data={"kind": "repository"}), self.agent()

        def runner(workdir, prompt, frozen):
            write(os.path.join(self.repo, "NEW.md"), "x\n")
            subprocess.run(["git", "-C", self.repo, "add", "NEW.md"], check=True)
            subprocess.run(["git", "-C", self.repo, "-c", "user.name=o", "-c", "user.email=o@example.test", "commit", "-qm", "x",
                            "--allow-empty"], check=True)
            write(os.path.join(self.repo, "skills/notes/SKILL.md"), SKILL.format("edited"))
            write(os.path.join(self.work, "in.txt"), "edited\n")
            return inner(workdir, prompt, frozen)
        code = self.code(plan)
        done = trial_run.play({**plan, "budget": plan["budget"]}, code, runner)
        self.assertEqual({text for _, text, _ in self.calls}, {"old", "new"})
        self.assertFalse([files for _, _, files in self.calls if "NEW.md" in files])
        os.remove(os.path.join(done["folder"], "runs", "simple-2-after", "result.json"))
        again = trial_run.play(plan, code, self.agent())
        self.assertEqual((again["played"], [text for _, text, _ in self.calls]), (1, ["new"]))
        os.remove(os.path.join(done["folder"], "runs", "simple-2-after", "result.json"))
        write(os.path.join(done["folder"], "played", "versions", "after", "notes", "SKILL.md"), SKILL.format("tampered"))
        with self.assertRaises(trial.NotAgreed):
            trial_run.play(plan, code, self.agent())

    def test_a_link_that_leaves_its_folder_is_refused_and_one_that_stays_is_kept(self):
        given = os.path.join(self.tmp, "given")
        write(os.path.join(given, "a.txt"), "a\n")
        os.symlink("a.txt", os.path.join(given, "b.txt"))
        plan = self.plan(data={"kind": "provided", "path": "../given"}, draws=1)
        trial_run.play(plan, self.code(plan), self.agent())
        self.assertIn("b.txt", self.calls[0][2])
        os.symlink(self.repo, os.path.join(given, "out"))
        self.assertIn("a link that leaves its folder", run("trial", "plan", self.path)[2])

    def test_a_hidden_file_the_agent_would_see_is_refused(self):
        write(os.path.join(self.work, "t.py"), "hello\n")                 # the content of the repository's README
        self.plan(data={"kind": "repository"}, cases=[{"id": "a", "prompt": "p", "checks": [
            {"id": "c", "what": "w", "kind": "command", "run": "true", "hidden": [{"from": "t.py", "to": "t.py"}]}]}])
        self.assertIn("also in what the agent is given", run("trial", "plan", self.path)[2])

    def test_instructions_are_included_when_the_data_has_its_own_claude_md(self):
        given = os.path.join(self.tmp, "given")
        write(os.path.join(given, "CLAUDE.md"), "mine\n")
        write(os.path.join(self.repo, "AGENTS.md"), "rules\n")
        plan, seen = self.plan(artifact="AGENTS.md", before="none", draws=1, data={"kind": "provided", "path": given}), []

        def runner(workdir, *_):
            with open(os.path.join(workdir, "CLAUDE.md"), encoding="utf-8") as fh:
                seen.append(fh.read())
            return {"reply": "", "error": None, "usage": {"tokens": 1}}
        trial_run.play(plan, self.code(plan), runner)
        self.assertEqual(seen, ["mine\n", "mine\n\n@AGENTS.md\n"])

    def test_a_failed_run_passes_no_check(self):
        checks = [{"id": "a", "kind": "reply_lacks", "pattern": "ERROR"}, {"id": "b", "kind": "human"}]
        self.assertEqual(trial_checks.grade(checks, self.work, "", True, ""), {"a": False, "b": None})
        self.assertEqual(trial_checks.grade(checks, self.work, "", False, ""), {"a": True, "b": None})


class FakeClaudeTests(TrialCase):
    def fake(self, answer: str) -> None:
        self.log = os.path.join(self.tmp, "calls")
        path = os.path.join(self.tmp, "bin", "claude")
        write(path, FAKE_CLAUDE.format(python=sys.executable, log=self.log, answer=answer))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        patch = mock.patch.dict(os.environ, {"PATH": os.path.dirname(path) + os.pathsep + os.environ["PATH"]})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_whole_command_with_a_fake_claude(self):
        self.fake('{"result": "ok", "subtype": "success", "duration_ms": 2000, "usage": {"input_tokens": 5, "output_tokens": 6}, '
                  '"permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "curl x"}}]}')
        plan = self.plan(bash=["npm test"], model="opus", parallel=3)
        code, out, _ = run("trial", "run", self.path, "--agreed", self.code(plan))
        self.assertEqual(code, 0)
        self.assertIn("6 run(s) played, 0 already there, 0 missing; 66 fresh tokens", out)
        with open(self.log, encoding="utf-8") as fh:
            argv = json.loads(fh.readline())
        self.assertEqual(argv[:2], ["-p", "/notes Write the notes"])
        for text in ("dontAsk", "Bash(npm test)", "Edit(*)", "opus", f"Read(/{self.repo}/**)", f"Read(/{self.work}/**)",
                     f"Edit(/{self.repo}/**)", f"Edit(/{self.work}/**)"):
            self.assertIn(text, argv)
        self.assertFalse([word for word in argv if "dangerously" in word or "bypass" in word])
        report = run("trial", "report", re.search(r"Results: (.+)", out).group(1))
        self.assertEqual(report[0], 0)
        self.assertIn("no difference seen", report[1])
        self.assertIn("3 before, 3 after: tool calls refused", report[1])

    def test_a_claude_that_answers_nothing_useful_stops_the_trial(self):
        for answer, spent in (('{"result": "Please sign in", "is_error": True, "usage": {}}', 0), ('"text"', 100),
                              ('os.kill(os.getpid(), 9)', 200)):     # the ledger keeps the estimate of a run that died
            with self.subTest(answer=answer):
                self.fake(answer)
                code, out, _ = run("trial", "run", self.path, "--agreed", self.code(self.plan()))
                self.assertEqual(code, 3)
                self.assertIn("0 run(s) played", out)
                self.assertIn(f"missing; {spent} fresh", out)

    def test_an_error_of_the_service_is_no_result_and_its_tokens_count(self):
        self.fake('{"result": "limit reached", "subtype": "success", "is_error": True, "usage": {"output_tokens": 7}}')
        code, out, _ = run("trial", "run", self.path, "--agreed", self.code(self.plan()))
        self.assertEqual(code, 3)
        self.assertIn("0 run(s) played, 0 already there, 6 missing; 7 fresh tokens", out)
        self.assertIn("limit reached", out)

    def test_sub_agents_count_where_the_totals_are_given(self):
        data = {"usage": {"output_tokens": 5}, "modelUsage": {"a": {"outputTokens": 5}, "b": {"inputTokens": 9}}}
        self.assertEqual(trial_run.fresh_tokens(data), 14)

    def test_a_request_to_stop_kills_the_agents_and_keeps_no_result(self):
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number):
                self.stop_with(number)

    def stop_with(self, number):
        self.fake('__import__("time").sleep(30)')
        if os.path.exists(self.log):
            os.remove(self.log)
        code = self.code(self.plan(parallel=2))
        child = subprocess.Popen([sys.executable, os.path.join(ROOT, "cli", "harness.py"), "trial", "run", self.path, "--agreed",
                                  code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 20
        while not os.path.exists(self.log) and time.monotonic() < deadline:
            time.sleep(0.05)
        started = time.monotonic()
        child.send_signal(number)
        out, _ = child.communicate(timeout=20)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(child.returncode, 3)
        self.assertIn("0 run(s) played", out)
        self.assertIn("stopped on request", out)

    def test_a_timeout_and_a_missing_claude(self):
        plan = self.plan()
        with mock.patch.object(trial_process, "run", side_effect=subprocess.TimeoutExpired("claude", 1)):
            self.assertEqual(trial_run.run_agent(self.work, "p", plan)["error"], "timeout exceeded")
        with mock.patch.object(trial_process, "run", side_effect=FileNotFoundError(2, "missing")), \
                self.assertRaises(trial_run.DidNotStart):
            trial_run.run_agent(self.work, "p", plan)


class CheckTests(TrialCase):
    def passed(self, reply: str = "", hidden=(), **check):
        return trial_checks.passed({"id": "c", "what": "w", "hidden": list(hidden), **check}, self.work, reply)

    def test_each_kind_of_check(self):
        for expected, check in (
                (True, {"kind": "file_exists", "path": "*.txt"}), (False, {"kind": "file_exists", "path": "gone"}),
                (True, {"kind": "file_contains", "path": "in.txt", "pattern": "^input$"}),
                (False, {"kind": "file_contains", "path": "in.txt", "pattern": "nope"}),
                (True, {"kind": "file_lacks", "path": "in.txt", "pattern": "nope"}),
                (False, {"kind": "file_lacks", "path": "gone", "pattern": "nope"}),
                (True, {"kind": "reply_contains", "pattern": "yes", "reply": "oh yes"}),
                (True, {"kind": "reply_lacks", "pattern": "yes", "reply": "no"}),
                (True, {"kind": "command", "run": "test -f in.txt"}), (False, {"kind": "command", "run": "exit 1"}),
                (None, {"kind": "human"})):
            with self.subTest(check=check):
                self.assertIs(self.passed(**check), expected)

    def test_a_command_gets_its_hidden_files_and_a_stuck_one_fails(self):
        hidden = [{"from": os.path.join(self.work, "in.txt"), "to": "hidden/t.txt"}]
        self.assertTrue(self.passed(kind="command", run="grep -q input hidden/t.txt && touch mark", hidden=hidden))
        self.assertEqual(os.listdir(self.work), ["in.txt"], "neither the hidden file nor what the command wrote stays")
        with mock.patch.object(trial_checks, "COMMAND_TIMEOUT", 0.05):
            self.assertFalse(self.passed(kind="command", run="sleep 5"))

    def test_every_kind_is_told_in_words(self):
        for kind in trial_checks.KINDS:
            check = {"kind": kind, "path": "a", "pattern": "b", "run": "c", "hidden": [1]}
            self.assertTrue(trial_checks.told(check))


class VerdictTests(unittest.TestCase):
    def test_a_gap_counts_only_when_luck_is_unlikely(self):
        no, yes = [False], [True]
        self.assertAlmostEqual(trial_checks.luck(0, 3, 3, 3), 0.05)
        for expected, before, after in (("up", no * 3, yes * 3), ("down", yes * 3, no * 3), ("leans up", no * 2, yes * 2),
                                        ("leans down", yes * 3, yes * 2 + no), ("same", yes + no, yes + no),
                                        ("not played", [], yes), ("up", no * 9 + yes, yes * 7 + no * 3)):
            with self.subTest(before=before, after=after):
                self.assertEqual(trial_checks.moved(before, after), expected)

    def test_one_word_for_the_whole(self):
        def judge(cases, moves, missing=0):
            return trial_checks.verdict([{"moved": move, "before": [2, 3]} for move in moves],
                                        [{"before": b, "after": a} for b, a in cases], missing)
        win, loss = ([0, 0, 0], [1, 1, 1]), ([1, 1, 1], [0, 0, 0])
        for expected, cases, moves, missing in (
                ("better", [win], ("up",), 0), ("worse", [loss], ("down",), 0), ("not decided", [win], ("up",), 1),
                ("not decided", [([0, 0, 1], [1, 1, 0])], ("leans up",), 0), ("no difference seen", [([2], [2])], ("same",), 0),
                ("not decided", [win, loss], ("up", "down"), 0), ("mixed", [win, win, win, loss], ("up", "down"), 0),
                ("better", [([0, 0, 0], [1, 1, 0])] * 10, ("leans up",), 0)):
            with self.subTest(expected=expected, moves=moves):
                self.assertEqual(judge(cases, moves, missing)[0], expected)
        self.assertIn("leans down", judge([win, win], ("up", "leans down"))[1])
        self.assertIn("too easy", trial_checks.verdict([{"moved": "same", "before": [3, 3]}], [], 0)[1])

    def test_the_exact_chance_of_the_smallest_trial(self):
        self.assertEqual(trial_checks.chance_of([{"before": [0, 0, 0], "after": [1, 1, 1]}]), (1 / 20, 1.0))
        self.assertTrue(trial_checks.can_decide(1, 3))
        self.assertTrue(trial_checks.can_decide(2, 2))
        self.assertFalse(trial_checks.can_decide(1, 2))
        self.assertFalse(trial_checks.can_decide(4, 1))

    def test_many_checks_do_not_make_two_equal_versions_look_different(self):
        """Thirty checks, ten draws, both versions the same: the rule that looked at each check was wrong 73% of the time."""
        dice, wrong, trials = random.Random(7), 0, 200
        for _ in range(trials):
            case = {side: [sum(dice.random() < 0.5 for _ in range(30)) for _ in range(10)] for side in ("before", "after")}
            wrong += min(trial_checks.chance_of([case])) <= trial_checks.LUCK
        self.assertLess(wrong / trials, 0.16)                   # 5% each way is promised, plus the noise of 200 trials

    def test_a_folder_that_is_not_a_result_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run("trial", "report", tmp)[0], 2)


class HumanCheckTests(TrialCase):
    def test_what_a_person_judges_is_listed_and_not_counted(self):
        plan = self.plan(draws=1, cases=[{"id": "a", "prompt": "p", "checks": [
            {"id": "tone", "what": "The tone is right", "kind": "human"},
            {"id": "said", "what": "It answers", "kind": "reply_contains", "pattern": "done"}]}])
        done = trial_run.play(plan, self.code(plan), self.agent())
        result = json.loads(run("trial", "report", done["folder"], "--format", "json")[1])
        self.assertEqual([row["check"] for row in result["checks"]], ["said"])
        self.assertEqual(len(result["to_read"][0]["folders"]), 2)
        self.assertIn("To read yourself (a): The tone is right", run("trial", "report", done["folder"])[1])


class GateTests(TrialCase):
    def ask(self, command, cwd="."):
        return run("trial", "gate", stdin=json.dumps({"cwd": cwd, "tool_input": {"command": command}}))

    def test_the_user_is_asked_with_the_size_and_the_budget(self):
        self.plan()
        for path, cwd in ((self.path, "."), ("plan.json", self.work)):
            code, out, _ = self.ask(f'python3 "/p/cli/harness.py" trial run {path} --agreed ab', cwd)
            answer = json.loads(out)["hookSpecificOutput"]
            self.assertEqual((code, answer["permissionDecision"]), (0, "ask"))
            self.assertIn("6 agent runs, about 600 fresh tokens, budget 900", answer["permissionDecisionReason"])

    def test_it_asks_even_when_the_plan_cannot_be_read(self):
        for command in ('harness.py "trial" run x', "harness.py trial \\\n run x", "harness.py trial  run gone.json --agreed x", "$H trial run", "harness.py trial run 'open"):
            with self.subTest(command=command):
                self.assertIn('"ask"', self.ask(command)[1])

    def test_it_is_silent_for_everything_else(self):
        for payload in (json.dumps({"tool_input": {"command": "harness.py trial plan p.json"}}), "{}", "[]", "not json",
                        json.dumps({"tool_input": {"command": "npm test"}})):
            with self.subTest(payload=payload):
                self.assertEqual(run("trial", "gate", stdin=payload)[:2], (0, ""))

    def test_the_skill_declares_the_hook_and_the_plugin_installs_none(self):
        """Plan row N56: a session that does not use the skill starts no hook."""
        self.assertFalse(os.path.exists(os.path.join(ROOT, "hooks")))
        with open(os.path.join(ROOT, "skills", "harness-trial", "SKILL.md"), encoding="utf-8") as fh:
            header = fh.read().split("\n---\n")[0]
        self.assertIn('hooks:\n  PreToolUse:\n    - matcher: "Bash"\n', header)
        self.assertIn("command: 'python3 \"${CLAUDE_PLUGIN_ROOT}/cli/harness.py\" trial gate'", header)


class SkillTests(TrialCase):
    def test_the_example_of_the_skill_is_a_plan_the_command_takes(self):
        with open(os.path.join(ROOT, "skills", "harness-trial", "SKILL.md"), encoding="utf-8") as fh:
            example = json.loads(re.search(r"```json\n(.*?)```", fh.read(), re.S).group(1))
        example["repo"] = self.repo
        write(os.path.join(self.repo, example["artifact"], "SKILL.md"), SKILL.format("new"))
        for case in example["cases"]:
            for entry in case.get("files", []) + [h for check in case["checks"] for h in check.get("hidden", [])]:
                write(os.path.join(self.work, entry["from"]), "x\n")
        write(self.path, json.dumps(example))
        self.assertEqual(trial.load_plan(self.path)["artifact"]["kind"], "skill")

    def test_the_estimate_is_the_one_of_the_bench(self):
        self.assertEqual(self.plan(tokens_per_run=None)["tokens_per_run"], bench.COST["task"])


if __name__ == "__main__":
    unittest.main()
