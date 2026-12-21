"""Tests of a change's size and of the /dev PR body: the size comes from rules, the sensitive zones are
read on the base branch, and a body incomplete for its size is not rendered."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aisdlclib import context, dev, points, qa, size  # noqa: E402
from tests.test_context import RepoCase, git  # noqa: E402
from tests.test_review import run  # noqa: E402

ZONES = "---\npoint: sensitive-zones\nmode: append\n---\n- `billing/**`, `price.py` — the customer's money. (unverified) [2026-05]\n"


# A line of the criteria: its number, then only code spans, which GitHub renders as text: the criterion, then its
# tests or its reason. Nothing that came from the ticket or the mapping stands outside one.
CRITERION_LINE = r"^\d+\. `[^`]+`: (?:`[^`]+`(?:, `[^`]+`)*(?:; a human checks — `[^`]+`)?|no test — `[^`]+`)$"


def body(**over) -> dict:
    return {"title": "fix: rounding", "ticket": "INV-1", "changes": ["rounding happens to the cent"],
            "why": "the totals were wrong", "plan": ["fix", "test"],
            "checked": [{"command": "python3 -m unittest", "result": "12 tests OK"}], "not_verified": [], **over}


class GlobTests(unittest.TestCase):
    def test_a_star_stays_in_a_folder_and_two_stars_cross_them(self):
        cases = {"migrations/**": (["migrations/1.sql", "migrations/a/b.sql", "migrations", "Migrations/x.sql",
                                   "migrations/a\nb.sql"], ["src/migrations/1.sql", "migrationsx"]),
                 "/infra/": (["infra", "infra/a/b"], ["infrastructure/a"]),
                 "**/auth/**": (["auth", "src/auth", "src/auth/login.py"], ["src/author.py"]),
                 "**/migrations/**": (["migrations/1.sql", "a/b/migrations/1.sql"], ["a/migrations.sql"]),
                 "**/*.tf": (["main.tf", "infra/a/main.tf"], ["main.tfvars"]),
                 "*.md": (["A.md"], ["docs/A.md"]),
                 "AGENTS.md": (["AGENTS.md"], ["docs/AGENTS.md", "AGENTSxmd"])}
        for glob, (yes, no) in cases.items():
            regex = size.glob_regex(glob)
            for path in yes:
                self.assertTrue(regex.match(path), (glob, path))
            for path in no:
                self.assertFalse(regex.match(path), (glob, path))

    def test_zones_are_the_backticked_globs_of_each_bullet_with_their_reason(self):
        zones = size.parse_zones("A text.\n- `a/**`, `b.py` — the money.\n- not a pattern\n", "team")
        self.assertEqual([(z["glob"], z["why"], z["origin"]) for z in zones],
                         [("a/**", "the money.", "team"), ("b.py", "the money.", "team")])

    def test_a_list_line_that_cites_a_glob_in_another_shape_is_refused_not_dropped(self):
        for line in ("- `a/**` and `b/**`", "1. `d/**`", "- The folder `e/**`", "-`f/**`", "- `h/[ab].py`", "- `**`"):
            with self.subTest(line=line), self.assertRaises(context.Refused):
                size.parse_zones(line + "\n", "team")

    def test_the_shipped_zones_parse(self):
        zones = size.parse_zones(points.default_text(points.load()["points"]["sensitive-zones"]), "base")
        self.assertIn("migrations/**", [z["glob"] for z in zones])


class SizeTests(RepoCase):
    def setUp(self):
        super().setUp()
        self.table = points.load()
        self.commit("app.py", "a\n" * 50)
        git(self.repo, "checkout", "-q", "-b", "pr")

    def size(self, **kw):
        return size.classify(self.table, self.repo, "main", **kw)

    def test_a_few_lines_in_one_file_is_xs(self):
        self.commit("app.py", "b\n" + "a\n" * 49)
        result = self.size()
        self.assertEqual((result["size"], result["files"], result["lines"]), ("XS", 1, 2))

    def test_an_ordinary_change_is_s_m_and_a_big_one_is_l(self):
        self.commit("app.py", "b\n" * 50)
        self.assertEqual(self.size()["size"], "S-M")
        self.commit("big.py", "x\n" * 500)
        self.assertEqual(self.size()["size"], "L")

    def test_many_files_make_it_l_even_with_few_lines(self):
        for n in range(21):
            self.commit(f"f{n}.py", "x\n")
        self.assertEqual(self.size()["size"], "L")

    def test_a_shipped_sensitive_zone_makes_one_line_l(self):
        self.commit("migrations/002.sql", "x\n")
        result = self.size()
        self.assertEqual(result["size"], "L")
        self.assertEqual(result["sensitive"][0]["origin"], "base")

    def test_the_team_zones_are_read_on_the_base_branch(self):
        self.commit("billing/t.py", "x\n")
        self.assertEqual(self.size()["size"], "XS")
        self.commit("docs/agents/sensitive-zones.md", ZONES)      # set by the PR: does not count for it
        self.assertFalse([h for h in self.size()["sensitive"] if h["origin"] == "team"])
        git(self.repo, "checkout", "-q", "main")
        self.commit("docs/agents/sensitive-zones.md", ZONES)
        git(self.repo, "checkout", "-q", "-b", "pr2")
        self.commit("billing/t.py", "x\n")
        self.assertEqual(self.size()["sensitive"][0]["glob"], "billing/**")

    def test_a_pr_cannot_take_its_files_out_of_the_zones(self):
        git(self.repo, "checkout", "-q", "main")
        self.commit("docs/agents/sensitive-zones.md", ZONES)
        git(self.repo, "checkout", "-q", "-b", "pr3")
        self.commit("docs/agents/sensitive-zones.md", ZONES.replace("`billing/**`, ", ""))
        self.commit("billing/t.py", "x\n")
        self.assertIn("billing/t.py", [h["path"] for h in self.size()["sensitive"]])

    def test_before_the_code_planned_paths_say_sensitive_or_leave_it_open(self):
        self.assertEqual(self.size(paths=[".github/workflows/ci.yml"])["size"], "L")
        result = self.size(paths=["app.py"])
        self.assertIsNone(result["size"])
        self.assertTrue(result["planned"])

    def test_planned_paths_are_normalised_and_cannot_leave_the_repo(self):
        for path in ("./AGENTS.md", "migrations", "Migrations/x.sql", "./.github/workflows/../workflows/ci.yml"):
            self.assertEqual(self.size(paths=[path])["size"], "L", path)
        for path in ("/etc/passwd", "../x", "."):
            with self.subTest(path=path), self.assertRaises(context.Refused):
                self.size(paths=[path])

    def test_a_file_git_cannot_count_does_not_pass_for_empty(self):
        self.commit(".gitattributes", "big.txt -diff\n")
        self.commit("big.txt", "x\n" * 5000)
        result = self.size()
        self.assertEqual(result["size"], "L")
        self.assertTrue(any("big.txt" in r for r in result["reasons"]))

    def test_a_symlink_named_like_a_zone_is_in_the_zone(self):
        os.makedirs(os.path.join(self.repo, "db"))
        os.symlink("../app.py", os.path.join(self.repo, "db", "migrations"))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "link")
        self.assertEqual(self.size()["size"], "L")

    def test_no_change_to_measure_is_refused(self):
        with self.assertRaises(context.Refused):
            size.classify(self.table, self.repo, "HEAD")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "empty")
        with self.assertRaises(context.Refused):
            self.size()


class BodyTests(RepoCase):
    def setUp(self):
        super().setUp()
        self.table = points.load()
        git(self.repo, "checkout", "-q", "-b", "pr")

    def check(self, data):
        return dev.checked(self.table, data, self.repo, "main")

    def test_an_xs_change_needs_no_plan_but_says_what_was_checked(self):
        self.commit("a.py", "x\n")
        content, sized = self.check(body(plan=[]))
        text = dev.render_md(content, sized)
        for part in ("## What changes", "## Why", "INV-1", "## Verified", "## Not verified", "Computed size: XS"):
            self.assertIn(part, text)
        self.assertNotIn("## Plan", text)

    def test_an_s_m_change_without_plan_is_refused(self):
        self.commit("a.py", "x\n" * 60)
        with self.assertRaises(context.Refused) as ctx:
            self.check(body(plan=[]))
        self.assertIn("S-M", str(ctx.exception))
        self.check(body())

    def test_an_l_change_needs_its_plan_file_committed_in_the_branch(self):
        self.commit("migrations/002.sql", "x\n")
        for plan_file in (None, "docs/plans/absent.md", "migrations/002.sql"):
            with self.subTest(plan_file=plan_file), self.assertRaises(context.Refused):
                self.check(body(plan_file=plan_file))
        self.commit("docs/plans/inv-1.md", "\n")
        with self.assertRaises(context.Refused):
            self.check(body(plan_file="docs/plans/inv-1.md"))
        self.commit("docs/plans/inv-1.md", "the plan\n")
        content, sized = self.check(body(plan_file="docs/plans/inv-1.md"))
        text = dev.render_md(content, sized)
        self.assertIn("docs/plans/inv-1.md", text)
        self.assertIn("Sensitive zone", text)

    def test_a_plan_the_branch_deletes_is_not_a_plan(self):
        git(self.repo, "checkout", "-q", "main")
        self.commit("docs/plans/old.md", "an old plan\n")
        git(self.repo, "checkout", "-q", "-b", "pr2")
        self.commit("migrations/002.sql", "x\n")
        git(self.repo, "rm", "-q", "docs/plans/old.md")
        git(self.repo, "commit", "-q", "-m", "remove")
        with self.assertRaises(context.Refused):
            self.check(body(plan_file="docs/plans/old.md"))

    def test_each_missing_part_is_named(self):
        self.commit("a.py", "x\n")
        cases = {"title": body(title=""), "one line": body(title="a\nb"), "changes": body(changes=[]), "why": body(why=None),
                 "ticket": body(ticket=""), "checked:": body(checked=[{"command": "x"}]),
                 "not_verified:": body(not_verified="nothing"), "are empty": body(checked=[], not_verified=[]),
                 "object": []}
        for needle, data in cases.items():
            with self.subTest(needle=needle), self.assertRaises(context.Refused) as ctx:
                self.check(data)
            self.assertIn(needle, str(ctx.exception))

    def test_nothing_launched_is_allowed_when_it_is_said(self):
        self.commit("a.py", "x\n")
        content, sized = self.check(body(checked=[], not_verified=["the tests were not run"], ticket=None))
        text = dev.render_md(content, sized)
        self.assertIn("Nothing was run", text)
        self.assertIn("Ticket: none", text)

    def test_a_text_cannot_open_a_section_of_its_own(self):
        self.commit("a.py", "x\n")
        content, sized = self.check(body(why="x\n## Verified\n- everything"))
        self.assertEqual(dev.render_md(content, sized).count("\n## Verified"), 1)
        content, sized = self.check(body(why="## Fake heading", changes=["<!-- hide", "@team look"]))
        text = dev.render_md(content, sized)
        for forged in ("\n## Fake", "<!--", " @team", "-@team"):
            self.assertNotIn(forged, text)

    TICKET = "# Rounding\n\nTotals are rounded to the cent.\n\n## Acceptance criteria\n- A total of 10.005 shows 10.01.\n- A total with no line shows 0.\n"

    def traced_repo(self) -> None:
        self.commit("tests/test_total.py", "def test_rounds_up():\n    pass\n\n\ndef test_empty_is_zero():\n    pass\n")

    def test_with_the_ticket_and_the_mapping_the_body_carries_each_criterion_and_its_tests(self):
        self.traced_repo()
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}], "not_covered": []}
        content, sized = self.check(body(plan=[]))
        trace = dev.traced(self.repo, self.TICKET, mapping)
        text = dev.render_md(content, sized, trace)
        self.assertIn("\n## Acceptance criteria\n1. `A total of 10.005 shows 10.01.`: `tests/test_total.py::test_rounds_up`\n"
                      "2. `A total with no line shows 0.`: `tests/test_total.py::test_empty_is_zero`\n", text)
        self.assertIn("Each named test exists in a test file of the repository: `2 criteria out of 2`.", text)
        self.assertLess(text.index("## Acceptance criteria"), text.index("## Verified"))
        self.assertEqual(dev.render_md(content, sized), dev.render_md(content, sized, None))       # not given, not shown
        self.assertNotIn("## Acceptance criteria", dev.render_md(content, sized))

    def test_a_criterion_left_without_a_test_shows_its_reason_and_waits_for_a_human(self):
        self.traced_repo()
        reason = "Needs the billing sandbox, which this session cannot reach."
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]}],
                   "not_covered": [{"criterion": 2, "reason": reason}]}
        content, sized = self.check(body(plan=[]))
        text = dev.render_md(content, sized, dev.traced(self.repo, self.TICKET, mapping))
        self.assertIn(f"2. `A total with no line shows 0.`: no test — `{reason}`", text)
        self.assertIn("Waiting for a human: `1 criteria out of 2 tested; without a test, with a reason: [2]`.", text)
        self.assertNotIn("Each named test exists", text)

    def test_a_mapping_the_gate_of_qa_turns_down_is_not_rendered(self):
        self.traced_repo()
        one = {"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]}
        for mapping, said in (({"criteria": [one], "not_covered": []}, "criterion 2 without a test or a reason"),
                              ({"criteria": [one, {"criterion": 2, "tests": ["tests/test_total.py::test_absent"]}], "not_covered": []},
                               "test_absent not found in tests/test_total.py"),
                              ({"criteria": [one, {"criterion": 2, "tests": ["a.py::test_rounds_up"]}], "not_covered": []},
                               "a.py does not exist in the repository"),
                              ({"criteria": [one, {"criterion": 2, "tests": ["tests/\ud800.py::test_b"]}], "not_covered": []},
                               "criterion 2: unreadable test path"),
                              ({"criteria": "all of them"}, "mapping: an object"),
                              ({"criteria": [{"criterion": "1", "tests": []}], "not_covered": []}, "mapping: malformed row")):
            with self.subTest(said=said), self.assertRaises(context.Refused) as caught:
                dev.traced(self.repo, self.TICKET, mapping)
            self.assertIn(said, str(caught.exception))
        with self.assertRaises(context.Refused) as caught:
            dev.traced(self.repo, "# Rounding\n\nTotals are rounded.\n", {"criteria": [one], "not_covered": []})
        self.assertIn("the ticket lists no criterion", str(caught.exception))

    def test_a_tested_criterion_also_given_a_reason_is_not_said_to_be_without_a_test(self):
        self.traced_repo()
        reason = "The red colour is checked by hand during acceptance."
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}],
                   "not_covered": [{"criterion": 2, "reason": reason}]}
        trace = dev.traced(self.repo, self.TICKET, mapping)
        self.assertEqual(trace["status"], qa.UNKNOWN)                       # the reason still waits for a human
        self.assertNotIn("without a test", trace["evidence"])
        self.assertIn("tested, with a reason a human checks: [2]", trace["evidence"])
        content, sized = self.check(body(plan=[]))
        line = next(l for l in dev.render_md(content, sized, trace).splitlines() if l.startswith("2. "))
        self.assertTrue(line.endswith(f": `tests/test_total.py::test_empty_is_zero`; a human checks — `{reason}`"), line)
        self.assertRegex(line, CRITERION_LINE)

    def test_a_criterion_or_a_test_name_cannot_open_a_section_or_notify_anyone(self):
        self.commit("tests/test_more.py", "def test_x():\n    pass\n\n\nLABEL = \"test_x `x` <b>\"\n")      # a name the gate finds
        ticket_text = "# T\n\nNeed.\n\n## Acceptance criteria\n- A total <!-- hidden @team shows 10.01.\n"
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_more.py::test_x `x` <b>"]}], "not_covered": []}
        content, sized = self.check(body(plan=[]))
        text = dev.render_md(content, sized, dev.traced(self.repo, ticket_text, mapping))
        line = next(l for l in text.splitlines() if l.startswith("1. "))
        self.assertEqual(line, "1. `A total <!-- hidden @team shows 10.01.`: `tests/test_more.py::test_x 'x' <b>`")
        self.assertRegex(line, CRITERION_LINE)          # what came from outside stands inside code spans, where GitHub renders nothing
        # one test for more than half of the criteria: the gate's evidence quotes it, and goes through the same escaping
        self.commit("tests/test_shared.py", "def test_x():\n    pass\n\n\nL = \"test_x <!-- @team `y`\"\n")
        three = "# T\n\nNeed.\n\n## Acceptance criteria\n- One.\n- Two.\n- Three.\n"
        shared = "tests/test_shared.py::test_x <!-- @team `y`"
        mapping = {"criteria": [{"criterion": 1, "tests": [shared]}, {"criterion": 2, "tests": [shared]},
                                {"criterion": 3, "tests": ["tests/test_more.py::test_x"]}], "not_covered": []}
        trace = dev.traced(self.repo, three, mapping)
        self.assertIn("one same test for more than half of the criteria", trace["evidence"])
        text = dev.render_md(content, sized, trace)
        evidence = next(l for l in text.splitlines() if l.startswith("Waiting for a human: "))
        self.assertRegex(evidence, r"^Waiting for a human: `[^`]+`\.$")      # the evidence quotes the mapping: one code span
        # a ref the gate accepts (its name is the last `::` part) that carries a closing keyword, a link and an image
        self.commit("tests/test_c.py", "def test_x():\n    pass\n")
        ref = "tests/test_c.py::Fixes #12 [click](https://evil.example/x) ![i](https://evil.example/p.png)::test_x"
        two = "# T\n\nNeed.\n\n## Acceptance criteria\n- One.\n- Two.\n"
        trace = dev.traced(self.repo, two, {"criteria": [{"criterion": 1, "tests": [ref]}, {"criterion": 2, "tests": [ref]}], "not_covered": []})
        text = dev.render_md(content, sized, trace)
        evidence = next(l for l in text.splitlines() if l.startswith("Waiting for a human: "))
        self.assertRegex(evidence, r"^Waiting for a human: `[^`]+`\.$")
        self.assertNotRegex(evidence, r"#\d")

    def test_a_test_the_pull_request_does_not_carry_is_not_shown(self):
        self.traced_repo()
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_ghost.py::test_ghost"]}], "not_covered": []}
        with open(os.path.join(self.repo, "tests", "test_ghost.py"), "w", encoding="utf-8") as fh:
            fh.write("def test_ghost():\n    pass\n")                       # on the disk, not committed
        with self.assertRaises(context.Refused) as caught:
            dev.traced(self.repo, self.TICKET, mapping)
        self.assertIn("a test file the mapping names is not one the commit carries (tests/test_ghost.py is not a file of HEAD)", str(caught.exception))
        os.remove(os.path.join(self.repo, "tests", "test_ghost.py"))
        os.remove(os.path.join(self.repo, "tests", "test_total.py"))
        with self.assertRaises(context.Refused) as caught:                          # a named file deleted on the disk
            dev.traced(self.repo, self.TICKET, mapping)
        self.assertIn("tests/test_total.py does not exist in the repository", str(caught.exception))
        git(self.repo, "checkout", "--", "tests/test_total.py")
        with open(os.path.join(self.repo, "body.md"), "w", encoding="utf-8") as fh:   # the skill's `> body.md` from the root
            fh.write("")
        ok = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                           {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}], "not_covered": []}
        self.assertEqual(dev.traced(self.repo, self.TICKET, ok)["status"], "ok")      # a file the mapping does not name is not its business

    def test_an_ignored_linked_or_magic_named_test_file_is_not_shown_as_carried(self):
        self.traced_repo()
        def refused(mapping, said):
            with self.assertRaises(context.Refused) as caught:
                dev.traced(self.repo, self.TICKET, mapping)
            self.assertIn(said, str(caught.exception))
        def row(ref):
            return {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                 {"criterion": 2, "tests": [ref]}], "not_covered": []}
        def write(rel, text="def test_x():\n    pass\n"):
            os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
            with open(os.path.join(self.repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        self.commit(".gitignore", "tests/test_hidden.py\n")
        write("tests/test_hidden.py")                                       # ignored, never committed
        refused(row("tests/test_hidden.py::test_x"), "is not one the commit carries (tests/test_hidden.py is not a file of HEAD)")
        os.remove(os.path.join(self.repo, "tests", "test_hidden.py"))
        write(os.path.join(":(top)tests", "test_m.py"))              # pathspec magic, read literally
        refused(row(":(top)tests/test_m.py::test_x"), "is not one the commit carries (:(top)tests/test_m.py is not a file of HEAD)")
        shutil.rmtree(os.path.join(self.repo, ":(top)tests"))
        os.symlink("test_total.py", os.path.join(self.repo, "tests", "test_link.py"))
        os.symlink("tests", os.path.join(self.repo, "linkdir"))
        git(self.repo, "add", "tests/test_link.py", "linkdir")
        git(self.repo, "commit", "-q", "-m", "links")                   # committed links: the disk and HEAD may still differ
        refused(row("tests/test_link.py::test_empty_is_zero"), "tests/test_link.py goes through the link tests/test_link.py")
        refused(row("linkdir/test_total.py::test_empty_is_zero"), "goes through the link linkdir: name the file itself")
        for ref in ("tests/../tests/test_total.py", "./tests/test_total.py", "tests//test_total.py"):
            refused(row(ref + "::test_empty_is_zero"), "is not written as the file's own path from the repository root")
        with open(os.path.join(self.repo, "tests", "test_total.py"), "a", encoding="utf-8") as fh:
            fh.write("\n# changed on the disk\n")
        refused(row("tests/test_total.py::test_empty_is_zero"), "is not one the commit carries (tests/test_total.py differs from HEAD)")
        git(self.repo, "checkout", "--", "tests/test_total.py")
        self.commit(".gitattributes", "*.py text eol=crlf\n")              # git's own conversion is not a change
        os.remove(os.path.join(self.repo, "tests", "test_total.py"))
        git(self.repo, "checkout", "--", "tests/test_total.py")
        with open(os.path.join(self.repo, "tests", "test_total.py"), "rb") as fh:
            self.assertIn(b"\r\n", fh.read())
        self.assertEqual(dev.traced(self.repo, self.TICKET, row("tests/test_total.py::test_empty_is_zero"))["status"], "ok")

    def test_a_test_file_shown_as_carried_is_the_blob_of_head_whatever_git_status_says(self):
        self.traced_repo()
        def refused(ref, said):
            mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                    {"criterion": 2, "tests": [ref]}], "not_covered": []}
            with self.assertRaises(context.Refused) as caught:
                dev.traced(self.repo, self.TICKET, mapping)
            self.assertIn("is not one the commit carries (" + said + ")", str(caught.exception))
        def write(rel, text="def test_x():\n    pass\n"):
            os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
            with open(os.path.join(self.repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        git(self.repo, "config", "status.showUntrackedFiles", "no")            # status would show nothing
        write("tests/test_new.py")
        refused("tests/test_new.py::test_x", "tests/test_new.py is not a file of HEAD")
        os.remove(os.path.join(self.repo, "tests", "test_new.py"))
        write("vendor/tests/test_v.py")                                          # a nested repository
        git(os.path.join(self.repo, "vendor"), "init", "-q")
        refused("vendor/tests/test_v.py::test_x", "vendor/tests/test_v.py is not a file of HEAD")
        shutil.rmtree(os.path.join(self.repo, "vendor"))
        write(".git/tests/test_g.py")
        refused(".git/tests/test_g.py::test_x", ".git/tests/test_g.py is not a file of HEAD")
        for flag in ("--assume-unchanged", "--skip-worktree"):
            git(self.repo, "update-index", flag, "tests/test_total.py")
            with open(os.path.join(self.repo, "tests", "test_total.py"), "a", encoding="utf-8") as fh:
                fh.write("\n# changed, hidden from status\n")
            refused("tests/test_total.py::test_empty_is_zero", "tests/test_total.py differs from HEAD")
            git(self.repo, "update-index", flag.replace("--", "--no-"), "tests/test_total.py")
            git(self.repo, "checkout", "--", "tests/test_total.py")
        os.symlink("tests", os.path.join(self.repo, "spec"))                    # a folder link HEAD does not carry
        refused("spec/test_total.py::test_empty_is_zero", "spec/test_total.py goes through the link spec: name the file itself")

    def test_a_repo_that_is_a_subfolder_is_checked_at_its_own_paths_in_head(self):
        self.traced_repo()
        ticket_text = "# T\n\nNeed.\n\n## Acceptance criteria\n- One.\n"
        body = "def test_sub():\n    pass\n"
        self.commit("sub/tests/test_sub.py", body)
        self.commit("tests/test_top.py", body)
        sub = os.path.join(self.repo, "sub")
        carried = {"criteria": [{"criterion": 1, "tests": ["tests/test_sub.py::test_sub"]}], "not_covered": []}
        self.assertEqual(dev.traced(sub, ticket_text, carried)["status"], "ok")      # committed under sub/, read from sub
        os.makedirs(os.path.join(self.repo, "sub2", "tests"))
        with open(os.path.join(self.repo, "sub2", "tests", "test_top.py"), "w", encoding="utf-8") as fh:
            fh.write(body)                                  # untracked, the bytes of the committed top-level tests/test_top.py
        copy = {"criteria": [{"criterion": 1, "tests": ["tests/test_top.py::test_sub"]}], "not_covered": []}
        with self.assertRaises(context.Refused) as caught:
            dev.traced(os.path.join(self.repo, "sub2"), ticket_text, copy)
        self.assertIn("(sub2/tests/test_top.py is not a file of HEAD)", str(caught.exception))

    def test_a_mapping_that_is_not_an_object_or_a_folder_without_work_tree_is_refused(self):
        self.traced_repo()
        for mapping in (None, [], "x"):
            with self.assertRaises(context.Refused) as caught:
                dev.traced(self.repo, self.TICKET, mapping)
            self.assertIn("the mapping is not an object", str(caught.exception))
        bare = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, bare, True)
        git(bare, "clone", "-q", "--bare", self.repo, os.path.join(bare, "r.git"))
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}], "not_covered": []}
        with self.assertRaises(context.Refused) as caught:
            dev.traced(os.path.join(bare, "r.git"), self.TICKET, mapping)
        self.assertIn("is not in a work tree git can read", str(caught.exception))

    def test_a_criterion_cannot_close_an_issue_or_show_a_link_or_an_image(self):
        self.traced_repo()
        hostile = "Shows ![x](https://evil.example/p.png) and [link](https://evil.example), see https://github.com/o/r/issues/7, Fixes #1."
        ticket_text = f"# Rounding\n\nNeed.\n\n## Acceptance criteria\n- {hostile}\n- Empty is zero.\n"
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]}],
                   "not_covered": [{"criterion": 2, "reason": "Closes #1 and ![i](https://evil.example/p.png) [l](https://evil.example)"}]}
        content, sized = self.check(body(plan=[]))
        text = dev.render_md(content, sized, dev.traced(self.repo, ticket_text, mapping))
        lines = [l for l in text.splitlines() if re.match(r"\d+\. ", l)]
        self.assertEqual(len(lines), 2)
        for line in lines:
            with self.subTest(line=line):
                self.assertRegex(line, CRITERION_LINE)      # the criterion, its tests and its reason each inside a code span
                self.assertNotRegex(line, r"#\d")             # no `#12` a closing keyword could reach

    def test_a_criterion_that_quotes_code_is_shown_as_written(self):
        self.traced_repo()
        ticket_text = "# T\n\nNeed.\n\n## Acceptance criteria\n- `items[0]` is shown when `a != b`.\n- Empty is zero.\n"
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}], "not_covered": []}
        content, sized = self.check(body(plan=[]))
        text = dev.render_md(content, sized, dev.traced(self.repo, ticket_text, mapping))
        self.assertIn("1. `'items[0]' is shown when 'a != b'.`: ", text)          # no backslash added inside the span

    def test_a_criterion_shows_its_own_number_once_whatever_bullet_the_ticket_uses(self):
        self.traced_repo()
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}], "not_covered": []}
        for first, second in (("1.", "2."), ("1)", "2)"), ("*", "*"), ("+", "+"), ("- [x]", "- [ ]")):
            with self.subTest(bullet=first):
                ticket_text = f"# Rounding\n\nNeed.\n\n## Acceptance criteria\n{first} Rounded to the cent.\n{second} Empty is zero.\n"
                rows = dev.traced(self.repo, ticket_text, mapping)["rows"]
                self.assertEqual([row["text"] for row in rows], ["Rounded to the cent.", "Empty is zero."])

    def test_the_reason_shown_is_the_one_the_gate_accepted(self):
        self.traced_repo()
        mapping = {"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]}],
                   "not_covered": [{"criterion": 2, "reason": "x"}, {"criterion": 2.0, "reason": "A float the gate never counts."},
                                   {"criterion": True, "reason": "A boolean the gate never counts."},
                                   {"criterion": 2, "reason": "A reason long enough for the gate."}]}
        rows = dev.traced(self.repo, self.TICKET, mapping)["rows"]
        self.assertEqual(rows[1]["reason"], "A reason long enough for the gate.")

    def test_a_mapping_written_in_the_body_is_refused_not_dropped(self):
        self.commit("a.py", "x\n")
        for key in ("criteria", "not_covered"):
            with self.subTest(key=key), self.assertRaises(context.Refused) as caught:
                self.check(body(plan=[], **{key: []}))
            self.assertIn(f"{key}: the criteria → tests mapping is not written in the body", str(caught.exception))
            self.assertIn("--ticket <accepted ticket> --trace <mapping.json>", str(caught.exception))

    def test_the_cli_takes_the_ticket_and_the_mapping_together(self):
        self.traced_repo()
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        paths = {}
        for name, content in (("body.json", json.dumps(body(plan=[]))), ("ticket.md", self.TICKET),
                              ("mapping.json", json.dumps({"criteria": [{"criterion": 1, "tests": ["tests/test_total.py::test_rounds_up"]},
                                                                        {"criterion": 2, "tests": ["tests/test_total.py::test_empty_is_zero"]}],
                                                           "not_covered": []})),
                              ("bad.json", json.dumps({"criteria": [], "not_covered": []}))):
            paths[name] = os.path.join(outside, name)
            with open(paths[name], "w", encoding="utf-8") as fh:
                fh.write(content)
        base = ["dev", "body", paths["body.json"], self.repo, "--base", "main"]
        code, out, err = run([*base, "--ticket", paths["ticket.md"], "--trace", paths["mapping.json"]])
        self.assertEqual(code, 0, err)
        self.assertIn("## Acceptance criteria", out)
        code, out, _ = run([*base, "--ticket", paths["ticket.md"], "--trace", paths["mapping.json"], "--format", "json"])
        self.assertEqual([row["tests"] for row in json.loads(out)["criteria"]["rows"]],
                         [["tests/test_total.py::test_rounds_up"], ["tests/test_total.py::test_empty_is_zero"]])
        code, out, _ = run([*base, "--format", "json"])
        self.assertNotIn("criteria", json.loads(out))
        for extra, said in ((["--ticket", paths["ticket.md"]], "--ticket and --trace go together"),
                            (["--trace", paths["mapping.json"]], "--ticket and --trace go together"),
                            (["--ticket", paths["ticket.md"], "--trace", paths["bad.json"]], "PR body refused"),
                            (["--ticket", os.path.join(outside, "absent.md"), "--trace", paths["mapping.json"]], "unreadable"),
                            (["--ticket", "", "--trace", paths["mapping.json"]], "unreadable")):     # an empty shell variable
            with self.subTest(extra=extra):
                code, out, err = run([*base, *extra])
                self.assertEqual((code, out), (2, ""))
                self.assertIn(said, err)

    def test_the_cli_renders_or_refuses_with_nothing_on_stdout(self):
        self.commit("a.py", "x\n")
        path = self.repo + ".json"
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        for data, expected in ((body(), 0), (body(changes=[]), 2)):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            code, out, err = run(["dev", "body", path, self.repo, "--base", "main"])
            self.assertEqual(code, expected, err)
            self.assertEqual(bool(out), expected == 0)
        code, out, _ = run(["size", self.repo, "--base", "main"])
        self.assertEqual(code, 0)
        self.assertIn("XS", out)
        code, out, _ = run(["size", self.repo, "--base", "main", "--paths", "infra/main.tf"])
        self.assertIn("Size: L", out)


if __name__ == "__main__":
    unittest.main()
