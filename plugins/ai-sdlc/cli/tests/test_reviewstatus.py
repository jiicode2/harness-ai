"""Tests of the review as a commit status: it is posted only for a review bound to the head commit of an open
pull request and to its diff, never over a red status without saying so, and a new push is followed by a
delta review or carried over only where that is sound. The forge is a fake `gh`."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_sdlc  # noqa: E402
from aisdlclib import context, points, reviewcomment, reviewstatus  # noqa: E402
from aisdlclib.context import Refused  # noqa: E402
from tests.test_context import RepoCase, git, write  # noqa: E402


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ai_sdlc.main(argv)
    return code, out.getvalue(), err.getvalue()


class Case(RepoCase):
    """A pull request `work` of one commit over main, on github.com/acme/app, and a `gh` that answers from files."""

    def setUp(self):
        super().setUp()
        git(self.repo, "remote", "add", "origin", "https://github.com/acme/app.git")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        git(self.repo, "checkout", "-q", "-b", "work")
        self.commit("app.py", "a = 1\nb = 2\n")
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        self.calls = os.path.join(self.bin.name, "calls")
        self.addCleanup(setattr, context, "GH", context.GH)
        script = "\n".join([
            '#!/bin/sh', 'here=$(dirname "$0")', 'echo "$*" >> "$here/calls"', 'for last; do :; done',
            'case "$last" in',
            '  */commits/*/pulls) cat "$here/pulls.json";;',
            '  */pulls/[0-9]*) cat "$here/pull.json";;',
            '  */commits/*/status*) sha=${last#*/commits/}; sha=${sha%%/*};'
            ' if [ -f "$here/statuses-$sha.json" ]; then cat "$here/statuses-$sha.json"; else echo "{\\"statuses\\": []}"; fi;;',
            '  */statuses/*) cat > "$here/posted.json"; if [ -f "$here/refuse" ]; then cat "$here/refuse"; exit 1; fi; echo "{}";;',
            '  *) echo "gh: unexpected $last" >&2; exit 1;;', 'esac', ''])
        write(self.bin.name, "gh", script)
        os.chmod(os.path.join(self.bin.name, "gh"), 0o755)
        context.GH = os.path.join(self.bin.name, "gh")
        self.pull()

    def sha(self, ref: str = "HEAD") -> str:
        return git(self.repo, "rev-parse", ref)

    def a_pull(self, base: str = "main", tip: str | None = None, sha: str | None = None, state: str = "open") -> dict:
        return {"state": state, "head": {"sha": sha or self.sha()}, "base": {"ref": base, "sha": tip or self.sha("origin/main")}}

    def pull(self, *pulls: dict, **one) -> None:
        write(self.bin.name, "pulls.json", json.dumps(list(pulls) or [self.a_pull(**one)]))

    def statuses(self, sha: str, *found: tuple[str, str]) -> None:
        """The combined status the forge gives for a commit: the latest of each context, so of the
        (state, description) pairs of context `review`, given newest first, the first alone."""
        listed = [{"context": "verify", "state": "success", "description": "ci"}]
        listed += [{"context": "review", "state": state, "description": description} for state, description in found[:1]]
        write(self.bin.name, f"statuses-{sha}.json", json.dumps({"state": "success", "statuses": listed}))

    def patch(self) -> str:
        return reviewstatus.patch_id(self.repo, reviewstatus.fork_point(self.repo, "main"))

    def review(self, *findings: dict, **over) -> dict:
        return {"base": "main", "patch": self.patch(), "not_verified": ["the tests were not run"], "findings": list(findings), **over}

    def finding(self, severity: str = "should-fix", where: str = "app.py:2") -> dict:
        return {"severity": severity, "location": where, "point": "Correctness", "expected": "an error is raised",
                "observed": "it is swallowed", "suggestion": "raise the error again"}

    def posted(self) -> dict | None:
        path = os.path.join(self.bin.name, "posted.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def said(self) -> str:
        with open(self.calls, encoding="utf-8") as fh:
            return fh.read()

    def green(self, sha: str, what: str = "1 finding, 0 blocking") -> str:
        start = reviewstatus.fork_point(self.repo, "main")
        return f"ai-sdlc review: {what} · base {start[:7]} · patch {reviewstatus.patch_id(self.repo, start, sha)[:12]}"


class PostTests(Case):
    def test_an_accepted_review_is_posted_green_on_the_head_commit(self):
        result = reviewstatus.post_review(self.repo, "main", self.review(self.finding()))
        self.assertTrue(result["posted"])
        sent = self.posted()
        self.assertEqual((sent["state"], sent["context"]), ("success", "review"))
        self.assertRegex(sent["description"], r"\Aai-sdlc review: 1 finding, 0 blocking · base [0-9a-f]{7} · patch [0-9a-f]{12} · into main\Z")
        self.assertIn(f"repos/acme/app/commits/{self.sha()}/status?per_page=100", self.said())
        self.assertIn(f"--method POST --hostname github.com --input - repos/acme/app/statuses/{self.sha()}", self.said())

    def test_a_blocking_finding_is_posted_red(self):
        result = reviewstatus.post_review(self.repo, "main", self.review(self.finding("blocking"), self.finding()))
        self.assertEqual((result["state"], self.posted()["state"]), ("failure", "failure"))
        self.assertIn("2 findings, 1 blocking", self.posted()["description"])

    def test_a_review_of_another_diff_or_without_its_patch_is_refused_and_nothing_is_sent(self):
        stale = self.review(self.finding())
        self.commit("app.py", "a = 1\nb = 3\n")
        self.pull()
        for data in (stale, {key: value for key, value in stale.items() if key != "patch"}):
            with self.subTest(patch=data.get("patch")), self.assertRaises(Refused) as refused:
                reviewstatus.post_review(self.repo, "main", data)
            self.assertIn("review prepare", str(refused.exception))
        self.assertIsNone(self.posted())

    def test_an_empty_review_that_says_nothing_of_what_it_did_not_check_is_refused(self):
        with self.assertRaises(Refused):
            reviewstatus.post_review(self.repo, "main", self.review(not_verified=[]))
        for blank in ([""], [" "], None):
            with self.subTest(not_verified=blank), self.assertRaises(Refused):
                reviewstatus.post_review(self.repo, "main", self.review(not_verified=blank))
        self.assertIsNone(self.posted())
        self.assertTrue(reviewstatus.post_review(self.repo, "main", self.review())["posted"])

    def test_a_dirty_tree_a_commit_without_an_open_pull_request_or_another_forge_are_refused(self):
        write(self.repo, "untracked.txt", "x\n")
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("uncommitted", str(refused.exception))
        os.remove(os.path.join(self.repo, "untracked.txt"))
        for pulls in ([], [self.a_pull(state="closed")], [self.a_pull(sha="0" * 40)]):
            write(self.bin.name, "pulls.json", json.dumps(pulls))
            with self.subTest(pulls=pulls), self.assertRaises(Refused) as refused:
                reviewstatus.post_review(self.repo, "main", self.review())
            self.assertIn("not the head of an open pull request", str(refused.exception))
        self.pull()
        git(self.repo, "remote", "set-url", "origin", "git@forge.example.com:acme/app.git")
        os.remove(self.calls)
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("github.com", str(refused.exception))
        self.assertFalse(os.path.exists(self.calls))          # no request left for another forge
        self.assertIsNone(self.posted())

    def test_a_base_chosen_to_shrink_the_diff_is_refused(self):
        self.commit("app.py", "a = 1\nb = 2\nc = 3\n")
        self.pull()
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "HEAD~1", self.review(self.finding(where="app.py:3")))
        self.assertIn("merges into main", str(refused.exception))
        self.pull(base="release", tip="1" * 40)
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("not fetched", str(refused.exception))
        self.pull(base="main", tip=None)
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")      # a stale or moved local ref
        self.pull(tip=self.sha("main"))                                         # the forge's own base decides
        with self.assertRaises(Refused):
            reviewstatus.post_review(self.repo, "origin/main", self.review(self.finding(where="app.py:3")))
        self.assertIsNone(self.posted())

    def test_a_commit_that_heads_two_pull_requests_is_posted_only_if_the_base_is_the_base_of_both(self):
        first = self.sha()
        git(self.repo, "branch", "near", first)
        self.commit("app.py", "a = 1\nb = 2\nc = 3\n")
        self.pull(self.a_pull(base="near", tip=first), self.a_pull())
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "near", {**self.review(self.finding(where="app.py:3")),
                                                         "patch": reviewstatus.patch_id(self.repo, first)})
        self.assertIn("several open pull requests", str(refused.exception))
        self.assertIsNone(self.posted())
        self.pull(self.a_pull(), self.a_pull())
        self.assertTrue(reviewstatus.post_review(self.repo, "main", self.review())["posted"])

    def test_a_change_of_indentation_alone_is_another_diff(self):
        self.commit("app.py", "if a:\n    b = 2\n    c = 3\n")
        first = self.sha()
        stale = self.review()
        self.statuses(first, ("success", self.green(first)))
        self.commit("app.py", "if a:\n    b = 2\nc = 3\n")
        self.pull()
        for call in (lambda: reviewstatus.post_review(self.repo, "main", stale), lambda: reviewstatus.carry(self.repo, "main", first)):
            with self.assertRaises(Refused):
                call()
        self.assertIsNone(self.posted())

    def test_a_list_of_statuses_that_was_cut_is_not_read_as_no_status(self):
        others = [{"context": "ci", "state": "success", "description": str(n)} for n in range(reviewstatus.PAGE)]
        write(self.bin.name, f"statuses-{self.sha()}.json", json.dumps({"statuses": others}))
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("cannot be read in full", str(refused.exception))
        write(self.bin.name, f"statuses-{self.sha()}.json", json.dumps([{"context": "review", "state": "failure"}]))
        with self.assertRaises(Refused):
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIsNone(self.posted())

    def test_the_status_says_when_the_command_that_judges_is_part_of_the_change(self):
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        self.commit("tools/cli/aisdlclib/x.py", "x = 1\n")
        self.pull()
        inside = os.path.join(self.repo, "tools", "cli", "aisdlclib", "reviewstatus.py")
        with unittest.mock.patch.object(reviewstatus, "__file__", inside):
            reviewstatus.post_review(self.repo, "main", self.review())
            self.assertIn("validator changed", self.posted()["description"])
            again = self.sha()
            self.statuses(again, ("success", self.posted()["description"]))
            git(self.repo, "commit", "-q", "--amend", "-m", "reworded")
            self.pull()
            reviewstatus.carry(self.repo, "main", again)
            self.assertIn("validator changed", self.posted()["description"])
        reviewstatus.post_review(self.repo, "main", self.review())          # the command lives elsewhere
        self.assertNotIn("validator changed", self.posted()["description"])

    def test_a_red_status_is_not_turned_green_on_the_same_commit_without_saying_so(self):
        self.statuses(self.sha(), ("failure", self.green(self.sha(), "1 finding, 1 blocking")))
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("--supersede", str(refused.exception))
        self.assertIsNone(self.posted())
        result = reviewstatus.post_review(self.repo, "main", self.review(), supersede=True)
        self.assertTrue(result["posted"])
        self.assertIn("over a failure", self.posted()["description"])
        reviewstatus.post_review(self.repo, "main", self.review(self.finding("blocking")))    # red over red needs no flag
        self.assertEqual(self.posted()["state"], "failure")

    def test_a_forge_that_does_not_answer_or_refuses_is_said_not_passed_over(self):
        write(self.bin.name, "refuse", json.dumps({"message": "Resource not accessible"}))
        result = reviewstatus.post_review(self.repo, "main", self.review())
        self.assertFalse(result["posted"])
        self.assertIn("Resource not accessible", result["reason"])
        context.GH = os.path.join(self.bin.name, "no-such-gh")
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.review())
        self.assertIn("gh is not installed", str(refused.exception))

    def test_the_description_fits_the_forge_and_says_when_the_judge_itself_changed(self):
        self.assertLessEqual(len(reviewstatus._describe("7 findings, 7 blocking", "a" * 40, "b" * 40,
                                                        ["delta since " + "c" * 7, "over a failure", "validator changed"] * 3)), 140)
        notes = ["delta since " + "c" * 7, "over a failure", "validator changed"]
        for target in ("main", "release/2026-12-customer-portal-x"):       # the notes are whole, the branch gives way
            said = reviewstatus._describe("999 findings, 999 blocking", "a" * 40, "b" * 40, notes, target)
            self.assertLessEqual(len(said), 140)
            self.assertIn(" · ".join(notes), said)
            self.assertFalse(said.endswith((" ", "·")), said)
            self.assertTrue(reviewstatus._DESCRIPTION.match(said), said)
        self.assertTrue(reviewstatus._describe("0 findings, 0 blocking", "a" * 40, "b" * 40, [], "main").endswith("· into main"))
        self.assertFalse(reviewstatus._own_code_changed(self.repo, reviewstatus.fork_point(self.repo, "main")))
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
        code, out = context._git(here, "rev-parse", "--verify", "--quiet", "HEAD~1^{commit}")
        if code == 0:      # in this repository the command is part of what a pull request can change
            self.assertIsInstance(reviewstatus._own_code_changed(here, out.decode().strip()), bool)


class SinceTests(Case):
    def setUp(self):
        super().setUp()
        self.first = self.sha()
        self.statuses(self.first, ("success", self.green(self.first)))
        self.commit("app.py", "a = 1\nb = 2\nc = 3\n")
        self.pull()

    def delta(self, *findings: dict, **over) -> dict:
        return self.review(*findings, since=self.first, **over)

    def test_the_review_and_the_command_name_the_same_commit_to_start_from(self):
        middle = self.sha()
        self.statuses(middle, ("success", self.green(middle)))
        self.commit("app.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
        self.pull()
        for data, since in ((self.review(since=middle), self.first), (self.review(), self.first), (self.delta(), None)):
            with self.subTest(since=since), self.assertRaises(Refused):
                reviewstatus.post_review(self.repo, "main", data, since=since)
        self.assertIsNone(self.posted())

    def test_a_delta_does_not_pass_over_a_red_commit_in_between(self):
        middle = self.sha()
        self.commit("app.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
        self.pull()
        self.assertTrue(reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)["posted"])
        os.remove(os.path.join(self.bin.name, "posted.json"))
        self.statuses(middle, ("failure", self.green(middle, "1 finding, 1 blocking")))
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)
        self.assertIn(f"{middle[:7]}, between", str(refused.exception))
        self.assertIn("carries a red", str(refused.exception))
        self.assertIsNone(self.posted())

    def test_what_was_added_to_a_green_commit_is_reviewed_alone_and_the_status_says_so(self):
        result = reviewstatus.post_review(self.repo, "main", self.delta(self.finding(where="app.py:1")), since=self.first[:10])
        self.assertTrue(result["posted"])
        self.assertIn(f"delta since {self.first[:7]}", self.posted()["description"])

    def test_a_delta_is_refused_over_a_red_status_a_hand_made_one_or_none(self):
        for found in ((("failure", self.green(self.first)),), (("success", "looks good to me"),), ()):
            self.statuses(self.first, *found)
            with self.subTest(found=found), self.assertRaises(Refused) as refused:
                reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)
            self.assertIn("A full review", str(refused.exception))
        self.statuses(self.first, ("success", self.green(self.first)), ("failure", self.green(self.first)))   # the forge keeps the newest
        self.assertTrue(reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)["posted"])
        self.statuses(self.first, ("failure", self.green(self.first)), ("success", self.green(self.first)))
        with self.assertRaises(Refused):
            reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)

    def test_a_delta_is_refused_from_the_head_itself_a_stranger_or_across_a_merge(self):
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.delta(), since="HEAD")
        self.assertIn("itself", str(refused.exception))
        git(self.repo, "checkout", "-q", "-b", "side", "main")
        self.commit("side.py", "s = 1\n")
        side = self.sha()
        git(self.repo, "checkout", "-q", "work")
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.delta(), since=side)
        self.assertIn("not an ancestor", str(refused.exception))
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
        self.pull()
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)
        self.assertIn("a merge lies between", str(refused.exception))
        for bad in ("--upload-pack=x", "no-such-ref"):
            with self.subTest(since=bad), self.assertRaises(Refused):
                reviewstatus.post_review(self.repo, "main", self.delta(), since=bad)

    def test_a_delta_from_a_commit_reviewed_against_another_base_is_refused(self):
        self.statuses(self.first, ("success", "ai-sdlc review: 0 findings, 0 blocking · base 0000000 · patch 000000000000"))
        with self.assertRaises(Refused) as refused:
            reviewstatus.post_review(self.repo, "main", self.delta(), since=self.first)
        self.assertIn("another base", str(refused.exception))


class CarryTests(Case):
    def test_the_same_patch_on_a_new_commit_keeps_its_green_status_without_a_review(self):
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "commit", "-q", "--amend", "-m", "a better message")
        self.pull()
        result = reviewstatus.carry(self.repo, "main", first)
        self.assertTrue(result["posted"])
        self.assertEqual(self.posted()["state"], "success")
        self.assertIn(f"carried from {first[:7]}", self.posted()["description"])
        self.statuses(self.sha(), ("success", self.posted()["description"]))      # a carried status carries again
        again = self.sha()
        git(self.repo, "commit", "-q", "--amend", "-m", "and again")
        self.pull()
        self.assertTrue(reviewstatus.carry(self.repo, "main", again)["posted"])

    def test_a_merge_of_the_base_that_leaves_the_patch_as_it_was_is_carried(self):
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "checkout", "-q", "main")
        self.commit("other.py", "o = 1\n")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        git(self.repo, "checkout", "-q", "work")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge main", "main")
        self.pull()
        self.assertTrue(reviewstatus.carry(self.repo, "main", first)["posted"])

    def test_known_limit_a_red_status_does_not_follow_a_reworded_commit(self):
        """Pins what the module says it does not hold: the day this is closed, this test says so."""
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded once")
        self.statuses(self.sha(), ("failure", self.green(first, "1 finding, 1 blocking")))
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded twice")
        self.pull()
        self.assertTrue(reviewstatus.carry(self.repo, "main", first)["posted"])

    def test_the_identifier_holds_across_a_move_of_the_base_and_not_across_an_indentation(self):
        def named() -> str:
            return reviewstatus.patch_id(self.repo, git(self.repo, "merge-base", "main", "HEAD"))
        lines = [f"line {n}" for n in range(1, 21)]
        git(self.repo, "checkout", "-q", "main")
        self.commit("long.py", "\n".join(lines) + "\n", "a long file")
        git(self.repo, "checkout", "-q", "work")
        git(self.repo, "rebase", "-q", "main")
        self.commit("long.py", "\n".join(lines[:-1] + ["if x:", "    y = 1"]) + "\n", "change its end")
        before = named()
        self.assertRegex(before, r"\A[0-9a-f]{40}\Z")
        git(self.repo, "checkout", "-q", "main")
        self.commit("long.py", "\n".join(["above", "above too"] + lines) + "\n", "the base moves the lines down")
        git(self.repo, "checkout", "-q", "work")
        git(self.repo, "rebase", "-q", "main")
        self.assertEqual(named(), before)            # other blobs, other line numbers, the same change
        self.commit("long.py", "\n".join(["above", "above too"] + lines[:-1] + ["if x:", "y = 1"]) + "\n", "dedent")
        self.assertNotEqual(named(), before)

    def test_the_identifier_follows_a_file_git_shows_no_text_of_and_not_the_configuration_of_who_runs_it(self):
        def named() -> str:
            return reviewstatus.patch_id(self.repo, git(self.repo, "merge-base", "main", "HEAD"))
        write(self.repo, ".gitattributes", "*.lock -diff\n")
        with open(os.path.join(self.repo, "x.bin"), "wb") as out:
            out.write(b"a\0b1")
        self.commit("deps.lock", "dep==1.0\n", "a binary file and a lockfile")
        first = named()
        with open(os.path.join(self.repo, "x.bin"), "wb") as out:
            out.write(b"a\0b2")
        self.commit("deps.lock", "dep==1.0\n", "the binary file changes")
        second = named()
        self.assertNotEqual(second, first)
        self.commit("deps.lock", "dep==6.6.6\n", "the lockfile changes")
        third = named()
        self.assertNotEqual(third, second)
        for key, value in (("diff.noprefix", "true"), ("diff.context", "5"), ("diff.renames", "false"), ("diff.algorithm", "patience")):
            git(self.repo, "config", key, value)
        self.assertEqual(named(), third)

    def test_a_changed_patch_a_red_or_hand_made_status_and_a_red_head_are_not_carried(self):
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        self.commit("app.py", "a = 1\nb = 2\nc = 3\n")
        self.pull()
        with self.assertRaises(Refused) as refused:
            reviewstatus.carry(self.repo, "main", first)
        self.assertIn("the patch changed", str(refused.exception))
        git(self.repo, "reset", "-q", "--hard", first)
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded")
        self.pull()
        for found in ((("failure", self.green(first)),), (("success", "fine by me"),), ()):
            self.statuses(first, *found)
            with self.subTest(found=found), self.assertRaises(Refused) as refused:
                reviewstatus.carry(self.repo, "main", first)
            self.assertIn("nothing to carry", str(refused.exception))
        self.statuses(first, ("success", self.green(first)))
        self.statuses(self.sha(), ("failure", self.green(first)))
        with self.assertRaises(Refused) as refused:
            reviewstatus.carry(self.repo, "main", first)
        self.assertIn("red", str(refused.exception))
        for bad in ("HEAD", "--all", "no-such-ref"):
            with self.subTest(earlier=bad), self.assertRaises(Refused):
                reviewstatus.carry(self.repo, "main", bad)
        self.assertIsNone(self.posted())


class PrepareTests(Case):
    def test_the_folder_holds_the_diff_the_checklist_and_the_patch_the_review_carries_back(self):
        made = reviewstatus.prepare(points.load(), self.repo, "main")
        self.addCleanup(__import__("shutil").rmtree, made["folder"], True)
        self.assertFalse(os.path.realpath(made["folder"]).startswith(os.path.realpath(self.repo) + os.sep))
        with open(made["files"]["diff"], encoding="utf-8") as fh:
            self.assertIn("+b = 2", fh.read())
        with open(made["files"]["checklist"], encoding="utf-8") as fh:
            self.assertTrue(fh.read().strip())
        with open(made["files"]["manifest"], encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertEqual((manifest["head"], manifest["patch"]), (self.sha(), self.patch()))
        self.assertIn(manifest["patch"], reviewstatus.render_prepare_md(made))
        self.assertNotIn("delta", made["files"])

    def test_with_since_it_also_writes_what_was_added(self):
        first = self.sha()
        self.commit("app.py", "a = 1\nb = 2\nc = 3\n")
        made = reviewstatus.prepare(points.load(), self.repo, "main", since=first)
        self.addCleanup(__import__("shutil").rmtree, made["folder"], True)
        with open(made["files"]["delta"], encoding="utf-8") as fh:
            delta = fh.read()
        self.assertIn("+c = 3", delta)
        self.assertNotIn("+b = 2", delta)
        self.assertEqual(made["since"], first)
        self.assertIn(first, reviewstatus.render_prepare_md(made))
        made_here = lambda: {name for name in os.listdir(tempfile.gettempdir()) if name.startswith("ai-sdlc-review-")}
        before = made_here()
        for bad in ("", "HEAD", "no-such-ref"):
            with self.subTest(since=bad), self.assertRaises(Refused):
                reviewstatus.prepare(points.load(), self.repo, "main", since=bad)
        self.assertEqual(made_here(), before)       # a refusal leaves no folder behind

    def test_uncommitted_changes_and_an_empty_diff_are_refused(self):
        write(self.repo, "app.py", "a = 9\n")
        with self.assertRaises(Refused) as refused:
            reviewstatus.prepare(points.load(), self.repo, "main")
        self.assertIn("uncommitted", str(refused.exception))
        git(self.repo, "checkout", "-q", "--", "app.py")
        git(self.repo, "checkout", "-q", "main")
        with self.assertRaises(Refused):
            reviewstatus.prepare(points.load(), self.repo, "main")


class CliTests(Case):
    def file(self, data: dict) -> str:
        path = os.path.join(self.bin.name, "review.json")
        write(self.bin.name, "review.json", json.dumps(data))
        return path

    def test_render_with_status_prints_the_review_and_what_was_posted(self):
        code, out, _ = run(["review", "render", self.file(self.review(self.finding())), self.repo, "--base", "main", "--status"])
        self.assertEqual(code, 0)
        self.assertIn("app.py", out)
        self.assertIn(f"Status `review` posted on {self.sha()[:7]} of acme/app: success", out)
        code, out, _ = run(["review", "render", self.file(self.review()), self.repo, "--base", "main", "--status", "--format", "json"])
        self.assertEqual((code, json.loads(out)["status"]["state"]), (0, "success"))

    def test_without_the_flag_nothing_is_asked_of_the_forge(self):
        code, out, _ = run(["review", "render", self.file(self.review(self.finding())), self.repo, "--base", "main"])
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.calls))
        for flag in (["--since", "HEAD~1"], ["--supersede"]):
            code, out, err = run(["review", "render", self.file(self.review()), self.repo, "--base", "main", *flag])
            self.assertEqual((code, out), (2, ""))
            self.assertIn("--status", err)

    def test_a_refusal_exits_2_with_nothing_posted_and_a_forge_that_refuses_exits_3_with_the_review(self):
        code, out, err = run(["review", "render", self.file(self.review(patch="0" * 40)), self.repo, "--base", "main", "--status"])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("review prepare", err)
        self.assertIsNone(self.posted())
        write(self.bin.name, "refuse", "not json")
        code, out, _ = run(["review", "render", self.file(self.review(self.finding())), self.repo, "--base", "main", "--status"])
        self.assertEqual(code, 3)
        self.assertIn("app.py", out)
        self.assertIn("NOT posted", out)

    def test_prepare_and_carry_from_the_command_line(self):
        code, out, _ = run(["review", "prepare", self.repo, "--base", "main", "--format", "json"])
        made = json.loads(out)
        self.addCleanup(__import__("shutil").rmtree, made["folder"], True)
        self.assertEqual((code, made["patch"]), (0, self.patch()))
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded")
        self.pull()
        code, out, _ = run(["review", "carry", first, self.repo, "--base", "main"])
        self.assertEqual(code, 0)
        self.assertIn("carried from", out)
        write(self.bin.name, "refuse", "{}")
        self.assertEqual(run(["review", "carry", first, self.repo, "--base", "main"])[0], 3)


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))


class ThisRepositoryTests(unittest.TestCase):
    def workflows(self) -> dict[str, str]:
        found = {}
        for folder in (".github", ".forgejo"):
            here = os.path.join(ROOT, folder, "workflows")
            for name in sorted(os.listdir(here)):
                with open(os.path.join(here, name), encoding="utf-8") as fh:
                    found[f"{folder}/workflows/{name}"] = "\n".join(
                        line for line in fh.read().splitlines() if not line.lstrip().startswith("#"))
        return found

    def test_no_workflow_of_this_repository_can_stand_for_the_review_status(self):
        """A required status is matched by name: a job named `review`, or a job allowed to write statuses, would
        satisfy it from the pipeline. A workflow that names no permissions takes the repository's default, which
        may be write: each one names them, at the top. Holds for the workflows merged into main, not for a pull
        request that rewrites its own."""
        for name, code in self.workflows().items():
            with self.subTest(workflow=name):
                self.assertNotRegex(code, r"(?m)^\s*(name:\s*)?[\"']?review[\"']?\s*:?\s*$")
                self.assertRegex(code, r"(?m)^permissions:\s*\n  contents: read\n(?!  )")   # top level: read the code, nothing else
                self.assertNotRegex(code, r"permissions[\"']?\s*:\s*[\"']?(?:write-all|read-all)")
                self.assertNotRegex(code, r"(?m)^\s*permissions[\"']?\s*:\s*\{")              # the inline form is not read here
                wrote = re.findall(r"(?m)^\s+[\"']?([\w-]+)[\"']?\s*:\s*[\"']?write[\"']?\s*$", code)
                self.assertEqual(wrote, ["statuses"] if name == ".github/workflows/review-status.yml" else [])

    def test_the_workflow_that_posts_the_status_runs_the_default_branch_and_nothing_of_the_pull_request(self):
        """The shape of the file is held whole, since what it must not do has too many spellings to list: the
        actions it uses, what each checkout is given, every value GitHub writes into it, and the first word of
        every shell line."""
        code = self.workflows()[".github/workflows/review-status.yml"]
        trigger = code.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(trigger.split(), ["issue_comment:", "types:", "[created]"])     # so the file run is the default branch's
        self.assertEqual(re.findall(r"(?m)^  (\S+):\s*$", code.split("\njobs:\n", 1)[1]), ["post"])        # one job
        self.assertNotRegex(code, r"self-hosted|pull_request_target|workflow_run|container:|services:|defaults:|shell:")
        self.assertEqual(re.findall(r"runs-on: (.+)", code), ["ubuntu-24.04"])

        job, steps = code.split("\njobs:\n", 1)[1].split("    steps:\n", 1)
        condition = " ".join(job.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0].split())
        self.assertEqual(condition, "github.event.issue.pull_request && startsWith(github.event.comment.body, '/review-status') "
                         "&& contains(fromJSON('[\"OWNER\", \"MEMBER\", \"COLLABORATOR\"]'), github.event.comment.author_association)")
        self.assertEqual(re.findall(r"(?m)^      (\S+): (\S+)$", job.split("    permissions:\n", 1)[1]),
                         [("contents", "read"), ("pull-requests", "read"), ("statuses", "write")])

        each = [part for part in re.split(r"(?m)^      - ", steps) if part.strip()]
        self.assertEqual(len(each), 4)
        self.assertEqual(re.findall(r"uses:\s*(\S+)", steps), ["actions/checkout@v4", "actions/checkout@v4"])
        given = [dict(re.findall(r"(?m)^          ([\w-]+): (.+)$", part.split("with:\n", 1)[1])) for part in each if "uses:" in part]
        self.assertEqual(given, [                                                  # the command: the default branch, no `ref`
            {"path": "trusted", "persist-credentials": "false"},
            {"ref": "${{ steps.pull.outputs.sha }}", "path": "change", "fetch-depth": "0", "persist-credentials": "false"}])

        self.assertEqual(sorted(set(re.findall(r"\$\{\{\s*(.*?)\s*\}\}", code))),   # no text a stranger writes reaches a line
                         ["github.event.issue.number", "github.token", "steps.pull.outputs.base", "steps.pull.outputs.sha"])
        blocks = re.findall(r"(?m)^        env:\n((?:          .+\n)+)", steps)
        names = sorted(set(re.findall(r"(?m)^          ([\w-]+):", "".join(blocks))))
        self.assertEqual(steps.count("env:"), len(blocks))
        self.assertEqual(names, ["BASE", "GH_TOKEN", "PULL"])                      # no PYTHONPATH, no PATH, nothing that points a tool at the change

        lines = []
        for part in each:
            if "run: |\n" in part:
                text = part.split("run: |\n", 1)[1].replace("\\\n", " ")
                lines += [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        self.assertNotRegex(steps, r"(?m)^\s*run:(?! \|$)")                         # every shell line is in a block read above
        first = [line.split()[0] for line in lines]
        self.assertEqual(sorted(set(first)), ["cat", "code=0", "echo", "exit", "fi", "gh", "grep", "if", "python3", "sed"])
        python = [line for line in lines if "python" in line]
        self.assertEqual(len(python), 1)
        self.assertTrue(python[0].startswith('python3 trusted/plugins/ai-sdlc/cli/ai_sdlc.py review comment --event "$GITHUB_EVENT_PATH" change '
                                             '--base "origin/$BASE" > said.md 2> refused.txt'))
        for line in lines:                                                         # the change is named once, as what the command reads
            if line is not python[0]:
                self.assertNotIn("change", line.replace("exchange", ""))
        self.assertEqual([line for line in lines if line.startswith("gh ")],
                         ['gh api "repos/$GITHUB_REPOSITORY/pulls/$PULL" --jq \'"sha=\\(.head.sha)\\nbase=\\(.base.ref)\\nsource=\\(.head.repo.full_name)"\' > pull.txt'])
        self.assertIn("grep -Ex 'sha=[0-9a-f]{40}' pull.txt >> \"$GITHUB_OUTPUT\"", lines)
        self.assertIn("grep -Ex 'base=[A-Za-z0-9._/-]+' pull.txt >> \"$GITHUB_OUTPUT\"", lines)
        self.assertEqual([line for line in lines if "GITHUB_OUTPUT" in line and not line.startswith("grep -Ex")], [])
        refusal = lines.index('if ! grep -Fxq "source=$GITHUB_REPOSITORY" pull.txt; then')    # a fork stops the job before its code is fetched
        self.assertEqual(lines[refusal + 2:refusal + 4], ["exit 1", "fi"])
        self.assertIn("sed 's/::/: :/g' said.md refused.txt", lines)                # the comment's text is no workflow command in the log
        self.assertEqual([line for line in lines if line.startswith("cat ")], ['cat said.md refused.txt >> "$GITHUB_STEP_SUMMARY"'])

    def test_the_commands_the_review_skill_and_the_reviewer_name_exist(self):
        parser = ai_sdlc.build_parser()
        for line in (["review", "prepare", ".", "--base", "main"], ["review", "prepare", ".", "--base", "main", "--since", "abc"],
                     ["review", "render", "f.json", ".", "--base", "main", "--status", "--since", "abc"],
                     ["review", "render", "f.json", ".", "--base", "main", "--status", "--supersede"],
                     ["review", "carry", "abc", ".", "--base", "main"]):
            with self.subTest(line=line):
                parser.parse_args(line)
        with open(os.path.join(ROOT, "plugins", "ai-sdlc", "skills", "review", "SKILL.md"), encoding="utf-8") as fh:
            skill = fh.read()
        for said in ("review prepare . --base <base>", "--status", "--since <that commit>", "--supersede", "review carry <reviewed commit> . --base <base>"):
            self.assertIn(said, skill)
        with open(os.path.join(ROOT, "plugins", "ai-sdlc", "skills", "secu", "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("never with `--status`", fh.read())
        with open(os.path.join(ROOT, "plugins", "ai-sdlc", "agents", "reviewer.md"), encoding="utf-8") as fh:
            self.assertIn('"patch"', fh.read())



class CommentTests(Case):
    """The status asked for by a comment of the pull request: what the workflow of the default branch runs."""

    def setUp(self):
        super().setUp()
        self.a_head()

    def a_head(self, **over) -> None:
        found = {"state": "open", "head": {"sha": self.sha(), "repo": {"full_name": "acme/app"}}, "base": {"ref": "main"}}
        found["head"].update(over.pop("head", {}))
        write(self.bin.name, "pull.json", json.dumps({**found, **over}))

    def event(self, body: str, **over) -> dict:
        return {"action": "created", "issue": {"number": 7, "pull_request": {"url": "x"}},
                "comment": {"body": body, "author_association": "COLLABORATOR"}, **over}

    def body(self, data: dict | None = None, first: str = "/review-status") -> str:
        text = json.dumps(self.review() if data is None else data, indent=1)
        return f"{first}\r\n\r\n```json\r\n{text}\n```\n\n---\n_Generated by a session_\n"

    def test_a_review_left_as_a_comment_posts_the_status(self):
        result = reviewcomment.post(self.repo, "main", self.event(self.body()))
        self.assertTrue(result["posted"])
        self.assertEqual((self.posted()["state"], self.posted()["context"]), ("success", "review"))
        self.assertIn("repos/acme/app/pulls/7", self.said())
        red = reviewcomment.post(self.repo, "main", self.event(self.body(self.review(self.finding("blocking")))))
        self.assertEqual(red["state"], "failure")

    def test_a_comment_that_is_not_for_the_command_does_nothing(self):
        for body in ("looks good", " /review-status", "see /review-status", ""):
            with self.subTest(body=body):
                self.assertIsNone(reviewcomment.post(self.repo, "main", self.event(body)))
        self.assertIsNone(reviewcomment.post(self.repo, "main", {"comment": None}))
        self.assertIsNone(self.posted())

    def test_only_a_new_comment_of_the_owner_a_member_or_a_collaborator_on_a_pull_request_is_taken(self):
        refused = (
            (self.event(self.body(), action="edited"), "edited"),
            (self.event(self.body(), issue={"number": 7}), "not on a pull request"),
            ({**self.event(self.body()), "comment": {"body": self.body(), "author_association": "CONTRIBUTOR"}}, "collaborator"),
            ({**self.event(self.body()), "comment": {"body": self.body(), "author_association": "NONE"}}, "collaborator"),
            ({**self.event(self.body()), "comment": {"body": self.body()}}, "collaborator"),
            (self.event("/review-status now\n```json\n{}\n```"), "first line"),
            (self.event("/review-statuses\n```json\n{}\n```"), "first line"),
            (self.event("/review-status\nno file"), "json block"),
            (self.event("/review-status\n```json\n{not json\n```"), "not JSON"),
            (self.event("/review-status\n```json\n[1]\n```"), "JSON object"),
        )
        for event, why in refused:
            with self.subTest(why=why), self.assertRaises(Refused) as told:
                reviewcomment.post(self.repo, "main", event)
            self.assertIn(why, str(told.exception))
        for association in reviewcomment.ALLOWED:
            event = self.event(self.body())
            event["comment"]["author_association"] = association
            self.assertTrue(reviewcomment.post(self.repo, "main", event)["posted"])

    def test_a_fork_a_closed_pull_request_and_a_head_that_moved_post_nothing(self):
        for over, why in (({"head": {"repo": {"full_name": "stranger/app"}}}, "fork"), ({"head": {"repo": None}}, "fork"),
                          ({"state": "closed"}, "not open"), ({"head": {"sha": "0" * 40}}, "the head moved")):
            self.a_head(**over)
            with self.subTest(why=why), self.assertRaises(Refused) as told:
                reviewcomment.post(self.repo, "main", self.event(self.body()))
            self.assertIn(why, str(told.exception))
        self.assertIsNone(self.posted())

    def test_what_the_status_refuses_is_refused_from_a_comment_too(self):
        for data, why in ((self.review(patch="0" * 40), "patch"), (self.review(not_verified=[]), "not_verified"),
                          (self.review(self.finding(where="app.py:99")), "review refused")):
            with self.subTest(why=why), self.assertRaises(Refused) as told:
                reviewcomment.post(self.repo, "main", self.event(self.body(data)))
            self.assertIn(why, str(told.exception))
        self.statuses(self.sha(), ("failure", self.green(self.sha(), "1 finding, 1 blocking")))
        with self.assertRaises(Refused):
            reviewcomment.post(self.repo, "main", self.event(self.body()))
        self.assertTrue(reviewcomment.post(self.repo, "main", self.event(self.body(first="/review-status supersede")))["posted"])
        self.assertIn("over a failure", self.posted()["description"])
        self.assertEqual([name for name in os.listdir(tempfile.gettempdir()) if name.startswith("ai-sdlc-comment-")], [])

    def test_a_carry_asked_by_a_comment_is_the_carry_of_the_command(self):
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded")
        self.pull()
        self.a_head()
        result = reviewcomment.post(self.repo, "main", self.event(f"/review-status carry {first}\n"))
        self.assertTrue(result["posted"])
        with self.assertRaises(Refused):
            reviewcomment.post(self.repo, "main", self.event("/review-status carry " + "1" * 40))

    def test_a_carry_after_a_rebase_takes_a_commit_the_runner_no_longer_holds_by_its_full_name(self):
        """The workflow fetches the pull request afresh: after an amend or a rebase the commit that was reviewed
        is in no branch, so not in the clone. Only the status the forge keeps for it is read."""
        first = self.sha()
        self.statuses(first, ("success", self.green(first)))
        git(self.repo, "commit", "-q", "--amend", "-m", "reworded")
        git(self.repo, "reflog", "expire", "--expire=now", "--all")
        git(self.repo, "gc", "-q", "--prune=now")
        with self.assertRaises(Exception):
            git(self.repo, "cat-file", "-e", first)                              # the runner's clone, without it
        self.pull()
        self.a_head()
        with self.assertRaises(Refused) as told:
            reviewcomment.post(self.repo, "main", self.event(f"/review-status carry {first[:12]}\n"))
        self.assertIn("full name", str(told.exception))
        self.assertIsNone(self.posted())
        result = reviewcomment.post(self.repo, "main", self.event(f"/review-status carry {first.upper()}\n"))
        self.assertTrue(result["posted"])
        self.assertIn(f"carried from {first[:7]}", self.posted()["description"])
        self.commit("app.py", "a = 1\nb = 3\n")                                 # another patch: the name alone carries nothing
        self.pull()
        self.a_head()
        with self.assertRaises(Refused) as told:
            reviewcomment.post(self.repo, "main", self.event(f"/review-status carry {first}\n"))
        self.assertIn("patch changed", str(told.exception))

    def test_a_since_that_is_not_the_name_of_a_commit_is_refused_not_crashed_on(self):
        for since in (7, ["a"], {"a": 1}, True):
            with self.subTest(since=since), self.assertRaises(Refused) as told:
                reviewcomment.post(self.repo, "main", self.event(self.body(self.review(since=since))))
            self.assertIn("since", str(told.exception))
        self.assertIsNone(self.posted())

    def test_the_command_line_takes_the_event_file_and_says_what_it_did(self):
        path = os.path.join(self.bin.name, "event.json")
        write(self.bin.name, "event.json", json.dumps(self.event(self.body())))
        code, out, _ = run(["review", "comment", "--event", path, self.repo, "--base", "main"])
        self.assertEqual(code, 0)
        self.assertIn("review", out)
        write(self.bin.name, "event.json", json.dumps(self.event("thanks")))
        code, out, _ = run(["review", "comment", "--event", path, self.repo, "--base", "main"])
        self.assertEqual((code, "nothing to do" in out), (0, True))
        write(self.bin.name, "event.json", json.dumps(self.event(self.body(), action="edited")))
        code, _, err = run(["review", "comment", "--event", path, self.repo, "--base", "main"])
        self.assertEqual(code, 2)
        self.assertIn("edited", err)
        write(self.bin.name, "refuse", "Resource not accessible by integration")
        write(self.bin.name, "event.json", json.dumps(self.event(self.body())))
        self.assertEqual(run(["review", "comment", "--event", path, self.repo, "--base", "main"])[0], 3)


if __name__ == "__main__":
    unittest.main()
