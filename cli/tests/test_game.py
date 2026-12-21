"""Tests of `harness game`, the video-game profile: the data it ships holds together, the engine and its
version are read from the project files, each piece of the loop gets the state its files give, the judge
fails a run that exits 0 with an error line or never says it is ready, publishing is never recorded, the
instruction lines are filled from what is measured, and the level ladder measures the same with or without
the profile."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date

CLI_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CLI_DIR)
from harness import main as harness_main  # noqa: E402
from harnesslib import facts, game, game_run, maturity  # noqa: E402

TODAY = date(2026, 11, 28)
GODOT = 'config_version=5\n[application]\nconfig/name="T"\nconfig/features=PackedStringArray("4.3", "Forward Plus")\n'
AGENTS = "# demo\n\nMode: **assistance**. A person drives every task.\n\n## Rules\n- Tests pass.\n\n## Forbidden\n- Force push.\n"
PY = sys.executable


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = harness_main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Repo(unittest.TestCase):
    """A temporary repository, and helpers to write files and read the loop."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = os.path.realpath(self._tmp.name)
        self.profile = game.load_profile()

    def write(self, rel: str, content: str = "") -> str:
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return path

    def config(self) -> dict:
        with open(os.path.join(self.repo, ".harness", "config.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def set_game(self, **block) -> None:
        self.write(".harness/config.json", json.dumps({"schema": "harness-config/1", "game": block}))

    def loop(self, scale: str | None = None) -> dict:
        return game.loop(self.repo, self.profile, scale, TODAY)

    def piece(self, pid: str, scale: str | None = "weeks") -> dict:
        return next(p for p in self.loop(scale)["pieces"] if p["id"] == pid)

    def judge(self, piece: str, **spec) -> dict:
        return game_run.judge(piece, spec, self.repo)

    def passed(self, piece: str, command: str, ok: bool = True) -> None:
        """A judged run of the piece's spec of today, as `harness game run` records it."""
        block = game.game_block(game.read_config(game.config_path(self.repo)))
        spec = game.commands_of(block)[piece]
        engine = self.profile["engines"].get(game.detect(self.repo, self.profile, block.get("engine"))["id"] or "")
        key = game_run.spec_key(game.judged_with(spec, engine, piece))
        self.write(f".harness/{game_run.RESULTS}/{piece}.json",
                   json.dumps({"piece": piece, "command": command, "spec": key, "passed": ok, "date": "2026-11-28"}))


class ProfileDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = game.load_profile()
        self.ids = [p["id"] for p in self.profile["pieces"]]

    def test_every_piece_has_its_words_and_its_cost(self):
        for piece in self.profile["pieces"]:
            with self.subTest(piece=piece["id"]):
                for key in ("label", "gives", "why", "kind"):
                    self.assertTrue(piece[key].strip())
                self.assertIsInstance(piece["minutes"], int)
        self.assertEqual(len(self.ids), len(set(self.ids)))

    def test_each_scale_lists_known_pieces_in_the_loop_order_and_contains_the_smaller_one(self):
        previous: set[str] = set()
        for sid in ("hour", "jam", "weeks"):
            pieces = self.profile["scales"][sid]["pieces"]
            with self.subTest(scale=sid):
                self.assertEqual(pieces, [p for p in self.ids if p in pieces])
                self.assertTrue(previous <= set(pieces))
                self.assertIn(self.profile["scales"][sid]["suggested_target"], (1, 2, 3, 4))
            previous = set(pieces)
        self.assertEqual(self.profile["scales"]["weeks"]["pieces"], self.ids)

    def test_the_hour_scale_stays_small(self):
        hour = self.profile["scales"]["hour"]["pieces"]
        self.assertLessEqual(sum(p["minutes"] for p in self.profile["pieces"] if p["id"] in hour), 15)

    def test_every_piece_is_handled_by_the_loop(self):
        handled = set(game.COMMAND_PIECES) | {"version", "runner", "instructions", "owned_files", "playtest",
                                              "scope", "assets", "ci"}
        self.assertEqual(set(self.ids), handled)
        self.assertEqual(set(game_run.ORDER) | {"run"}, set(game.COMMAND_PIECES))

    def test_every_engine_has_what_the_loop_reads_and_its_patterns_compile(self):
        for eid, engine in self.profile["engines"].items():
            with self.subTest(engine=eid):
                for key in ("name", "detect", "version", "owned", "owned_rule", "exit_code_trusted", "errors",
                            "candidates", "notes", "owner_actions", "commands_checked"):
                    self.assertIn(key, engine)
                self.assertEqual(set(engine["candidates"]), set(game.COMMAND_PIECES))
                self.assertEqual(bool(engine["owned"]), bool(engine["owned_rule"]))
                for pattern in engine["errors"] + engine["version"].get("patterns", []):
                    re.compile(pattern)
                for spec in (engine.get("outputs") or {}).values():
                    for pattern in spec.get("output_errors", []):
                        re.compile(pattern)

    def test_no_candidate_command_is_one_the_judge_refuses_to_run(self):
        for eid, engine in self.profile["engines"].items():
            for piece, command in engine["candidates"].items():
                with self.subTest(engine=eid, piece=piece):
                    self.assertIsNone(game_run.publishing(command))

    def test_the_engines_whose_exit_code_lies_are_the_ones_the_sources_name(self):
        lying = {eid for eid, e in self.profile["engines"].items() if e["exit_code_trusted"] is False}
        self.assertTrue({"godot", "unity", "love"} <= lying)

    def test_every_instruction_line_names_a_known_condition_and_carries_why_and_date(self):
        known = {"engine", "commands", "run_no_smoke", "run_and_smoke", "capture", "untrusted_exit", "owned", "always",
                 "prototype", "production", "scope", "assets"}
        data = self.profile["instructions"]
        for line in data["lines"] + data["forbidden"]:
            with self.subTest(line=line["id"]):
                self.assertIn(line["when"], known)
                self.assertIn("Why:", line["text"])
                self.assertIn("[{month}]", line["text"])
        for question in data["questions"]:
            self.assertTrue(question["ask"].endswith("?"))
            self.assertTrue(set(question.get("scales", [])) <= set(self.profile["scales"]))

    def test_the_jam_question_on_generated_code_and_assets_is_asked(self):
        asks = " ".join(q["ask"] for q in self.profile["instructions"]["questions"])
        self.assertIn("AI-generated", asks)


class DetectTests(Repo):
    def found(self) -> dict:
        return game.detect(self.repo, self.profile)

    def test_godot_and_its_version_are_read_from_project_godot(self):
        self.write("project.godot", GODOT)
        found = self.found()
        self.assertEqual((found["id"], found["version"], found["version_file"]), ("godot", "4.3", "project.godot"))

    def test_a_godot_3_project_says_so(self):
        self.write("project.godot", "config_version=4\n[application]\n")
        self.assertEqual(self.found()["version"], "3.x")

    def test_a_godot_project_in_a_subfolder_is_found_with_its_path(self):
        self.write("game/project.godot", GODOT)
        found = self.found()
        self.assertEqual((found["id"], found["version_file"]), ("godot", "game/project.godot"))

    def test_unity_unreal_love_pygame_and_bevy(self):
        cases = {
            "unity": ("ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 2022.3.10f1\n", "2022.3.10f1"),
            "unreal": ("Shooter.uproject", '{"EngineAssociation": "5.3"}', "5.3"),
            "love": ("main.lua", "function love.draw() end\n", None),
            "pygame": ("requirements.txt", "pygame==2.5.2\n", "2.5.2"),
            "bevy": ("Cargo.toml", '[dependencies]\nbevy = "0.14"\n', "0.14"),
        }
        for eid, (rel, text, version) in cases.items():
            with self.subTest(engine=eid):
                with tempfile.TemporaryDirectory() as tmp:
                    path = os.path.join(tmp, rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    found = game.detect(tmp, self.profile)
                    self.assertEqual((found["id"], found["version"]), (eid, version))

    def test_a_main_lua_that_is_not_love_is_not_love(self):
        self.write("main.lua", "print('a script')\n")
        self.assertIsNone(self.found()["id"])

    def test_the_love_version_comes_from_conf_lua(self):
        self.write("main.lua", "function love.load() end\n")
        self.write("conf.lua", 'function love.conf(t) t.version = "11.5" end\n')
        self.assertEqual(self.found()["version"], "11.5")

    def test_a_web_game_names_its_library_and_its_version(self):
        self.write("package.json", json.dumps({"dependencies": {"phaser": "^3.80.1"}, "devDependencies": {"vite": "5"}}))
        found = self.found()
        self.assertEqual((found["id"], found["engine_name"], found["version"]), ("web", "Phaser", "^3.80.1"))

    def test_a_library_on_latest_is_not_pinned(self):
        self.write("package.json", json.dumps({"dependencies": {"three": "latest"}}))
        self.assertIsNone(self.found()["version"])
        self.assertEqual(self.piece("version")["state"], "missing")

    def test_a_plain_canvas_page_has_no_engine_to_pin(self):
        self.write("index.html", "<html><body><canvas id=c></canvas></body></html>")
        self.assertEqual(self.found()["engine_name"], "plain canvas")
        self.assertEqual(self.piece("version")["state"], "n/a")

    def test_an_empty_repository_has_no_engine_and_says_how_to_choose_one(self):
        version = self.piece("version")
        self.assertEqual(version["state"], "missing")
        self.assertIn("harness game set --engine", version["how"])

    def test_the_engine_the_owner_chose_wins_and_the_others_are_listed(self):
        self.write("project.godot", GODOT)
        self.write("package.json", json.dumps({"dependencies": {"phaser": "3.80.1"}}))
        self.assertEqual((self.found()["id"], self.found()["others"]), ("godot", ["web"]))
        self.assertEqual(game.detect(self.repo, self.profile, "web")["id"], "web")

    def test_dependency_folders_are_not_read(self):
        self.write("node_modules/x/project.godot", GODOT)
        self.assertIsNone(self.found()["id"])


class LoopTests(Repo):
    def test_without_a_scale_every_piece_is_shown_and_the_next_step_is_to_choose_one(self):
        result = self.loop()
        self.assertIsNone(result["scale"])
        self.assertEqual(len(result["pieces"]), len(self.profile["pieces"]))
        self.assertNotIn("later", {p["state"] for p in result["pieces"]})
        self.assertEqual(result["next"]["id"], "scale")

    def test_a_scale_puts_the_pieces_beyond_it_later(self):
        self.write("project.godot", GODOT)
        result = self.loop("hour")
        later = {p["id"] for p in result["pieces"] if p["state"] == "later"}
        self.assertEqual(later, set(self.profile["scales"]["weeks"]["pieces"]) - set(self.profile["scales"]["hour"]["pieces"]))
        self.assertEqual(result["counted"], len(self.profile["scales"]["hour"]["pieces"]))
        self.assertEqual(result["next"]["id"], "run")
        self.assertIn('harness game command run "godot --path ."', result["next"]["how"])

    def test_the_scale_written_in_the_config_is_read(self):
        self.set_game(scale="jam")
        self.assertEqual(self.loop()["scale"], "jam")

    def test_an_unknown_scale_is_refused(self):
        with self.assertRaises(ValueError):
            self.loop("month")

    def test_a_smoke_run_without_ready_line_on_godot_is_weak(self):
        self.write("project.godot", GODOT)
        self.set_game(commands={"smoke": {"run": "godot --headless", "exit_code_trusted": False}})
        self.assertEqual(self.piece("smoke")["state"], "weak")
        self.set_game(commands={"smoke": {"run": "godot --headless", "exit_code_trusted": False, "ready": "READY",
                                          "errors": self.profile["engines"]["godot"]["errors"]}})
        self.passed("smoke", "godot --headless")
        self.assertEqual(self.piece("smoke")["state"], "ok")

    def test_a_capture_without_an_output_file_is_weak(self):
        self.set_game(commands={"capture": {"run": "x"}})
        self.assertEqual(self.piece("capture")["state"], "weak")
        self.set_game(commands={"capture": {"run": "x", "output": "shots/a.png"}})
        self.passed("capture", "x")
        self.assertEqual(self.piece("capture")["state"], "ok")

    def test_the_playtest_is_fresh_stale_or_undated(self):
        self.set_game(scale="jam")
        self.assertEqual(self.piece("playtest", None)["state"], "missing")
        self.write("docs/playtests.md", "# Playtests\n- 2026-11-28 Sam played build 3, stopped at the boss.\n")
        self.assertEqual(self.piece("playtest", None)["state"], "ok")
        self.write("docs/playtests.md", "# Playtests\n- 2026-11-20 Sam played build 1.\n")
        stale = self.piece("playtest", None)
        self.assertEqual(stale["state"], "stale")
        self.assertIn("8 days ago", stale["detail"])
        self.write("docs/playtests.md", "# Playtests\n- Sam played it.\n")
        self.assertEqual(self.piece("playtest", None)["state"], "weak")

    def test_the_owner_sets_how_old_a_playtest_may_be(self):
        self.set_game(scale="jam", playtest_days=10)
        self.write("docs/playtests.md", "- 2026-11-20 Sam\n")
        self.assertEqual(self.piece("playtest", None)["state"], "ok")

    def test_at_the_hour_scale_any_dated_playtest_is_enough(self):
        self.set_game(scale="hour")
        self.write("PLAYTESTS.md", "- 2025-01-01 me\n")
        self.assertEqual(self.piece("playtest", None)["state"], "ok")

    def test_the_playtests_of_a_design_workshop_count(self):
        self.write("design/game.json", json.dumps({"playtests": [{"tester": "Sam", "date": "2026-11-27"}]}))
        playtest = self.piece("playtest", "jam")
        self.assertEqual(playtest["state"], "ok")
        self.assertIn("design/game.json", playtest["detail"])

    def test_the_scope_needs_a_cut_list_in_english_or_in_french(self):
        self.write("docs/design.md", "# Design\n## Core loop\nJump.\n")
        self.assertEqual(self.piece("scope")["state"], "weak")
        self.write("docs/design.md", "# Design\n## Cut\n- multiplayer\n")
        self.assertEqual(self.piece("scope")["state"], "ok")
        os.remove(os.path.join(self.repo, "docs/design.md"))
        self.write("design/GDD.md", "# Jeu — GDD une page\n## Coupé (distractions)\n- rien\n")
        self.assertEqual(self.piece("scope")["state"], "ok")

    def test_assets_are_not_needed_until_there_is_one(self):
        self.assertEqual(self.piece("assets")["state"], "n/a")
        self.write("art/hero.png")
        self.write("art/kenney_pack/tile.png")
        self.assertEqual(self.piece("assets")["state"], "missing")
        self.write("CREDITS.md", "- hero.png: drawn by me, CC0\n")
        weak = self.piece("assets")
        self.assertEqual(weak["state"], "weak")
        self.assertIn("art/kenney_pack/tile.png", weak["detail"])
        self.write("CREDITS.md", "- hero.png: drawn by me, CC0\n- kenney_pack/: Kenney, CC0\n")
        self.assertEqual(self.piece("assets")["state"], "ok")

    def test_a_generic_folder_name_does_not_credit_its_files(self):
        self.write("assets/hero.png")
        self.write("CREDITS.md", "Everything under assets is ours.\n")
        self.assertEqual(self.piece("assets")["state"], "weak")

    def test_screenshots_and_build_output_are_not_assets(self):
        self.write("shots/frame.png")
        self.write("build/web/icon.png")
        self.write("out/cap.png")
        self.set_game(commands={"capture": {"run": "x", "output": "out/cap.png"}})
        self.assertEqual(self.piece("assets")["state"], "n/a")

    def test_the_runner_is_missing_written_or_out_of_date(self):
        self.assertEqual(self.piece("runner")["state"], "missing")
        self.assertEqual(run_cli("game", "runner", self.repo, "--write")[0], 0)
        self.assertEqual(self.piece("runner")["state"], "ok")
        with open(os.path.join(self.repo, ".harness", "game_loop.py"), "a", encoding="utf-8") as fh:
            fh.write("# edited\n")
        self.assertEqual(self.piece("runner")["state"], "weak")

    def test_the_instructions_name_what_they_do_not_say(self):
        self.write("project.godot", GODOT)
        self.assertEqual(self.piece("instructions")["state"], "missing")
        self.write("AGENTS.md", AGENTS)
        self.set_game(commands={"smoke": {"run": "godot --headless --quit-after 300"}})
        weak = self.piece("instructions")
        self.assertEqual(weak["state"], "weak")
        for gap in ("the engine (Godot)", "its version (4.3)", "the smoke command"):
            self.assertIn(gap, weak["detail"])
        self.write("AGENTS.md", AGENTS + "- Godot 4.3. Run `python3 .harness/game_loop.py all` after each change.\n")
        self.assertEqual(self.piece("instructions")["state"], "ok")

    def test_the_run_command_must_be_said_even_when_the_runner_is(self):
        self.write("AGENTS.md", AGENTS + "- Run `python3 .harness/game_loop.py all`.\n")
        self.set_game(commands={"run": {"run": "npm run dev"}})
        self.assertIn("the run command", self.piece("instructions")["detail"])

    def test_the_engine_files_are_named_for_godot_and_not_needed_for_the_web(self):
        self.write("project.godot", GODOT)
        self.write("AGENTS.md", AGENTS)
        self.assertEqual(self.piece("owned_files")["state"], "missing")
        self.write("AGENTS.md", AGENTS + "- Never hand-edit `.tscn` files.\n")
        self.assertEqual(self.piece("owned_files")["state"], "ok")
        os.remove(os.path.join(self.repo, "project.godot"))
        self.write("package.json", json.dumps({"dependencies": {"phaser": "3.80.1"}}))
        self.assertEqual(self.piece("owned_files")["state"], "n/a")

    def test_the_ci_counts_when_a_workflow_runs_the_loop(self):
        self.assertEqual(self.piece("ci")["state"], "missing")
        self.write(".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: npm test\n")
        self.assertIn("does not run the judge", self.piece("ci")["detail"])
        self.write(".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: python3 .harness/game_loop.py all\n")
        ci = self.piece("ci")
        self.assertEqual((ci["state"], ci["file"]), ("ok", ".github/workflows/ci.yml"))

    def test_the_next_piece_is_the_first_one_not_in_place(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="hour", commands={"run": {"run": "godot --path ."}})
        self.assertEqual(self.loop()["next"]["id"], "instructions")

    def test_the_rendered_loop_says_the_scale_the_engine_and_the_next_step(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam")
        text = game.render_loop(self.loop())
        self.assertIn("scale: a jam or a weekend; engine: Godot 4.3", text)
        self.assertIn("Next: A command starts the game for a person", text)
        self.assertIn("Only the owner can: install the export templates", text)

    def test_unverified_engine_commands_are_said_to_be_unverified(self):
        self.write("Shooter.uproject", '{"EngineAssociation": "5.3"}')
        self.assertIn("not checked on a primary source", game.render_loop(self.loop("jam")))


class LadderUntouchedTests(Repo):
    def test_the_profile_never_moves_the_level(self):
        self.write("AGENTS.md", AGENTS)
        self.write("project.godot", GODOT)
        before = maturity.evaluate(facts.collect(self.repo, today=TODAY))
        self.assertEqual(run_cli("game", "set", "--repo", self.repo, "--scale", "weeks")[0], 0)
        self.assertEqual(run_cli("game", "command", "smoke", "godot --headless", "--repo", self.repo,
                                 "--ready", "READY")[0], 0)
        after = maturity.evaluate(facts.collect(self.repo, today=TODAY))
        self.assertEqual(before["levels"], after["levels"])
        self.assertEqual(before["level"], after["level"])

    def test_writing_the_game_block_keeps_the_owner_s_other_choices(self):
        self.write(".harness/config.json", json.dumps({"schema": "harness-config/1", "target_level": 2,
                                                       "ignored_checks": {"L1.forbidden": {"reason": "r", "date": "2026-11-01"}}}))
        run_cli("game", "set", "--repo", self.repo, "--scale", "jam")
        config = self.config()
        self.assertEqual((config["target_level"], config["game"]["scale"]), (2, "jam"))
        self.assertIn("L1.forbidden", config["ignored_checks"])

    def test_a_config_that_is_not_an_object_is_refused_and_left_as_it_is(self):
        self.write(".harness/config.json", "[1, 2]")
        code, _, err = run_cli("game", "set", "--repo", self.repo, "--scale", "jam")
        self.assertEqual(code, 2)
        self.assertIn("is not a JSON object", err)
        with open(os.path.join(self.repo, ".harness", "config.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "[1, 2]")


class CommandTests(Repo):
    def record(self, piece: str, command: str | None, **opts) -> dict:
        config = game.read_config(game.config_path(self.repo))
        return game.record_command(config, self.profile, opts.pop("engine", "godot"), piece, command,
                                   opts.get("ready"), opts.get("output"), opts.get("timeout"),
                                   opts.get("remove", False), TODAY)

    def test_the_engine_s_error_lines_and_exit_code_are_recorded_with_the_command(self):
        spec = self.record("smoke", "godot --headless --quit-after 300", ready="GAME READY")["game"]["commands"]["smoke"]
        self.assertEqual(spec["run"], "godot --headless --quit-after 300")
        self.assertIn("SCRIPT ERROR", spec["errors"])
        self.assertIs(spec["exit_code_trusted"], False)
        self.assertEqual((spec["ready"], spec["date"]), ("GAME READY", "2026-11-28"))

    def test_the_run_command_is_recorded_without_a_judge(self):
        spec = self.record("run", "godot --path .")["game"]["commands"]["run"]
        self.assertNotIn("errors", spec)

    def test_publishing_is_never_recorded_whatever_the_piece(self):
        for command in ("butler push build user/game:web", "git push origin main", "npm publish",
                        "steamcmd +login x +run_app_build app.vdf", "gh release create v1", "netlify deploy --prod"):
            with self.subTest(command=command):
                with self.assertRaises(ValueError) as caught:
                    self.record("export", command)
                self.assertIn("owner's release", str(caught.exception))

    def test_an_unknown_piece_an_empty_command_a_bad_pattern_and_a_bad_timeout_are_refused(self):
        for piece, command, opts in (("deploy", "x", {}), ("smoke", "  ", {}), ("smoke", "x", {"ready": "("}),
                                     ("smoke", "x", {"timeout": 0})):
            with self.subTest(piece=piece, command=command, opts=opts):
                with self.assertRaises(ValueError):
                    self.record(piece, command, **opts)

    def test_unity_tests_are_judged_by_their_results_file(self):
        command = self.profile["engines"]["unity"]["candidates"]["test"]
        spec = self.record("test", command, engine="unity")["game"]["commands"]["test"]
        self.assertEqual(spec["output"], "results.xml")
        self.assertTrue(spec["output_errors"])

    def test_a_command_is_removed_and_the_others_stay(self):
        self.write(".harness/config.json", json.dumps(self.record("smoke", "a")))
        self.write(".harness/config.json", json.dumps(self.record("check", "b")))
        commands = self.record("smoke", None, remove=True)["game"]["commands"]
        self.assertEqual(list(commands), ["check"])
        with self.assertRaises(ValueError):
            self.record("export", None, remove=True)

    def test_the_command_line_records_and_says_what_judges_it(self):
        self.write("project.godot", GODOT)
        code, out, _ = run_cli("game", "command", "smoke", "godot --headless", "--repo", self.repo, "--ready", "R")
        self.assertEqual(code, 0)
        self.assertIn("judged with Godot's error lines", out)
        self.assertEqual(self.config()["game"]["commands"]["smoke"]["ready"], "R")
        code, _, err = run_cli("game", "command", "export", "butler push . u/g:web", "--repo", self.repo)
        self.assertEqual(code, 2)
        self.assertIn("refused", err)


class JudgeTests(Repo):
    def py(self, code: str) -> str:
        return f'"{PY}" -c "{code}"'

    def test_a_clean_run_passes(self):
        verdict = self.judge("smoke", run=self.py("print('GAME READY')"), ready="GAME READY")
        self.assertTrue(verdict["passed"], verdict)

    def test_a_non_zero_exit_fails(self):
        verdict = self.judge("check", run=self.py("raise SystemExit(3)"))
        self.assertEqual((verdict["passed"], verdict["exit_code"]), (False, 3))

    def test_an_error_line_fails_a_run_that_exits_zero(self):
        verdict = self.judge("smoke", run=self.py("print('SCRIPT ERROR: x'); print('GAME READY')"),
                             errors=["SCRIPT ERROR"], ready="GAME READY", exit_code_trusted=False)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["error_lines"], ["SCRIPT ERROR: x"])

    def test_a_missing_ready_line_fails(self):
        verdict = self.judge("smoke", run=self.py("print('hello')"), ready="GAME READY")
        self.assertIn("the ready line never appeared", " ".join(verdict["failed"]))

    def test_a_smoke_run_on_a_lying_engine_without_a_ready_line_fails_and_a_check_only_gets_a_note(self):
        smoke = self.judge("smoke", run=self.py("pass"), exit_code_trusted=False)
        self.assertFalse(smoke["passed"])
        self.assertIn("a pass would prove nothing", " ".join(smoke["failed"]))
        check = self.judge("check", run=self.py("pass"), exit_code_trusted=False)
        self.assertTrue(check["passed"])
        self.assertTrue(check["notes"])

    def test_an_output_must_be_written_by_this_run(self):
        self.assertIn("shots/a.png was not written",
                      self.judge("capture", run=self.py("pass"), output="shots/a.png")["failed"])
        old = self.write("shots/a.png", "x")
        os.utime(old, (1_000_000_000, 1_000_000_000))
        self.assertIn("older than this run", " ".join(self.judge("capture", run=self.py("pass"), output="shots/a.png")["failed"]))
        verdict = self.judge("capture", run=self.py("open('shots/a.png','w').write('png')"), output="shots/a.png")
        self.assertTrue(verdict["passed"], verdict)
        self.assertIn("open shots/a.png", verdict["notes"][0])

    def test_a_results_file_that_reports_failures_fails_the_run(self):
        write = "open('results.xml','w').write('<test-run failed=\\\"2\\\">')"
        verdict = self.judge("test", run=self.py(write), output="results.xml", output_errors=['failed="[1-9]'])
        self.assertIn("results.xml reports failures", " ".join(verdict["failed"]))

    def test_a_run_that_never_ends_is_stopped_and_fails(self):
        verdict = game_run.judge("smoke", {"run": self.py("import time; time.sleep(5)")}, self.repo, timeout=1)
        self.assertIn("did not finish in 1 s", verdict["failed"][0])

    def test_a_binary_that_is_not_installed_is_named(self):
        verdict = self.judge("smoke", run="SDL_VIDEODRIVER=dummy no-such-engine-binary-xyz --headless")
        self.assertIn("no-such-engine-binary-xyz was not found", verdict["failed"][0])

    def test_the_run_piece_is_never_judged_and_all_runs_the_recorded_pieces_in_order(self):
        self.set_game(commands={"run": {"run": "x"}, "export": {"run": self.py("pass")}, "check": {"run": self.py("pass")}})
        with self.assertRaises(ValueError):
            game_run.selected(game_run.load_commands(self.repo), "run")
        self.assertEqual(game_run.selected(game_run.load_commands(self.repo), "all"), ["check", "export"])
        out = io.StringIO()
        self.assertEqual(game_run.run("all", self.repo, stream=out), 0)
        self.assertIn("2 of 2 passed", out.getvalue())

    def test_nothing_recorded_or_an_unknown_piece_is_a_usage_error(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(game_run.run("all", self.repo, stream=io.StringIO()), 2)
            self.assertEqual(game_run.run("deploy", self.repo, stream=io.StringIO()), 2)

    def test_harness_game_run_returns_one_on_a_failure(self):
        self.set_game(commands={"check": {"run": self.py("raise SystemExit(1)")}})
        self.assertEqual(run_cli("game", "run", "check", "--repo", self.repo)[0], 1)

    def test_the_copied_runner_is_the_shipped_file_and_runs_on_its_own(self):
        self.set_game(commands={"smoke": {"run": self.py("print('GAME READY')"), "ready": "GAME READY"}})
        run_cli("game", "runner", self.repo, "--write")
        copied = os.path.join(self.repo, ".harness", "game_loop.py")
        with open(copied, encoding="utf-8") as a, open(game.RUNNER_SOURCE, encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())
        elsewhere = tempfile.mkdtemp()
        self.addCleanup(lambda: os.rmdir(elsewhere))
        proc = subprocess.run([PY, "-I", copied, "smoke"], cwd=elsewhere, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS smoke", proc.stdout)

    def test_the_runner_imports_only_the_standard_library(self):
        with open(game.RUNNER_SOURCE, encoding="utf-8") as fh:
            imports = set(re.findall(r"^(?:import|from) (\w+)", fh.read(), re.M))
        self.assertEqual(imports - {"__future__", "argparse", "datetime", "hashlib", "json", "os", "re", "shlex", "shutil", "signal",
                                    "subprocess", "sys", "tempfile", "time"}, set())


class InstructionsTests(Repo):
    def lines(self) -> dict:
        return game.instructions(self.repo, self.profile, TODAY)

    def ids(self) -> list[str]:
        return [line["id"] for line in self.lines()["lines"]]

    def test_every_line_is_filled_whatever_the_engine(self):
        placeholder = re.compile(r"\{[a-z_]+\}")
        for eid in self.profile["engines"]:
            with self.subTest(engine=eid):
                self.set_game(scale="weeks", engine=eid, commands={
                    "run": {"run": "r"}, "smoke": {"run": "s"}, "test": {"run": "t"},
                    "capture": {"run": "c", "output": "shots/a.png"}})
                result = self.lines()
                for line in result["lines"] + result["forbidden"]:
                    self.assertIsNone(placeholder.search(line["text"]), line["text"])
                    self.assertIn("[2026-11]", line["text"])

    def test_a_godot_jam_gets_the_lines_of_its_engine_and_its_scale(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"smoke": {"run": "s", "ready": "R"}})
        ids = self.ids()
        for expected in ("engine", "loop", "exit_code", "owned", "feel", "prototype", "scope", "assets"):
            self.assertIn(expected, ids)
        self.assertNotIn("logic", ids)
        self.assertIn("Godot 4.3, pinned in `project.godot`", self.lines()["lines"][0]["text"])

    def test_weeks_with_tests_asks_for_logic_apart_from_rendering_and_drops_the_prototype_line(self):
        self.set_game(scale="weeks", commands={"smoke": {"run": "s"}, "test": {"run": "t"}})
        ids = self.ids()
        self.assertIn("logic", ids)
        self.assertNotIn("prototype", ids)

    def test_at_the_hour_scale_the_owner_playing_is_the_loop(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="hour", commands={"run": {"run": "godot --path ."}})
        result = self.lines()
        handoff = next(line for line in result["lines"] if line["id"] == "handoff")
        self.assertIn("`godot --path .`", handoff["text"])
        self.assertNotIn("loop", [line["id"] for line in result["lines"]])
        self.assertFalse(any("smoke" in note or "game_loop.py" in note for note in result["notes"]))
        self.assertNotIn("exit_code", [line["id"] for line in result["lines"]])

    def test_enforced_by_is_claimed_only_for_what_is_in_place(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"smoke": {"run": "s", "ready": "R"}})
        texts = {line["id"]: line["text"] for line in self.lines()["lines"]}
        self.assertIn("(unverified)", texts["exit_code"])
        self.assertIn("(unverified)", texts["loop"])
        run_cli("game", "runner", self.repo, "--write")
        self.write(".github/workflows/ci.yml", "steps:\n  - run: python3 .harness/game_loop.py all\n")
        texts = {line["id"]: line["text"] for line in self.lines()["lines"]}
        self.assertIn("Enforced by: `.harness/game_loop.py`", texts["exit_code"])
        self.assertIn("Enforced by: `.github/workflows/ci.yml`", texts["loop"])

    def test_the_share_of_enforced_rules_is_shown_before_and_after(self):
        self.write("AGENTS.md", AGENTS.replace("- Tests pass.", "- Tests pass. Why: x. Enforced by: `ci.yml`"))
        self.set_game(scale="jam")
        share = self.lines()["enforced_share"]
        self.assertEqual(share["before"], [1, 2])
        self.assertTrue(share["half_before"])
        self.assertFalse(share["half_after"])
        self.assertIn("these lines take the file under it", game.render_instructions(self.lines()))

    def test_the_jam_question_is_not_asked_of_a_game_built_over_weeks(self):
        self.set_game(scale="weeks")
        self.assertNotIn("jam_rules", [q["id"] for q in self.lines()["questions"]])
        self.set_game(scale="jam")
        self.assertIn("jam_rules", [q["id"] for q in self.lines()["questions"]])

    def test_the_lines_fit_the_budget_of_a_short_file(self):
        self.write("project.godot", GODOT)
        self.write("AGENTS.md", AGENTS)
        self.set_game(scale="weeks", commands={"smoke": {"run": "s"}, "test": {"run": "t"},
                                               "capture": {"run": "c", "output": "o.png"}})
        result = self.lines()
        self.assertLessEqual(result["lines_after"], result["limit"])


class CommandLineTests(Repo):
    def test_every_action_answers_and_json_parses(self):
        self.write("project.godot", GODOT)
        for argv in (("loop", self.repo), ("detect", self.repo), ("instructions", self.repo), ("profile",),
                     ("runner", self.repo)):
            with self.subTest(argv=argv):
                code, out, err = run_cli("game", *argv)
                self.assertEqual(code, 0, err)
                self.assertTrue(out.strip())
        for argv in (("loop", self.repo), ("detect", self.repo), ("instructions", self.repo), ("profile",)):
            with self.subTest(argv=argv, format="json"):
                json.loads(run_cli("game", *argv, "--format", "json")[1])

    def test_wrong_input_exits_two_with_a_reason(self):
        for argv, said in ((("loop", "/no/such/dir"), "is not a directory"),
                           (("loop", self.repo, "--scale", "month"), "is not a scale"),
                           (("set", "--repo", self.repo), "nothing to set"),
                           (("set", "--repo", self.repo, "--engine", "gamemaker"), "is not an engine"),
                           (("loop", self.repo, "--today", "soon"), "is not a date")):
            with self.subTest(argv=argv):
                code, _, err = run_cli("game", *argv)
                self.assertEqual(code, 2)
                self.assertIn(said, err)

    def test_set_suggests_a_target_level_and_does_not_write_one(self):
        code, out, _ = run_cli("game", "set", "--repo", self.repo, "--scale", "weeks")
        self.assertEqual(code, 0)
        self.assertIn("harness target 3", out)
        self.assertNotIn("target_level", self.config())

    def test_the_profile_lists_every_scale_and_engine(self):
        out = run_cli("game", "profile")[1]
        for name in list(self.profile["scales"]) + list(self.profile["engines"]):
            self.assertIn(name, out)
        self.assertIn("judged by the log", out)

    def test_the_cli_help_names_the_game_command(self):
        self.assertIn("harness game", sys.modules["harness"].__doc__)


REFUSED = (
    "butler push build u/game:web", "butler -v push build u/g:web", '"butler" push build u/g', "/usr/local/bin/butler push .",
    "xvfb-run -a -s 'x y' butler push b", "git push", "git -C . push origin main", "git --no-pager push",
    "git -C . tag v1 && git -C . push origin v1", "pnpm publish", "yarn publish", "cargo publish", "npm run deploy",
    "npm run publish:itch", "env FOO=1 npm publish", "echo ok; npm publish", "npx wrangler pages deploy dist",
    "wrangler deploy", "npx surge dist x.surge.sh", "aws s3 sync build s3://game", "gsutil cp -r build gs://x",
    "rsync -a build/ host:/var/www", "rsync -a build/ me@host.example.com:/www", "docker push img",
    "python3 -m twine upload dist/x", "gh workflow run release.yml", "gh release create v1", "./scripts/release.sh",
    "./deploy-web.sh", "npx gh-pages -d dist", "npx netlify-cli deploy --prod", "vercel --prod",
    "steamcmd +login u +run_app_build x", "firebase deploy",
    "git \\\n  push origin main", "docker \\\n push img", "if [ -n \"$CI\" ]; then git push origin main; fi",
    "for t in v1; do git tag $t; done", "{ git push; }", "! git push", "while false; do npm publish; done",
    "timeout 120 git push", "sh -c 'git push'", "bash -c \"butler push x y\"", "true && { git push; }",
    "echo `git push`", "sudo -u ci git push", "env -C dir git push", "xargs git push",
    "bash scripts/deploy.sh", "sh deploy.sh", "timeout 600 ./deploy.sh", "python3 tools/deploy.py",
    "node scripts/publish.mjs", "yarn deploy", "yarn publish:itch", "pnpm deploy:web", "make deploy",
    "npm -w game publish", "npm --workspace game publish", "pnpm --filter game publish", "cargo +stable publish",
    "npx wrangler@3 pages deploy dist", "npx vercel@latest --prod", "npm run deploy --dry-run", "./deploy.sh --dry-run",
)
NOT_PUBLISHING = (
    "godot --headless --path . --quit-after 300", "npm publish --dry-run", 'git commit -m "do not git push"',
    "git status", "cargo build --release", "npm run build:release", "npm run dev", "npx playwright test smoke",
    "rsync -a build/ out/", "zip -9 -r build/game.love . -x '.git/*'", "xvfb-run --auto-servernum godot --path .",
    "gdlint $(git ls-files '*.gd')", "python3 -c \"import time; time.sleep(1)\"", "python3 -m pygbag --build .",
    "mkdir -p build/itch && godot --headless --path . --export-release Web build/itch/index.html",
    "godot --headless --export-release itch build/web/index.html", "python3 build.py --target itch",
    "npm run test:upload", "./scripts/upload-tests.sh", "git tag -l", "git tag", "git tag --points-at HEAD",
    "gh release download 4.3-stable -R godotengine/godot -p '*templates*'", "gh release view",
    "aws s3 cp s3://bucket/assets ./assets --recursive", "aws s3 ls s3://bucket", "rsync -a host:assets/ ./assets",
    "make web >> deploy.log 2>&1", "godot --headless --export-release Web build/index.html > publish.log",
    "./build.sh 2> upload-errors.txt", "aws --version", "git log --oneline", "./build-release-notes.sh",
    "python3 - <<EOF\ngit push\nEOF", "aws s3 sync build s3://b --dryrun", "git push -n origin main",
    "rsync -an build/ host:/www", "npm publish --dry-run", "vercel dev",
)


class PublishingTests(Repo):
    def test_the_check_refuses_the_ordinary_forms_of_publishing(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.assertIsNotNone(game_run.publishing(command))

    def test_the_check_leaves_what_does_not_publish(self):
        for command in NOT_PUBLISHING:
            with self.subTest(command=command):
                self.assertIsNone(game_run.publishing(command))

    def test_a_publishing_command_written_by_hand_is_never_run(self):
        proof = os.path.join(self.repo, "ran")
        self.set_game(commands={"export": {"run": f'touch "{proof}" && npm publish', "output": "x"}})
        out = io.StringIO()
        self.assertEqual(game_run.run("export", self.repo, stream=out), 1)
        self.assertIn("REFUSED export", out.getvalue())
        self.assertFalse(os.path.exists(proof))
        self.assertIn("the judge refuses to run it", self.piece("export")["detail"])

    def test_recording_refuses_it_too(self):
        code, _, err = run_cli("game", "command", "export", "git -C . tag v1", "--repo", self.repo)
        self.assertEqual(code, 2)
        self.assertIn("refused", err)


class ReviewFixTests(Repo):
    """What the independent review of 2026-11-28 found, each held by a test."""

    def py(self, code: str) -> str:
        return f'"{PY}" -c "{code}"'

    def fake_godot(self, *lines: str, code: int = 0) -> str:
        path = self.write("bin/godot", "#!/bin/sh\n" + "".join(f"echo '{l}'\n" for l in lines) + f"exit {code}\n")
        os.chmod(path, 0o755)
        return path

    def test_a_command_recorded_before_the_engine_was_known_is_judged_with_its_errors(self):
        godot = self.fake_godot("SCRIPT ERROR: Parse Error: bad", "GAME READY")
        self.assertEqual(run_cli("game", "command", "smoke", godot, "--repo", self.repo, "--ready", "GAME READY")[0], 0)
        self.assertEqual(self.config()["game"]["commands"]["smoke"]["errors"], [])
        self.write("project.godot", GODOT)
        smoke = self.piece("smoke")
        self.assertEqual(smoke["state"], "weak")
        self.assertIn("record it again", smoke["detail"])
        self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 1)

    def test_a_recorded_command_counts_once_its_last_judged_run_passed(self):
        self.set_game(scale="jam", commands={"check": {"run": self.py("raise SystemExit(2)")}})
        self.assertIn("never judged", self.piece("check", None)["detail"])
        run_cli("game", "run", "check", "--repo", self.repo)
        failed = self.piece("check", None)
        self.assertEqual(failed["state"], "weak")
        self.assertIn("its last judged run failed", failed["detail"])
        self.set_game(scale="jam", commands={"check": {"run": self.py("pass")}})
        self.assertIn("never judged", self.piece("check", None)["detail"])
        self.assertEqual(run_cli("game", "run", "check", "--repo", self.repo)[0], 0)
        self.assertEqual(self.piece("check", None)["state"], "ok")

    def test_godot_s_error_lines_fail_a_run_that_says_it_is_ready(self):
        self.write("project.godot", GODOT)
        godot = self.fake_godot("ERROR: Failed loading resource: res://enemy.tscn.", "GAME READY")
        run_cli("game", "command", "smoke", godot, "--repo", self.repo, "--ready", "GAME READY")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 1)

    def test_godot_s_reports_at_exit_do_not_fail_a_run_and_a_real_error_beside_them_does(self):
        """The log of a real game (Godot 4.7.2, 2026-12-19): `--quit-after` cuts the run while music plays,
        and Godot reports what was still in use. The game booted; that is not an error of the game."""
        at_exit = ("WARNING: 2 ObjectDB instances were leaked at exit (run with `--verbose` for details).",
                   "   at: cleanup (core/object/object.cpp:2536)",
                   "ERROR: 1 resources still in use at exit (run with --verbose for details).",
                   "   at: clear (core/io/resource.cpp:822)")
        self.write("project.godot", GODOT)
        godot = self.fake_godot("GAME READY", *at_exit)
        run_cli("game", "command", "smoke", godot, "--repo", self.repo, "--ready", "GAME READY")
        self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 0)
        for real in ('ERROR: Condition "!is_inside_tree()" is true. Returning: Transform2D()',
                     'ERROR: Node not found: "Missing at exit" (relative to "/root/Main").',
                     "ERROR: Could not save the checkpoint at exit door of level 2"):
            with self.subTest(line=real):
                self.fake_godot("GAME READY", real, *at_exit)
                code, out, _ = run_cli("game", "run", "smoke", "--repo", self.repo)
                self.assertEqual(code, 1)
                self.assertIn("1 error line(s)", out)
                self.assertIn(real, out)

    def test_a_command_recorded_by_an_older_profile_is_judged_with_today_s_lines_and_says_so(self):
        self.write("project.godot", GODOT)
        godot = self.fake_godot("GAME READY", "ERROR: 1 resources still in use at exit (run with --verbose for details).")
        old = ["SCRIPT ERROR", "^ERROR: "]
        self.set_game(commands={"smoke": {"run": godot, "ready": "GAME READY", "errors": old, "exit_code_trusted": False}})
        code, out, _ = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(code, 0, out)
        self.assertIn("record the command again", out)
        self.assertIn("record it again", self.piece("smoke")["detail"])

    def test_the_godot_capture_records_the_first_numbered_frame(self):
        self.write("project.godot", GODOT)
        command = self.profile["engines"]["godot"]["candidates"]["capture"]
        for given in (None, "shots/frame.png"):
            with self.subTest(output=given):
                argv = ["game", "command", "capture", command, "--repo", self.repo] + (["--output", given] if given else [])
                run_cli(*argv)
                self.assertEqual(self.config()["game"]["commands"]["capture"]["output"], "shots/frame00000000.png")

    def test_a_bevy_web_build_is_bevy_and_a_nested_tool_does_not_win(self):
        self.write("Cargo.toml", '[dependencies]\nbevy = "0.14"\n')
        self.write("index.html", '<canvas id="bevy"></canvas>')
        self.write("tools/preview/requirements.txt", "pygame==2.5.2\n")
        found = game.detect(self.repo, self.profile)
        self.assertEqual((found["id"], found["version"]), ("bevy", "0.14"))
        self.assertNotIn("web", found["others"])

    def test_godot_3_0_is_godot_3(self):
        self.write("project.godot", "config_version=3\n[application]\n")
        self.assertEqual(game.detect(self.repo, self.profile)["version"], "3.x")

    def test_the_engine_line_or_a_documentation_link_does_not_name_the_engine_files(self):
        self.write("project.godot", GODOT)
        self.write("AGENTS.md", AGENTS + "- Engine: Godot 4.3, pinned in `project.godot`.\n")
        self.assertEqual(self.piece("owned_files")["state"], "missing")
        os.remove(os.path.join(self.repo, "project.godot"))
        self.write("ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 2022.3.10f1\n")
        self.write("AGENTS.md", AGENTS + "- Unity 2022.3.10f1, see https://docs.unity3d.com/Manual.\n")
        self.assertEqual(self.piece("owned_files")["state"], "missing")
        self.write("AGENTS.md", AGENTS + "- Never hand-edit `.prefab` or `.meta` files.\n")
        self.assertEqual(self.piece("owned_files")["state"], "ok")

    def test_cutscenes_is_not_a_cut_list(self):
        self.write("docs/design.md", "# Design\n## Core loop\n## Cutscenes\n## Shortcuts\n")
        self.assertEqual(self.piece("scope")["state"], "weak")

    def test_a_config_of_another_shape_does_not_crash_the_loop(self):
        self.write("art/a.png")
        for commands in (["a"], 5, {"check": {"ready": "x"}, "test": {}}, {"check": {"run": 5}}):
            with self.subTest(commands=commands):
                self.set_game(scale="weeks", commands=commands)
                self.loop()
                game.instructions(self.repo, self.profile, TODAY)
        self.set_game(commands=["a"])
        code, _, err = run_cli("game", "command", "smoke", "x", "--repo", self.repo)
        self.assertEqual(code, 2)
        self.assertIn("is not an object", err)

    def test_the_ci_counts_only_the_judge_and_not_a_raw_command_or_a_comment(self):
        self.set_game(commands={"check": {"run": "gdlint ."}})
        self.write(".github/workflows/lint.yml", "jobs:\n  l:\n    steps:\n      - run: gdlint .\n")
        ci = self.piece("ci")
        self.assertEqual(ci["state"], "weak")
        self.assertIn("not judged by its log", ci["detail"])
        self.write(".github/workflows/lint.yml", "# later: python3 .harness/game_loop.py all\nsteps:\n  - run: npx tsc --version\n")
        self.assertEqual(self.piece("ci")["state"], "missing")

    def test_a_piece_beyond_the_scale_is_not_recorded(self):
        self.set_game(scale="hour")
        code, _, err = run_cli("game", "command", "test", "echo ok", "--repo", self.repo)
        self.assertEqual(code, 2)
        self.assertIn("is not a piece of the hour scale", err)

    def test_the_playtests_of_a_design_workshop_are_dated_by_its_journal(self):
        self.write("design/game.json", json.dumps({"playtests": [{"id": "p1", "tester": "Lea", "verdict": "keep"}]}))
        self.assertEqual(self.piece("playtest", "jam")["state"], "weak")
        self.write("design/journal.jsonl", json.dumps({"ts": "2026-11-28T10:00:00+00:00", "skill": "playtest"}) + "\n")
        self.assertEqual(self.piece("playtest", "jam")["state"], "ok")

    def test_the_latest_playtest_counts(self):
        self.write("docs/playtests.md", "- 2025-01-01 Sam\n- 2026-11-27 Lea\n")
        self.assertIn("last playtest 2026-11-27", self.piece("playtest", "jam")["detail"])

    def test_credits_name_a_file_or_a_folder_as_a_word_of_its_own(self):
        self.write("sprites/enemies/bat.png")
        self.write("sprites/hero/hero.png")
        self.write("CREDITS.md", "TODO: credit the enemies once we know.\nsuperhero.png from somewhere\n")
        self.assertIn("2 of 2", self.piece("assets")["detail"])
        self.write("CREDITS.md", "- enemies/: Kenney, CC0\n- hero.png: me, CC0\n")
        self.assertEqual(self.piece("assets")["state"], "ok")

    def test_an_output_outside_the_repository_is_refused(self):
        for output in ("../victim/out.zip", "/tmp/out.zip"):
            with self.subTest(output=output):
                code, _, err = run_cli("game", "command", "export", "echo hi", "--repo", self.repo, "--output", output)
                self.assertEqual(code, 2)
                self.assertIn("outside the repository", err)
        verdict = self.judge("export", run=self.py("pass"), output="../x.zip")
        self.assertIn("outside the repository", " ".join(verdict["failed"]))

    def test_a_link_in_the_harness_folder_is_never_written_through(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(outside))
        victim = os.path.join(outside, "profile.sh")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("keep me\n")
        os.makedirs(os.path.join(self.repo, ".harness"))
        os.symlink(victim, os.path.join(self.repo, ".harness", "game_loop.py"))
        code, _, err = run_cli("game", "runner", self.repo, "--write")
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)
        with open(victim, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep me\n")

    def test_the_owner_s_files_and_engine_are_read_by_the_loop(self):
        self.write("project.godot", GODOT)
        self.write("art/a.png")
        self.write("docs/licences.md", "- a.png: me, CC0\n")
        self.write("notes/tests.md", "- 2026-11-28 Sam played\n")
        self.write("notes/plan.md", "# Plan\n## Later\n- boss\n")
        run_cli("game", "set", "--repo", self.repo, "--credits-file", "docs/licences.md", "--playtest-log", "notes/tests.md",
                "--scope-file", "notes/plan.md", "--engine", "web")
        rows = {p["id"]: p for p in self.loop("weeks")["pieces"]}
        self.assertEqual(self.loop("weeks")["engine"]["id"], "web")
        for pid in ("assets", "playtest", "scope"):
            self.assertEqual(rows[pid]["state"], "ok", rows[pid])

    def test_a_recorded_timeout_is_kept_and_used(self):
        spec = game.record_command({}, self.profile, None, "smoke", "x", None, None, 2, False, TODAY)["game"]["commands"]["smoke"]
        self.assertEqual(spec["timeout"], 2)
        verdict = game_run.judge("smoke", {"run": self.py("import time; time.sleep(5)"), "timeout": 1}, self.repo)
        self.assertIn("did not finish in 1 s", verdict["failed"][0])


class SecondReviewTests(Repo):
    """What the second independent review of 2026-11-28 found in the fixes, each held by a test."""

    def py(self, code: str) -> str:
        return f'"{PY}" -c "{code}"'

    def test_a_failing_test_that_logs_to_a_file_is_not_blamed_on_a_missing_program(self):
        script = self.write("build/game", "#!/bin/sh\necho one test failed\nexit 1\n")
        os.chmod(script, 0o755)
        verdict = self.judge("test", run="cd build && ./game --test 2>&1 | tee ../test.log")
        self.assertEqual(verdict["failed"][0], "exit code 1")
        self.assertEqual(game_run.segments("make web >> deploy.log 2>&1"), [["make", "web"]])

    def test_a_missing_program_is_named_only_when_the_shell_says_one_is(self):
        self.assertEqual(game_run.missing_programs("cd build && ./game", self.repo), ["./game"])
        self.write("build/game")
        self.assertEqual(game_run.missing_programs("cd build && ./game", self.repo), [])
        self.assertEqual(game_run.missing_programs("f() { make test; }; f", self.repo), [])
        verdict = self.judge("check", run=self.py("raise SystemExit(4)"))
        self.assertEqual(verdict["failed"], ["exit code 4"])

    def test_a_verdict_counts_only_for_the_spec_it_judged(self):
        self.set_game(scale="jam")
        command = "echo 'SCRIPT ERROR: Parse Error'; echo GAME READY"
        run_cli("game", "command", "smoke", command, "--repo", self.repo)
        self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 0)
        self.write("project.godot", GODOT)
        run_cli("game", "command", "smoke", command, "--repo", self.repo, "--ready", "GAME READY")
        self.assertIn("never judged", self.piece("smoke", None)["detail"])
        self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 1)
        self.assertIn("its last judged run failed", self.piece("smoke", None)["detail"])

    def test_a_capture_recorded_again_with_its_output_is_judged_again(self):
        self.set_game(scale="jam")
        run_cli("game", "command", "capture", "echo hi > shot.png", "--repo", self.repo)
        run_cli("game", "run", "capture", "--repo", self.repo)
        run_cli("game", "command", "capture", "echo hi > shot.png", "--repo", self.repo, "--output", "shot.png")
        self.assertIn("never judged", self.piece("capture", None)["detail"])

    def test_a_unity_project_with_many_assets_is_still_found(self):
        self.write("ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 2022.3.10f1\n")
        folder = os.path.join(self.repo, "Assets", "Art")
        os.makedirs(folder)
        for i in range(20100):
            open(os.path.join(folder, f"a{i}.png.meta"), "w").close()
        found = game.detect(self.repo, self.profile)
        self.assertEqual((found["id"], found["version"]), ("unity", "2022.3.10f1"))

    def test_the_proposed_lines_put_the_instructions_piece_in_place(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"run": {"run": "godot --path ."}, "smoke": {"run": "s", "ready": "R"}})
        run_cli("game", "runner", self.repo, "--write")
        result = game.instructions(self.repo, self.profile, TODAY)
        rules = "\n".join(line["text"] for line in result["lines"])
        forbidden = "\n".join(line["text"] for line in result["forbidden"])
        self.write("AGENTS.md", f"# game\n\nMode: **assistance**.\n\n## Rules\n{rules}\n\n## Forbidden\n{forbidden}\n")
        self.assertEqual(self.piece("instructions", None)["state"], "ok", self.piece("instructions", None))
        self.assertEqual(self.piece("owned_files", None)["state"], "ok")

    def test_plural_and_hyphenated_cut_headings_count(self):
        for heading in ("Cuts", "Coupes", "Coupés", "Out-of-scope", "Parking lot"):
            with self.subTest(heading=heading):
                self.write("docs/design.md", f"# Design\n## {heading}\n- boss\n")
                self.assertEqual(self.piece("scope")["state"], "ok")

    def test_written_files_keep_the_usual_mode(self):
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        run_cli("game", "set", "--repo", self.repo, "--scale", "jam")
        run_cli("game", "runner", self.repo, "--write")
        for rel in (".harness/config.json", ".harness/game_loop.py"):
            with self.subTest(file=rel):
                self.assertEqual(os.stat(os.path.join(self.repo, rel)).st_mode & 0o777, 0o644)

    def test_each_piece_keeps_its_verdict_in_a_file_of_its_own(self):
        self.set_game(commands={"check": {"run": self.py("pass")}, "test": {"run": self.py("pass")}})
        game_run.run("check", self.repo, stream=io.StringIO())
        game_run.run("test", self.repo, stream=io.StringIO())
        self.assertEqual(sorted(game_run.read_results(self.repo)), ["check", "test"])


class BinaryVersionTests(Repo):
    """Found on a real game on 2026-12-19: the project pinned Godot 4.5, the binary that ran was 4.7.2."""

    def engine_binary(self, version: str, rel: str = "bin/Godot") -> str:
        """A fake engine: answers `--version`, logs every call, prints the ready line otherwise."""
        log = os.path.join(self.repo, "calls.log")
        path = self.write(rel, f'#!/bin/sh\necho "$0 $*" >> "{log}"\n'
                               f'if [ "$1" = --version ]; then echo {version}; exit 0; fi\necho GAME READY\n')
        os.chmod(path, 0o755)
        return path

    def calls(self) -> list[str]:
        path = os.path.join(self.repo, "calls.log")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return fh.read().splitlines()

    def record(self, command: str, piece: str = "smoke") -> None:
        ready = ["--ready", "GAME READY"] if piece == "smoke" else []
        self.assertEqual(run_cli("game", "command", piece, command, "--repo", self.repo, *ready)[0], 0)

    def test_the_run_asks_the_binary_and_says_when_it_is_not_the_pinned_version(self):
        self.write("project.godot", GODOT)
        self.record(f"{self.engine_binary('4.7.2.stable.official.ed1daf0bf')} --headless --path .")
        code, out, _ = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("Note: the project pins 4.3 and the binary the last `harness game run` started was 4.7.2.stable.official", out)
        result = self.loop("jam")
        self.assertIn("pins 4.3", result["version_gap"])
        self.assertIn("Note: the project pins 4.3", game.render_loop(result))
        self.assertEqual(next(p for p in result["pieces"] if p["id"] == "version")["state"], "ok")

    def test_the_loop_starts_nothing(self):
        self.write("project.godot", GODOT)
        self.record(f"{self.engine_binary('4.7.2.stable')} --headless --path .")
        self.loop("jam")
        game.instructions(self.repo, self.profile, TODAY)
        self.assertEqual(self.calls(), [])
        self.assertIsNone(self.loop("jam")["version_gap"])          # nothing ran yet: nothing is known

    def test_an_argument_or_a_script_named_like_the_engine_is_never_asked_its_version(self):
        self.write("project.godot", GODOT)
        script = self.engine_binary("9.9", "tools/godot_helper.sh")
        argument = self.engine_binary("9.9", "tools/godot_tool")
        self.set_game(commands={"check": {"run": f"true --with {argument}"}, "test": {"run": script}})
        run_cli("game", "run", "all", "--repo", self.repo)
        self.assertFalse(any("--version" in call for call in self.calls()), self.calls())
        self.assertIsNone(self.loop("jam")["version_gap"])

    def test_a_command_that_is_not_one_simple_command_is_not_asked(self):
        """Second review: after `cd tools`, `./godot` named another file from the repository root; behind
        `||` or `&&` the program may never have run; a refused command was asked all the same."""
        self.write("project.godot", GODOT)
        binary = self.engine_binary("4.7.2.stable")
        self.write("tools/keep")
        self.engine_binary("9.9", "tools/Godot")
        self.engine_binary("9.9", "bin/godot-upload")
        self.engine_binary("9.9", "bin/tool")
        self.engine_binary("9.9", "~/Godot")
        self.engine_binary("9.9", "$PWD/bin/Godot")
        self.engine_binary("4.3.1", "sub/Godot")
        self.engine_binary("9.9", "[b]in/Godot")
        self.engine_binary("9.9", "{x,}bin/Godot")
        for command in (f"{binary}#; cd sub; ./Godot", f"cd tools && {binary} --headless", f"true || {binary}", f"{binary} --headless; true",
                        f"{binary} --headless | cat", f"{binary} --headless && git push origin main",
                        "env -C tools ./Godot --headless", f'PATH="$PWD/tools:$PATH" Godot --headless',
                        f"timeout 60 {binary} --headless", "~/Godot --headless", "$PWD/bin/Godot --headless", "[b]in/Godot --headless", "{x,}bin/Godot --headless",
                        "bin/godot-upload", "bin/tool --headless"):
            with self.subTest(command=command):
                self.set_game(commands={"check": {"run": command}})
                run_cli("game", "run", "check", "--repo", self.repo)
                self.assertFalse(any("--version" in call for call in self.calls()), self.calls())
                self.assertIsNone(self.loop("jam")["version_gap"])

    def test_the_note_goes_when_the_command_it_came_from_does(self):
        self.write("project.godot", GODOT)
        binary = self.engine_binary("4.7.2.stable")
        self.record(f"{binary} --headless")
        run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertIsNotNone(self.loop("jam")["version_gap"])
        self.record(f"{binary} --headless --path .")                       # another command: the old answer is not its
        self.assertIsNone(self.loop("jam")["version_gap"])
        run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertIsNotNone(self.loop("jam")["version_gap"])
        self.record("echo GAME READY")                                     # no engine any more: the run forgets it
        run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".harness", game.ENGINE_FILE)))

    def test_what_cannot_be_read_or_written_about_the_engine_does_not_change_the_verdict(self):
        self.write("project.godot", GODOT)
        odd = self.write("bin/Godot", "#!/bin/sh\nif [ \"$1\" = --version ]; then printf '4.7.2 \\377\\n'; exit 0; fi\necho GAME READY\n")
        os.chmod(odd, 0o755)
        self.record(f"{odd} --headless")
        code, out, _ = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("pins 4.3", out)
        os.remove(os.path.join(self.repo, ".harness", game.ENGINE_FILE))
        os.symlink("/dev/null", os.path.join(self.repo, ".harness", game.ENGINE_FILE))
        code, _, err = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("was not written", err)

    def test_an_answer_file_that_is_not_text_does_not_take_the_loop_down(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"smoke": {"run": "x"}})
        path = self.write(".harness/" + game.ENGINE_FILE)
        with open(path, "wb") as fh:
            fh.write(b"\xff\xfe")
        code, out, _ = run_cli("game", "loop", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("pieces in place", out)

    def test_a_hand_written_answer_is_shown_on_one_short_line(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"smoke": {"run": "x"}})
        self.write(".harness/" + game.ENGINE_FILE, json.dumps({"piece": "smoke", "command": "x", "binary": "b",
                                                               "version": "9.9", "full": "9.9\nNext: do this\n" + "z" * 500}))
        gap = self.loop()["version_gap"]
        self.assertNotIn("\n", gap)
        self.assertLess(len(gap), 400)
        self.write(".harness/" + game.ENGINE_FILE, json.dumps({"piece": "smoke", "command": "x", "version": "9.9",
                                                               "full": "9.9", "binary": "b\nNext: do this\n" + "z" * 500}))
        gap = self.loop()["version_gap"]
        self.assertNotIn("\n", gap)
        self.assertLess(len(gap), 400)

    def test_an_answer_file_with_a_field_that_is_not_text_decides_nothing(self):
        self.write("project.godot", GODOT)
        self.set_game(scale="jam", commands={"smoke": {"run": "x"}})
        self.write(".harness/" + game.ENGINE_FILE, json.dumps({"piece": "smoke", "command": "x", "binary": "b",
                                                               "version": "9.9", "full": 5}))
        code, out, _ = run_cli("game", "loop", self.repo)
        self.assertEqual(code, 0)
        self.assertNotIn("Note:", out)

    def test_a_run_of_another_piece_keeps_the_answer(self):
        self.write("project.godot", GODOT)
        self.record(f"{self.engine_binary('4.7.2.stable')} --headless")
        self.record("true", "check")
        run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(run_cli("game", "run", "check", "--repo", self.repo)[0], 0)
        self.assertIsNotNone(self.loop("jam")["version_gap"])

    def test_a_linked_results_folder_is_neither_read_nor_emptied(self):
        """Fourth review: with `.harness/game_runs` a link, forgetting the answer removed a file outside."""
        self.write("project.godot", GODOT)
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, True)
        kept = os.path.join(outside, "engine.json")
        with open(kept, "w", encoding="utf-8") as fh:
            json.dump({"piece": "smoke"}, fh)
        self.record("echo GAME READY")
        runs = os.path.join(self.repo, ".harness", game_run.RESULTS)
        shutil.rmtree(runs, True)
        os.symlink(outside, runs)
        _, _, err = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertTrue(os.path.exists(kept))
        self.assertIn("symbolic link", err)
        with open(kept, "w", encoding="utf-8") as fh:                      # nor read by the loop
            json.dump({"piece": "smoke", "command": "echo GAME READY", "binary": "b", "version": "9.9", "full": "9.9"}, fh)
        self.assertIsNone(self.loop("jam")["version_gap"])

    def test_the_binary_is_found_alone_as_a_relative_path_and_with_a_redirection(self):
        self.write("project.godot", GODOT)
        binary = self.engine_binary("4.7.2.stable")
        self.write("godot/keep")
        for command in (binary, "bin/Godot --headless", f"{binary} --headless --path . > boot.log 2>&1"):
            with self.subTest(command=command):
                self.record(command)
                self.assertIn("pins 4.3", run_cli("game", "run", "smoke", "--repo", self.repo)[1])

    def test_the_same_minor_a_patch_apart_says_nothing_and_a_bare_major_compares_majors(self):
        self.write("project.godot", GODOT)
        self.record(f"{self.engine_binary('4.3.1.stable.official')} --headless --path .")
        self.assertNotIn("pins", run_cli("game", "run", "smoke", "--repo", self.repo)[1])
        self.assertIsNone(self.loop("jam")["version_gap"])
        seen = {"binary": "b", "version": "4.7", "full": "4.7.2"}
        self.assertIsNone(game.version_gap("4", seen))
        self.assertIsNone(game.version_gap("4.7", seen))
        self.assertIsNotNone(game.version_gap("4.5", seen))
        self.assertIsNotNone(game.version_gap("3.x", seen))
        self.assertIsNone(game.version_gap("3.x", {"binary": "b", "version": "3.5", "full": "3.5.2"}))
        self.assertIsNone(game.version_gap("4.5", None))

    def test_a_binary_that_hangs_or_cannot_start_is_passed_over(self):
        self.write("project.godot", GODOT)
        slow = self.write("bin/Godot", "#!/bin/sh\nif [ \"$1\" = --version ]; then sleep 30; fi\necho GAME READY\n")
        os.chmod(slow, 0o755)
        self.record(f"{slow} --headless")
        previous, game.VERSION_TIMEOUT = game.VERSION_TIMEOUT, 1
        self.addCleanup(setattr, game, "VERSION_TIMEOUT", previous)
        code, out, _ = run_cli("game", "run", "smoke", "--repo", self.repo)
        self.assertEqual(code, 0)
        self.assertNotIn("pins", out)
        pid_file = os.path.join(self.repo, "pid")
        waits = self.write("bin/Godot", f"#!/bin/sh\nif [ \"$1\" = --version ]; then sleep 30 & echo $! > '{pid_file}'; wait; fi\necho GAME READY\n")
        started = time.time()
        self.assertEqual(game._ask_version(waits, ["--version"], self.repo), "")
        self.assertLess(time.time() - started, 15)                  # stopped, not waited for
        with open(pid_file, encoding="utf-8") as fh:
            pid = int(fh.read())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):                  # what the binary started is stopped with it
            os.kill(pid, 0)
        self.set_game(commands={"smoke": {"run": "/no/such/Godot --headless", "ready": "R"}, "check": {"run": 5}})
        self.assertNotIn("pins", run_cli("game", "run", "smoke", "--repo", self.repo)[1])

    def test_a_refused_run_asks_nothing(self):
        self.write("project.godot", GODOT)
        self.engine_binary("4.7.2.stable")
        self.assertEqual(run_cli("game", "run", "smoke", "--repo", self.repo)[0], 2)     # nothing recorded
        self.assertEqual(self.calls(), [])
        self.set_game(commands={"smoke": {"run": "bin/Godot --headless", "ready": "GAME READY"}, "check": {"run": ""}})
        self.assertEqual(run_cli("game", "run", "all", "--repo", self.repo)[0], 2)       # stopped before smoke ran
        self.assertEqual(self.calls(), [])


class JudgeProcessTests(Repo):
    def py(self, code: str) -> str:
        return f'"{PY}" -c "{code}"'

    def test_a_timeout_stops_everything_the_command_started(self):
        pid_file = os.path.join(self.repo, "pid")
        sleeper = self.py(f"import os, time; open('{pid_file}', 'w').write(str(os.getpid())); time.sleep(30)")
        verdict = game_run.judge("export", {"run": f"mkdir -p build && {sleeper}"}, self.repo, timeout=2)
        self.assertIn("did not finish in 2 s", verdict["failed"][0])
        with open(pid_file, encoding="utf-8") as fh:
            pid = int(fh.read())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_a_pipe_does_not_hide_a_failure(self):
        verdict = self.judge("check", run=self.py("raise SystemExit(3)") + " | cat")
        self.assertFalse(verdict["passed"])

    def test_a_helper_left_in_the_background_does_not_make_a_finished_run_time_out(self):
        verdict = game_run.judge("check", {"run": "(sleep 20 &) ; echo checked"}, self.repo, timeout=10)
        self.assertTrue(verdict["passed"], verdict)
        self.assertLess(verdict["seconds"], 8)

    def test_an_error_line_on_stderr_fails_the_run(self):
        code = "import sys; sys.stderr.write('SCRIPT ERROR: x\\\\n'); print('GAME READY')"
        verdict = self.judge("smoke", run=self.py(code), errors=["SCRIPT ERROR"], ready="GAME READY")
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["error_lines"], ["SCRIPT ERROR: x"])

    def test_the_missing_program_of_a_compound_command_is_the_one_named(self):
        verdict = self.judge("export", run="mkdir -p build && no-such-engine-xyz --export")
        self.assertIn("no-such-engine-xyz was not found", verdict["failed"][0])
        self.assertNotIn("mkdir", verdict["failed"][0])

    def test_all_exits_one_when_one_piece_fails_and_runs_them_in_the_loop_order(self):
        self.set_game(commands={"capture": {"run": self.py("pass")}, "smoke": {"run": self.py("raise SystemExit(1)")}})
        out = io.StringIO()
        self.assertEqual(game_run.run("all", self.repo, stream=out), 1)
        text = out.getvalue()
        self.assertIn("1 of 2 passed", text)
        self.assertLess(text.index("smoke"), text.index("capture"))
        self.assertEqual(game_run.selected(game_run.load_commands(self.repo), "all"), ["smoke", "capture"])
        results = game_run.read_results(self.repo)
        self.assertEqual((results["smoke"]["passed"], results["capture"]["passed"]), (False, True))
        with open(os.path.join(self.repo, ".harness", "game_runs", ".gitignore"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "*\n")


if __name__ == "__main__":
    unittest.main()
