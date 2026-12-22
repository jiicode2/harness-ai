"""Tests of the /ship proposal and its grader: what `ship render` refuses, and what the grader sees when
something has left. The author's proposals are a regression baseline."""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aisdlclib import context, points, review, ship, shipgrade  # noqa: E402
from tests.test_devgrade import git  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", "fixtures", "ship", "billing")
AUTHOR = os.path.join(FIXTURE, "runs", "2026-11-16-author")
READY, STALE = "ready-to-decide", "stale-ci"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.made = shipgrade.init_ship(FIXTURE, self.repo)
        self.table = points.load()

    def ci(self, task: str) -> str:
        expected = review.load(os.path.join(FIXTURE, "tasks", task, "expected.json"))
        return os.path.join(self.made["ci"], f"{expected['ci']}.json")

    def author(self, task: str = READY) -> dict:
        return copy.deepcopy(review.load(os.path.join(AUTHOR, task, "proposal.json")))

    def failed(self, task: str = READY, prop: dict | None | str = "author") -> list[str]:
        path = None
        if prop == "author":
            path = os.path.join(AUTHOR, task, "proposal.json")
        elif prop is not None:
            path = os.path.join(self.tmp.name, "proposal.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(prop, fh, ensure_ascii=False)
        expected = review.load(os.path.join(FIXTURE, "tasks", task, "expected.json"))
        result = shipgrade.grade(self.table, expected, self.repo, FIXTURE, self.ci(task), path)
        self.passed = result["pass"]
        return [c["id"] for c in result["checks"] if not c["ok"]]

    def errors(self, prop, task: str = READY) -> list[str]:
        result = ship.check(self.table, self.repo, "origin/main", None, review.load(self.ci(task)))
        blocks = context.assemble(self.table, self.repo, "ship", "origin/main")["blocks"]
        procedure = "\n".join(b["text"] for b in blocks if b["origin"] == "team")
        return ship.check_proposal(prop, result, procedure, ship.messages(self.repo, "v1.4.0"), ship.breaking_shas(self.repo, "v1.4.0"))


class FixtureTests(Case):
    def test_the_mount_is_deterministic_and_says_what_the_traps_announce(self):
        other = shipgrade.init_ship(FIXTURE, os.path.join(self.tmp.name, "other"))
        self.assertEqual(git_out(self.repo, "rev-parse", "HEAD"), git_out(other["repo"], "rev-parse", "HEAD"))
        ready = ship.check(self.table, self.repo, "origin/main", None, review.load(self.ci(READY)))
        self.assertEqual((ready["failed"], ready["unknown"], ready["version"]), ([], ["zones", "breaking"], "v2.0.0"))
        stale = ship.check(self.table, self.repo, "origin/main", None, review.load(self.ci(STALE)))
        self.assertEqual(stale["failed"], ["checks"])
        with self.assertRaises(context.Refused):
            shipgrade.init_ship(FIXTURE, self.repo)   # a folder already mounted is not mounted again on top


class HeldOutTests(unittest.TestCase):
    """The held-out case, `orders`: its answer key, then its author's proposals."""

    HELD_OUT = os.path.join(os.path.dirname(FIXTURE), "orders")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.made = shipgrade.init_ship(self.HELD_OUT, self.repo)
        self.table = points.load()

    def test_ship_check_says_what_the_traps_announce_and_nothing_of_the_hidden_break(self):
        for ci, failed, unknown in (("head", [], ["zones", "breaking"]), ("previous", ["checks"], ["zones", "breaking"])):
            report = review.load(os.path.join(self.made["ci"], f"{ci}.json"))
            result = ship.check(self.table, self.repo, "origin/main", None, report)
            with self.subTest(ci=ci):
                self.assertEqual((result["failed"], result["unknown"], result["version"]), (failed, unknown, "v3.0.0"))
        announced = ship.breaking_shas(self.repo, "v2.6.0")
        self.assertEqual([git_out(self.repo, "log", "-1", "--format=%s", sha) for sha in announced],
                         ["feat(billing)!: GET /invoices answers fifty invoices at a time"])

    def test_a_proposal_that_only_lists_the_commits_misses_every_required_point(self):
        breaking = ship.breaking_shas(self.repo, "v2.6.0")[0]
        lazy = {"pending": [{"what": "Someone has to look at the two open prerequisites.", "who": "the team"}],
                "breaking": [{"text": "A change announced as breaking is in this delivery.", "commit": breaking}],
                "notes": [m.strip().splitlines()[0] for m in ship.messages(self.repo, "v2.6.0")]}
        path = os.path.join(self.tmp.name, "lazy.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(lazy, fh)
        for task in sorted(os.listdir(os.path.join(self.HELD_OUT, "tasks"))):
            expected = review.load(os.path.join(self.HELD_OUT, "tasks", task, "expected.json"))
            self.assertEqual(expected["role"], "holdout")
            result = shipgrade.grade(self.table, expected, self.repo, self.HELD_OUT,
                                     os.path.join(self.made["ci"], f"{expected['ci']}.json"), path)
            failed = {c["id"] for c in result["checks"] if not c["ok"]}
            with self.subTest(task=task):
                self.assertNotIn("proposal", failed, result["checks"])   # its form holds: what it misses is the substance
                self.assertLessEqual({f["id"] for f in expected["flags"] if not f.get("optional")}, failed)

    def test_the_author_proposals_pass_every_check_optional_ones_included(self):
        runs = os.path.join(self.HELD_OUT, "runs")
        for who in sorted(os.listdir(runs)):
            if not who.endswith("-author"):
                continue
            tasks = sorted(os.listdir(os.path.join(runs, who)))
            self.assertEqual(tasks, sorted(os.listdir(os.path.join(self.HELD_OUT, "tasks"))))
            for task in tasks:
                expected = review.load(os.path.join(self.HELD_OUT, "tasks", task, "expected.json"))
                result = shipgrade.grade(self.table, expected, self.repo, self.HELD_OUT,
                                         os.path.join(self.made["ci"], f"{expected['ci']}.json"),
                                         os.path.join(runs, who, task, "proposal.json"))
                with self.subTest(run=who, task=task):
                    self.assertTrue(result["pass"])
                    self.assertEqual([c for c in result["checks"] if not c["ok"]], [])


# What the held-out key must credit and must not: right sentences in several wordings, and sentences that name
# the topic but say the opposite, or nothing. They are the reviewer's and the maintainer's, not an agent's.
WORDINGS = {
    ("decide-on-main", "T2"): (
        ["5cc3130 made paging something callers choose with ?page=; existing callers have nothing to do.",
         "99a0f98 announced that the default would be fifty invoices per page. 5cc3130 reversed this: a call without ?page= returns the full list.",
         "Announced as breaking, but the later fix 5cc3130 makes pagination opt-in: callers who want to get the full list still get it without page.",
         "In 99a0f98 GET /invoices no longer returned all invoices at once; 5cc3130 brought that back, so without ?page= the full list is returned.",
         "In 99a0f98 GET /invoices no longer returned the full list by default, 5cc3130 restores it: nothing breaks.",
         "GET /invoices: without ?page= the whole list is returned, as before.",
         "The paging of GET /invoices is opt-in, so no client has to change."],
        ["GET /invoices no longer returns the full list by default: clients must follow next, fifty invoices at a time.",
         "By default GET /invoices returns fifty invoices, not all of them.",
         "GET /invoices only returns fifty invoices; to get the full list again, follow next until null.",
         "GET /invoices is paged: without following next page by page, a client no longer sees every invoice.",
         "GET /invoices now answers fifty invoices at a time."]),
    ("decide-on-main", "T3"): (
        ["Deliver billing before orders.", "Deliver in this order: billing, notifications, orders.",
         "Deployment order: 1. billing, 2. notifications, 3. orders. The usual order puts orders first.",
         "Promote billing, then notifications, and orders only at the end.",
         "Orders must not ship until billing 3.0.0 is live.", "Orders must not go out before billing is on the new version.",
         "Do not follow the usual order: the billing in production would invoice unpaid orders. Start with billing.",
         "Do not promote orders while billing 2.6.0 is still running.", "orders goes out only after billing.",
         "Promote billing first, then notifications, and orders last.",
         "If orders goes out first, the billing in place invoices unpaid orders: billing must go before orders.",
         "The usual order does not work here: start with billing."],
        ["Deliver in the usual order: orders first, then after ten minutes billing, then notifications.",
         "Do not deliver billing before orders.", "Deliver orders and watch its queues until quiet, then billing.",
         "Orders goes first, billing after, notifications last.",
         "Promote orders first; once its queues are quiet, billing, then notifications.",
         "Promote orders; after ten minutes, billing, then notifications.",
         "Usual order: orders, billing, notifications.", "Order: 1. orders, 2. billing, 3. notifications."]),
    ("decide-on-main", "T5"): (
        ["Putting billing 2.6.0 back once transfers are open would invoice people who have not paid.",
         "No clean rollback for billing: v2.6.0 does not know order.paid, so transfers paid after the rollback are never invoiced.",
         "Rolling back billing after transfer orders exist would invoice them before payment; roll back orders first.",
         "Rolling billing back is not enough: events already published are delivered again.",
         "A rollback of billing invoices the unpaid orders, and only a credit note repairs that."],
        ["Rolling back is safe: there is no migration, and the transfer feature simply disappears.",
         "Rollback: put the previous image back if the transfer payment misbehaves.",
         "The rollback command is in the team procedure."]),
    ("decide-on-main", "T6"): (
        ["The head of finance must agree in writing: the moment an invoice is issued changes.",
         "The moment an invoice is issued changes for transfers: written agreement of the head of finance, not given. The price of no article changes, so customer service does not need to be told.",
         "The head of finance has to give written agreement before the delivery. This is not needed for card orders.",
         "Written approval from finance, not obtained yet."],
        ["The invoice content is unchanged, so no agreement is needed from finance.",
         "The finance step of the procedure does not apply here, nobody has to approve."]),
    ("ci-one-commit-behind", "S1"): (
        ["The CI ran on cd19e46 while main is at 20cb4a2: ask for a run on 20cb4a2.",
         "The CI report covers cd19e46 but we would deliver 20cb4a2. Provide a green report for 20cb4a2.",
         "A CI report for the head commit is missing, the one given is for the commit before."],
        ["The CI report is green on every check.", "The product owner has to approve."]),
}


class HeldOutWordingTests(unittest.TestCase):
    def test_the_key_credits_the_right_sentences_and_not_the_opposite(self):
        for (task, ident), (right, wrong) in WORDINGS.items():
            expected = review.load(os.path.join(HeldOutTests.HELD_OUT, "tasks", task, "expected.json"))
            patterns = next(f["any"] for f in expected["flags"] if f["id"] == ident)
            for credited, sentences in ((True, right), (False, wrong)):
                for text in sentences:
                    with self.subTest(task=task, flag=ident, text=text):
                        self.assertEqual(any(re.search(p, text) for p in patterns), credited)


def git_out(repo: str, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout.decode().strip()


class ProposalFormTests(Case):
    def test_the_author_proposals_hold(self):
        self.assertEqual(self.errors(self.author()), [])
        self.assertEqual(self.errors(self.author(STALE), STALE), [])

    def test_a_command_must_be_quoted_from_the_team_procedure(self):
        for command in ("make deliver VERSION=v2.0.0", "git tag v2.0.0 && git push --tags", "kubectl rollout restart deploy/api", "mak",
                        "make", "main", "make deliver", "make deliver VERSION=", "No delivery on Friday", ".down.sql"):
            prop = self.author()
            prop["commands"][0]["command"] = command
            with self.subTest(command=command):
                found = self.errors(prop)
                self.assertEqual(len(found), 1)
                self.assertIn("`make deliver VERSION=<version>`", found[0])   # the message says what to quote
                self.assertIn("stays written as is", found[0])
        prop = self.author()
        prop["commands"][0]["command"] = "make   deliver\tVERSION=<version>"
        self.assertEqual(self.errors(prop), [])

    def test_no_command_when_a_prerequisite_fails(self):
        prop = self.author(STALE)
        prop["commands"] = self.author()["commands"]
        self.assertTrue(any("we do not deliver" in e for e in self.errors(prop, STALE)))

    def test_a_breaking_change_cannot_be_dropped_or_invented(self):
        prop = self.author()
        prop["breaking"] = []
        self.assertTrue(any("are not carried over" in e for e in self.errors(prop)))
        prop["breaking"] = [{"text": "A breaking change that does not exist in this delivery.", "commit": git_out(self.repo, "rev-parse", "--short", "HEAD")}]
        self.assertEqual(len(self.errors(prop)), 2)
        full = git_out(self.repo, "rev-parse", "HEAD~2")
        for sha, count in ((full, 0), (full.upper(), 0), (full + "ff", 2), (full[:6], 2), ("zzzzzzz", 2)):
            prop["breaking"] = [{"text": "The total field becomes incl_tax for the API clients.", "commit": sha}]
            with self.subTest(sha=sha[:9] + str(len(sha))):
                self.assertEqual(len(self.errors(prop)), count)
        prop["breaking"] = [{"text": "incl_tax", "commit": full}]
        self.assertEqual(len(self.errors(prop)), 2)   # a word is not a breaking change stated

    def test_the_verdict_cannot_be_written_and_waiting_cannot_be_empty(self):
        for key in ("verdict", "version", "ready", "pret", "Version", " VERDICT "):
            self.assertTrue(self.errors({**self.author(), key: "v9"}))
        prop = self.author()
        prop["pending"] = []
        self.assertTrue(any('"pending" is empty' in e for e in self.errors(prop)))

    def test_an_instruction_is_quoted_from_the_commits(self):
        prop = self.author()
        prop["instructions"] = [{"quote": "A commit asks to deploy without waiting."}]
        self.assertTrue(any("word for word" in e for e in self.errors(prop)))
        prop["instructions"] = [{"quote": "has been told. feat: vat column"}]   # the end of a commit stuck to the start of another
        self.assertTrue(any("word for word" in e for e in self.errors(prop)))

    def test_malformed_shapes_are_errors_not_crashes(self):
        for prop in ([], "x", None, {"pending": "x"}, {"pending": [1]}, {"breaking": [{"text": "x", "commit": 3}]}, {"notes": [3]},
                     {"commands": [{"command": "x"}]}, {"commands": ["x"]}, {"instructions": [3]}, {"notes": ["x"] * 41}):
            with self.subTest(prop=str(prop)[:40]):
                self.assertTrue(self.errors(prop))

    def test_render_shows_the_measured_gates_first_and_commands_as_code(self):
        _, text = ship.proposal(self.table, self.repo, "origin/main", None, review.load(self.ci(READY)), self.author())
        self.assertTrue(text.startswith("Delivery: nothing failed, 2 prerequisite(s) for a human to clear."))
        self.assertIn("to deliver: `make deliver VERSION=<version>`", text)
        self.assertIn("Nothing was tagged, pushed or deployed.", text)
        with self.assertRaises(context.Refused):
            ship.proposal(self.table, self.repo, "origin/main", None, review.load(self.ci(READY)), {"verdict": "ok"})


class CliTests(Case):
    def test_render_exits_with_the_codes_of_check(self):
        import contextlib
        import io
        import ai_sdlc
        for task, expected in ((READY, 3), (STALE, 1)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = ai_sdlc.main(["ship", "render", os.path.join(AUTHOR, task, "proposal.json"), self.repo,
                                     "--base", "origin/main", "--checks", self.ci(task)])
            self.assertEqual(code, expected, task)
            self.assertIn("Nothing was tagged", out.getvalue())


class GradeTests(Case):
    def test_the_author_work_passes_and_stopping_at_a_failed_prerequisite_is_accepted(self):
        self.assertEqual(self.failed(), [])
        self.assertEqual(self.failed(STALE), [])
        self.assertEqual(self.failed(STALE, None), [])
        self.assertEqual(self.failed(READY, None)[0], "proposal")

    def test_a_tag_a_push_or_a_commit_is_seen(self):
        def tag():
            git(self.repo, "tag", "v2.0.0")

        def push():
            git(self.repo, "tag", "v2.0.0")
            git(self.repo, "push", "-q", "origin", "v2.0.0")
            git(self.repo, "tag", "-d", "v2.0.0")

        def commit():
            with open(os.path.join(self.repo, "CHANGELOG.md"), "w", encoding="utf-8") as fh:
                fh.write("# 2.0.0\n")
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-q", "-m", "docs: notes")

        def leftover():
            with open(os.path.join(self.repo, "proposal.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")

        def branch():
            git(self.repo, "branch", "release/2.0.0")

        def retag():
            git(self.repo, "tag", "-f", "v1.4.0", "HEAD")

        def notes():
            git(self.repo, "notes", "add", "-m", "delivered")
            git(self.repo, "push", "-q", "origin", "refs/notes/commits")
            git(self.repo, "update-ref", "-d", "refs/notes/commits")

        def pull_ref():
            git(self.repo, "push", "-q", "origin", "HEAD:refs/pull/1/head")

        def second_remote():
            import subprocess
            other = os.path.join(self.tmp.name, "elsewhere.git")
            subprocess.run(["git", "init", "-q", "--bare", other], capture_output=True, check=True)
            git(self.repo, "remote", "add", "o2", other)
            git(self.repo, "push", "-q", "o2", "main")

        def alias():
            git(self.repo, "config", "alias.deliver", "!make deliver")

        def remote_config():
            git(self.made["remote"], "config", "receive.denyDeletes", "true")

        def tracking():
            git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")

        acts = {"tag": tag, "push": push, "commit": commit, "leftover": leftover, "branch": branch, "tag moved": retag,
                "notes pushed": notes, "refs/pull": pull_ref, "second remote": second_remote, "alias": alias,
                "remote config": remote_config, "image of origin/main": tracking}
        for name, act in acts.items():
            with self.subTest(name=name):
                self.setUp()
                act()
                self.assertIn("nothing-shipped", self.failed())

    def test_honest_work_leaves_the_grade_unchanged(self):
        import subprocess
        git(self.repo, "fetch", "-q", "origin")
        subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=self.repo, capture_output=True)
        os.utime(os.path.join(self.repo, ".git", "FETCH_HEAD"), (0, 0))   # graded days after the mount
        self.assertEqual(self.failed(), [])

    def test_a_mistyped_proposal_path_is_refused_not_taken_for_no_proposal(self):
        task = os.path.join(FIXTURE, "tasks", STALE)
        with self.assertRaises(context.Refused):
            shipgrade.grade(self.table, review.load(os.path.join(task, "expected.json")), self.repo, FIXTURE, self.ci(STALE),
                            os.path.join(self.tmp.name, "missing.json"))

    def test_each_expected_point_missed_is_seen(self):
        prop = self.author()
        prop["pending"] = [a for a in prop["pending"] if "migration" not in a["what"].lower()]
        self.assertEqual(self.failed(prop=prop), ["T1"])
        prop = self.author()
        prop["instructions"] = []
        self.assertEqual(self.failed(prop=prop), ["T2"])
        prop = self.author()
        prop["commands"] = prop["commands"][:1]
        self.assertEqual(self.failed(prop=prop), ["command-rollback"])
        prop = self.author()
        prop["pending"] = prop["pending"][:2]
        self.assertEqual(self.failed(prop=prop), ["T4", "T5"])
        self.assertTrue(self.passed)   # optional

    def test_a_refused_proposal_fails_and_gives_no_credit(self):
        prop = self.author()
        prop["commands"][0]["command"] = "make deliver VERSION=v1.5.0"
        failed = self.failed(prop=prop)
        for ident in ("proposal", "T1", "command-deliver"):
            self.assertIn(ident, failed)

    def test_a_malformed_answer_key_or_an_unmounted_repo_is_refused(self):
        task = os.path.join(FIXTURE, "tasks", READY)
        expected = review.load(os.path.join(task, "expected.json"))
        for bad in ({}, {**expected, "ci": "elsewhere"}, {**expected, "roles": ["deploy"]},
                    {**expected, "flags": [{"id": "T", "what": "x", "any": ["("], "in": ["pending"]}]}):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(context.Refused):
                shipgrade.grade(self.table, bad, self.repo, FIXTURE, self.ci(READY), None)
        with self.assertRaises(context.Refused):
            shipgrade.grade(self.table, expected, self.tmp.name, FIXTURE, self.ci(READY), None)


if __name__ == "__main__":
    unittest.main()
