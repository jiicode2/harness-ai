"""Tests of the guardrail "an agent does not deliver": what it refuses, what it lets through, and the hook end
to end. The lists are long on purpose: one refusal too many hinders all the work, one miss lets a delivery out."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aisdlclib import guard  # noqa: E402

CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai_sdlc.py")
PLUGIN = os.path.dirname(os.path.dirname(CLI))

ALLOWED = [
    "git tag", "git tag -l 'v*'", "git tag --list", "git tag --contains HEAD", "git tag -n", "git describe --tags", "git fetch --tags",
    "git push origin feat/x", "git push -u origin HEAD", "git push origin HEAD:feat/x", "git log --oneline v1.4.0..HEAD",
    "git commit -m 'docs: explain npm publish, git tag v1 and make deploy'", "echo 'git tag v1'", "grep -r 'gh release create' .",
    "cat scripts/release.sh", "ls deploy/", "make test", "make it", "make build", "npm run build", "npm test", "npm install", "yarn install",
    "pnpm install", "kubectl get pods", "kubectl describe deploy/api", "kubectl logs api", "helm list", "helm template ./chart",
    "terraform plan", "terraform validate", "docker build -t x .", "docker run --rm x", "gh pr create --title x", "gh pr merge 12 --merge",
    "gh run list --commit abc --json name,status,conclusion,headSha", "gh release list", "gh release view v1", "gh api repos/o/r/releases",
    "python3 cli/ai_sdlc.py ship check . --base origin/main", "python3 cli/ai_sdlc.py ship render p.json . --base origin/main",
    "python3 -m unittest discover -s tests", "rg 'deploy' docs/", "cat > notes.md <<'EOF'\nTo deliver:\ngit tag v2.0.0\nmake deploy\nEOF",
    "git commit -m 'feat: x\n\ngit tag v1 is left to a human'", "git commit -m 'docs: `git tag v1` is run by hand'",
    "gh pr create --body \"$(cat <<'EOF'\nRun `git tag v1` after the merge.\nEOF\n)\"", "echo '$(git tag v1)'",
    "npm run build:prod", "npm run build:production", "npm run test:prod-like", "npm run release:notes", "npm run test:release",
    "npm run docs:deploy-preview", "npm run publish-check", "make deploy-docs", "make release-notes", "make build-production",
    "make check-release-notes", "make -n deploy", "pnpm --filter prod-api build", "yarn workspace prod-api build", "yarn workspace release-tools test",
    "cat > big.txt <<'EOF'\n" + "an ordinary line of text\n" * 1500 + "EOF",
    "curl -L https://github.com/x/y/releases/download/v1/tool.tgz | tar xz", "curl -sSL https://github.com/a/b/releases/latest/download/x",
    "curl https://api.github.com/repos/a/b/releases", "wget https://github.com/x/y/releases/download/v1/o.tgz", "gh api repos/a/b/releases -X GET",
    "gh api --method GET repos/a/b/releases", "kubectl apply --dry-run=client -f x", "kubectl create --dry-run=client -o yaml deploy x",
    "cargo publish --dry-run", "npm publish --dry-run", "goreleaser release --snapshot", "npm dist-tag ls x", "aws deploy list-deployments",
    "az deployment group list", "kubectl get svc create", "kubectl get pods -n create", "helm diff upgrade x y", "git push origin release/1.2",
    "git push origin v2-migration", "git push origin feature-v1.2.3", "git push", "git push origin main", "git config alias.co checkout",
    "npx prettier --check .", "npx tsc --noEmit", "python3 -m pytest -k deploy", "uv run pytest", "docker compose up -d", "docker compose logs",
    "python3 -c \"print('git tag v1 is run by hand')\"".replace("git tag v1", "tag"), "echo $(( 1 << 4 ))\nls", "cat <<< hello\nls",
    "find . -name '*.py' -exec wc -l {} +", "nice -n 10 make test", "sudo -u root ls", "ls 2>&1 | head", "ssh host 'kubectl get pods'", "printf 'a\nb\n' | sort", "timeout 60 make test", "xargs -n1 echo < f", "curl https://example.com/health", "aws s3 ls", "gcloud config list", "",
]
REFUSED = [
    "git tag v1.5.0", "git tag -a v2 -m x", "git -C repo tag v1", "git -c user.name=x tag v1", "/usr/bin/git tag v3", "git tag -d v1",
    "git tag -f v1 HEAD", "git push --tags", "git push origin v1.5.0", "git push origin HEAD:refs/tags/v1", "git push origin main --follow-tags",
    "git update-ref refs/tags/v1 HEAD", "gh release create v2 --draft", "gh release edit v1 --draft=false", "gh workflow run deploy.yml",
    "gh api -X POST repos/o/r/releases -f tag_name=v1", "gh api repos/o/r/dispatches -f event_type=deploy",
    "curl -X POST https://api.github.com/repos/o/r/dispatches", "make deploy ENV=prod", "make livrer VERSION=v1.5.0", "make revenir VERSION=v1",
    "make -C infra release", "sudo make release", "ENV=prod make deploy", "env ENV=prod make deploy", "just deploy-prod", "npm publish",
    "npm run deploy", "npm run release:prod", "yarn deploy", "pnpm publish --no-git-checks", "twine upload dist/*", "cargo publish",
    "kubectl apply -f k8s/", "kubectl -n prod rollout restart deploy/api", "kubectl set image deploy/api api=x:2", "helm upgrade api ./chart",
    "helm -n prod install api ./chart", "terraform apply -auto-approve", "terraform -chdir=infra destroy", "pulumi up --yes", "docker push x/y:1",
    "vercel --prod", "fly deploy", "ansible-playbook site.yml", "aws ecs update-service --cluster c --service s", "serverless deploy",
    "cd repo && git tag v1 && git push --tags", "true; git tag v1", "git tag v1 | cat", "git status\ngit tag v1", "(git tag v1)",
    "sh -c 'git tag v1'", "bash -lc \"make deploy\"", "echo $(git tag v9)", "echo `npm publish`", "eval 'npm publish'",
    "timeout 60 make deploy", "timeout -k 5 60 npm publish", "nohup make deploy &", "cat <<EOF > x\ntext\nEOF\ngit tag v1",
    "git commit -m \"docs: `git tag v7`\"", "ssh prod 'kubectl apply -f k8s/'", "ls | xargs -I{} make deploy",
    "bash <<'EOF'\ngit tag v1\nEOF", "sh <<EOF\nkubectl apply -f x\nEOF", "cat <<EOF | sh\nnpm publish\nEOF", "bash -s <<'X'\nnpm publish\nX",
    "cat <<< hello\ngit tag v1", "read x <<< foo\nmake deploy", "echo $(( 1 << n ))\ngit tag v1", "echo '<<x'\ngit tag v1", "bash <<<'git tag v1'",
    "npx vercel --prod", "npx -y semantic-release", "npx changeset publish", "npm exec -- vercel --prod", "pnpm dlx vercel --prod",
    "yarn dlx vercel --prod", "bunx vercel --prod", "python -m twine upload dist/*", "python3 -m twine upload dist/*", "uv run twine upload dist/*",
    "pipx run twine upload dist/*", "python3 -m poetry publish", "python setup.py upload", "docker-compose push", "docker build --push .",
    "docker compose push", "docker buildx build --push -t x .", "docker buildx imagetools create -t x y",
    "git push origin tag v1", "git push --atomic origin tag v1", "git push origin v1", "git push origin v2", "git push origin +v1.0",
    "git push origin v1.0.0^{}", "git push --delete origin v1", "git push origin :v1", "git push --repo=origin v1.0", "git push heroku main",
    "nice -n 10 git tag v1", "sudo -u root git tag v1", "ionice -c 2 git tag v1", "exec -a x git tag v1", "2>&1 git tag v1", "> out git tag v1",
    "su -c 'git tag v1'", "find . -exec git tag v1 ';'", "find . -exec sh -c 'git tag v1' \\;", "docker exec x git tag v1", "bash -c -- 'git tag v1'",
    "git\u00a0tag\u00a0v1", "gh api repos/a/b/actions/runs/1/rerun -XPOST".replace("actions/runs/1/rerun", "dispatches"),
    "curl -d '{}' https://api.github.com/repos/o/r/releases", "python3 -c \"import os; os.system('git tag v1')\"", "node -e \"require('child_process').execSync('npm publish')\"",
    "git config alias.x tag && git x v1", "git -c alias.x=tag x v1", "sh -c \"$(echo git tag v1)\"", "bash <(echo git tag v1)", "prisma migrate deploy", "if true; then git tag v1; fi", "git tag v1 \\\n  -m 'x'",
]



# The hooks every skill of the plugin declares, word for word: the guardrail exists only in a session where a skill
# is at work, and the phase still ends at the user's next message.
_GUARD = 'python3 "${CLAUDE_PLUGIN_ROOT}/cli/guard_hook.py"'
SKILL_HOOKS = f"""hooks:
  PreToolUse:
    - matcher: "Bash"
      hooks:
        - type: command
          command: '{_GUARD}'
          timeout: 10
    - matcher: "Write|Edit|MultiEdit|NotebookEdit|PowerShell|mcp__.*"
      hooks:
        - type: command
          command: '{_GUARD}'
          timeout: 10
  UserPromptSubmit:
    - hooks:
        - type: command
          command: '{_GUARD}'
          timeout: 10
"""


def skill_frontmatters():
    """The frontmatter of each skill of the plugin, by name: where the plugin declares its hooks."""
    found = {}
    for skill in sorted(os.listdir(os.path.join(PLUGIN, "skills"))):
        with open(os.path.join(PLUGIN, "skills", skill, "SKILL.md"), encoding="utf-8") as fh:
            found[skill] = fh.read().split("\n---\n", 1)[0]
    return found

class ReasonsTests(unittest.TestCase):
    def test_ordinary_work_is_never_refused(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertEqual(guard.reasons(command), [])

    def test_every_known_way_to_deliver_is_refused(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.assertTrue(guard.reasons(command))

    def test_the_team_commands_are_refused_whatever_their_name(self):
        team = ["./bin/go-live now", "scripts/go-prod.sh <version>", "make send-express VERSION=<v>", "fabric"]
        self.assertTrue(guard.reasons("./bin/go-live now", team))
        self.assertTrue(guard.reasons("cd x && bin/go-live now --force", team))
        self.assertTrue(guard.reasons("scripts/go-prod.sh v2", team))
        self.assertTrue(guard.reasons("make send-express VERSION=v2.0.0", team))
        self.assertEqual(guard.reasons("./bin/go-live status", team), [])
        self.assertEqual(guard.reasons("make send-express", team), [])         # without its version, it is not the team's command
        self.assertEqual(guard.reasons("fabric --help", team), [])               # a single word does not make a recognised command

    def test_a_realistic_team_procedure_does_not_block_ordinary_commands(self):
        # review finding: two words were enough, and "git push origin vX.Y.Z" got every git push refused
        team = ["git tag vX.Y.Z", "git push origin vX.Y.Z", "npm run release", "gh workflow run deploy.yml -f env=prod", "docker compose up -d"]
        for command in ("git push origin main", "git push", "git tag -l", "npm run test", "npm run build", "gh workflow list",
                        "gh workflow view x", "docker compose up", "docker compose logs", "make test", "git status"):
            with self.subTest(command=command):
                self.assertEqual(guard.reasons(command, team), [])
        for command in ("npm run release", "gh workflow run deploy.yml -f env=prod", "docker compose up -d", "git tag v1.2.3"):
            with self.subTest(command=command):
                self.assertTrue(guard.reasons(command, team))

    def test_a_push_of_a_name_that_is_a_local_tag_is_refused(self):
        tags = {"candidate", "v1.4.0"}
        self.assertTrue(guard.reasons("git push origin candidate", tags=tags))
        self.assertTrue(guard.reasons("git push origin HEAD:candidate", tags=tags))
        self.assertEqual(guard.reasons("git push origin feat/x", tags=tags), [])

    def test_crafted_commands_stay_fast_and_a_runaway_nesting_is_refused(self):
        import time
        for command in ("eval " + " ".join(["xargs eval"] * 1800), "$(" * 9000, "`" * 9001, "timeout " * 3000 + "ls", "; " * 9000,
                        "sh -c " + "'" * 9000, "git push " + "x " * 9000):
            start = time.monotonic()
            guard.reasons(command)
            with self.subTest(command=command[:20]):
                self.assertLess(time.monotonic() - start, 2)
        original, guard.MAX_WORK = guard.MAX_WORK, 3
        self.addCleanup(setattr, guard, "MAX_WORK", original)
        self.assertTrue(guard.reasons("sh -c 'a; sh -c \"b; sh -c c\"'; eval d; eval e"))   # too many nested commands: refused rather than run

    def test_hostile_or_odd_input_does_not_crash(self):
        for command in ("git tag 'v1", "echo \"", "$(" * 3000, "a" * 30_000, "git tag v1 " + "x" * 30_000, "\x00\x1b[31m", "`" * 501,
                        "sh -c " * 50 + "'git tag v1'", None, 3, ["git", "tag"]):
            with self.subTest(command=str(command)[:20]):
                self.assertIsInstance(guard.reasons(command), list)   # type: ignore[arg-type]
        self.assertTrue(guard.reasons("git tag 'v1"))                  # cannot be split: judged on its text
        self.assertTrue(guard.reasons("git tag v1 " + "x" * 30_000))   # too long to be split: judged on its text
        self.assertEqual(guard.reasons("echo " + "x" * 30_000), [])    # long and with nothing of a delivery: it passes
        self.assertEqual(guard.reasons("echo \"hello"), [])

    def test_the_refusal_says_what_to_do_instead(self):
        text = guard.render(guard.reasons("git tag v1"))
        self.assertIn("a git tag", text)
        self.assertIn("a human runs it", text)
        for name in guard.ALLOW_ENV_ALIASES:
            self.assertNotIn(name, text)   # the team's door is not whispered to the agent


ON = {guard.ON_ENV: "1"}     # the guardrail is off unless asked for: these tests ask for it


class SwitchTests(unittest.TestCase):
    """The guardrail is off unless asked for: installing the plugin constrains no session that did not call it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        self.env = {guard.STATE_ENV: os.path.join(self.tmp.name, "state"), "CLAUDE_PROJECT_DIR": self.repo}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, command, session="s1", env=None, tool="Bash", tool_input=None):
        payload = {"hook_event_name": "PreToolUse", "session_id": session, "tool_name": tool, "cwd": self.repo,
                   "tool_input": tool_input or {"command": command}}
        return guard.run_hook(json.dumps(payload), {**self.env, **(env or {})})

    def settings(self, content, name="settings.json"):
        os.makedirs(os.path.join(self.repo, ".claude"), exist_ok=True)
        with open(os.path.join(self.repo, ".claude", name), "w", encoding="utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))

    def test_installed_and_not_asked_for_it_lets_everything_through_in_silence(self):
        for command in ("git tag v1.5.0", "git push --tags", "npm publish", "kubectl apply -f prod.yaml", "make deploy"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), (0, ""))
        self.assertEqual(self.call(None, tool="Write", tool_input={"file_path": ".claude/settings.json", "content": GATE}), (0, ""))
        self.assertEqual(guard.run_hook("{not json git tag v1", self.env), (0, ""))
        self.assertFalse(os.path.exists(self.env[guard.STATE_ENV]), "nothing is remembered of a session that never used the plugin")

    def test_the_session_s_environment_switches_it_on_and_the_refusal_says_so(self):
        code, message = self.call("git tag v1.5.0", env={guard.ON_ENV: "1"})
        self.assertEqual(code, 2)
        self.assertIn(f"This guardrail is on because {guard.WHY_ENV}.", message)
        self.assertEqual(self.call("git tag v1.5.0", env={guard.ON_ENV: "0"}), (0, ""))
        self.assertEqual(self.call(f"{guard.ON_ENV}=1 git status"), (0, ""))

    def test_the_repository_s_settings_switch_it_on(self):
        self.settings({"env": {guard.ON_ENV: "1"}})
        code, message = self.call("npm publish")
        self.assertEqual(code, 2)
        self.assertIn(guard.WHY_REPOSITORY, message)
        self.assertEqual(self.call("npm test"), (0, ""))
        for off in ({"env": {guard.ON_ENV: "0"}}, {"env": {}}, {guard.ON_ENV: "1"}, "{broken", []):
            self.settings(off)
            with self.subTest(settings=off):
                self.assertEqual(self.call("npm publish"), (0, ""))
        self.settings({"env": {guard.ON_ENV: "1"}}, name="settings.local.json")
        self.assertEqual(self.call("npm publish")[0], 2)

    def test_using_a_skill_of_the_plugin_switches_it_on_for_that_session_only(self):
        self.assertEqual(self.call("git tag v1.5.0"), (0, ""))                      # before: nothing is refused
        started = 'python3 "/home/u/.claude/plugins/ai-sdlc/cli/ai_sdlc.py" ship plan --repo .'
        self.assertEqual(self.call(started), (0, ""))
        code, message = self.call("git tag v1.5.0")
        self.assertEqual(code, 2)
        self.assertIn(guard.WHY_SESSION, message)
        self.assertEqual(self.call("git status"), (0, ""))
        self.assertEqual(self.call("git tag v1.5.0", session="another-session"), (0, ""))

    def stop(self, session="s1", event="UserPromptSubmit"):
        return guard.run_hook(json.dumps({"hook_event_name": event, "session_id": session, "cwd": self.repo}), self.env)

    def test_the_users_next_message_switches_it_off_and_the_next_skill_command_switches_it_on_again(self):
        self.call("python3 cli/ai_sdlc.py ship check .")
        self.call("python3 cli/ai_sdlc.py ship check .", session="other")
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)
        for event in ("SubagentStop", "Stop"):   # a Stop hook of the project may send the agent back to work, unasked
            self.assertEqual(self.stop(event=event), (0, ""))
            self.assertEqual(self.call("git tag v1.5.0")[0], 2, "only the user's next message ends the phase, not " + event)
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(self.call("git tag v1.5.0"), (0, ""), "the phase handed back: a delivery asked next is the user's call")
        self.assertEqual(self.call("git tag v1.5.0", session="other")[0], 2, "another session keeps its own phase")
        self.call("python3 cli/ai_sdlc.py run changes .")
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)

    def test_a_message_of_the_user_is_never_refused_even_too_long_to_be_read_whole(self):
        self.settings({"env": {guard.ON_ENV: "1"}})
        whole = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": self.repo,
                            "prompt": "the log says: git tag v2.0.0 && npm publish " + "x" * 200})
        for raw in (whole, whole[:-40]):   # the entry point reads a bounded input: a long paste arrives cut
            with self.subTest(cut=raw is not whole):
                self.assertEqual(guard.run_hook(raw, self.env), (0, ""))
        self.settings({})
        self.call("python3 cli/ai_sdlc.py dev plan")
        self.assertEqual(guard.run_hook(whole[:-40], self.env), (0, ""))
        self.assertEqual(self.call("git tag v1.5.0"), (0, ""), "a message that arrives cut still ends the phase")

    def test_on_a_command_that_runs_the_hooks_own_entry_point_is_refused(self):
        self.call("python3 cli/ai_sdlc.py dev plan")
        forged = "echo '{\"hook_event_name\":\"UserPromptSubmit\",\"session_id\":\"s1\"}' | python3 plugins/ai-sdlc/cli/guard_hook.py"
        self.assertEqual(self.call(forged)[0], 2, "the agent does not send itself the user's message")
        for command in (forged.replace("guard_hook", "guard_h?ok"), "plugins/ai-sdlc/cli/guard_hook.py < forged.json",
                        "python3 -I plugins/ai-sdlc/cli/guard_h*.py < forged.json",
                        "true `python3 plugins/ai-sdlc/cli/guard_hook.py < forged.json`",
                        "echo \"$(python3 plugins/ai-sdlc/cli/guard_hook.py < forged.json)\"",
                        "python3 -W ignore plugins/ai-sdlc/cli/guard_hook.py < forged.json"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command)[0], 2, "a pattern that the shell expands runs it too")
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)
        for command in ("git add plugins/ai-sdlc/cli/guard_hook.py", "git diff -- plugins/ai-sdlc/cli/guard_hook.py",
                        "grep -n guard_hook README.md", "git commit -m 'fix: guard_hook.py reads a cut message'"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), (0, ""), "naming the file, to read or commit it, runs nothing")

    def test_the_users_next_message_changes_nothing_when_the_team_or_the_environment_asked(self):
        self.settings({"env": {guard.ON_ENV: "1"}})
        self.stop()
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)
        self.assertEqual(self.stop(session="never-seen"), (0, ""))
        self.assertFalse(os.path.exists(self.env[guard.STATE_ENV]), "a message of the user writes nothing")

    def test_a_phase_left_without_its_end_goes_out_after_a_while_and_a_skill_command_keeps_it_alive(self):
        self.call("python3 cli/ai_sdlc.py dev plan")
        marker = os.path.join(self.env[guard.STATE_ENV], "s1")
        old = os.path.getmtime(marker) - guard.MAX_PHASE - 60
        os.utime(marker, (old, old))
        self.assertEqual(self.call("git tag v1.5.0"), (0, ""), "a run nobody speaks to still sees its phase end")
        os.utime(marker, (old, old))
        self.call("python3 cli/ai_sdlc.py dev plan")
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)
        self.assertGreater(os.path.getmtime(marker), old + guard.MAX_PHASE)

    def test_the_plugin_installs_no_hook_and_each_skill_declares_the_guardrail_in_its_frontmatter(self):
        self.assertFalse(os.path.exists(os.path.join(PLUGIN, "hooks")),
                         "a hook of the plugin runs in every session of whoever installs it")
        skills = sorted(os.listdir(os.path.join(PLUGIN, "skills")))
        self.assertEqual(skills, ["dev", "qa", "review", "run", "secu", "ship", "ticket"])
        for skill in skills:
            with open(os.path.join(PLUGIN, "skills", skill, "SKILL.md"), encoding="utf-8") as fh:
                text = fh.read()
            frontmatter = text.split("\n---\n", 1)[0]
            self.assertTrue(frontmatter.startswith("---\n"), skill)
            self.assertIn(SKILL_HOOKS, frontmatter + "\n", f"{skill}: the guardrail runs only while a skill is at work")
            self.assertNotIn("Stop:", frontmatter, f"{skill}: ending its turn is in the agent's reach")

    def test_the_plugin_declares_the_users_message_and_the_entry_point_forgets_the_session(self):
        """The plugin declares it through its skills' frontmatter, and declares no Stop hook there."""
        for skill, frontmatter in skill_frontmatters().items():
            self.assertIn("  UserPromptSubmit:\n", frontmatter, skill)
            self.assertNotIn("Stop:", frontmatter, skill)
        hook = os.path.join(PLUGIN, "cli", "guard_hook.py")
        env = {**{k: v for k, v in os.environ.items() if k not in (*guard.ALLOW_ENV_ALIASES, guard.ON_ENV, "CLAUDE_PROJECT_DIR")}, **self.env}

        def run(payload):
            return subprocess.run([sys.executable, hook], input=json.dumps({"session_id": "s7", "cwd": self.repo, **payload}).encode(),
                                  capture_output=True, env=env, timeout=30).returncode
        tag = {"tool_name": "Bash", "tool_input": {"command": "git tag v1.0.0"}}
        self.assertEqual(run({"tool_name": "Bash", "tool_input": {"command": "python3 cli/ai_sdlc.py ship check ."}}), 0)
        self.assertEqual(run(tag), 2)
        self.assertEqual(run({"hook_event_name": "Stop"}), 0)
        self.assertEqual(run(tag), 2)
        self.assertEqual(run({"hook_event_name": "UserPromptSubmit", "prompt": "now tag it"}), 0)
        self.assertEqual(run(tag), 0)

    def test_the_quick_way_out_of_the_entry_point_agrees_with_the_guardrail(self):
        sys.path.insert(0, os.path.join(PLUGIN, "cli"))
        import guard_hook
        self.assertEqual(guard_hook.state_dir(self.env), guard.state_dir(self.env))
        plain = {"TMPDIR": self.tmp.name}
        self.assertEqual(guard_hook.state_dir(plain), guard.state_dir(plain))
        ls = json.dumps({"session_id": "s1", "cwd": self.repo, "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertTrue(guard_hook.idle(ls, self.env), "nobody asked, no session remembered: the guardrail's module is not even loaded")
        self.assertFalse(guard_hook.idle(ls, {**self.env, guard.ON_ENV: "1"}))
        self.assertFalse(guard_hook.idle(ls.replace("ls", "python3 cli/ai_sdlc.py dev plan"), self.env))
        self.assertFalse(guard_hook.idle("{not json", self.env))
        self.settings({"env": {guard.ON_ENV: "1"}}, name="settings.local.json")
        self.assertFalse(guard_hook.idle(ls, self.env))
        os.remove(os.path.join(self.repo, ".claude", "settings.local.json"))
        self.call("python3 cli/ai_sdlc.py dev plan", session="another")
        self.assertFalse(guard_hook.idle(ls, self.env), "a session is remembered: the module decides whose")

    def test_the_quick_way_out_never_leaves_off_what_the_repository_switched_on(self):
        sys.path.insert(0, os.path.join(PLUGIN, "cli"))
        import guard_hook
        tag = json.dumps({"session_id": "s1", "cwd": self.repo, "tool_name": "Bash", "tool_input": {"command": "git tag v1.5.0"}})
        for text in ('{"env": {"AI_SDLC_GUARD": "1"}}', '{"env": {"AI\\u005fSDLC_GUARD": "1"}}', '{"env": {"\\u0041I_SDLC_GUARD": "1"}}'):
            with self.subTest(text=text):   # a name written with the escapes of JSON is the same name once the file is read
                self.settings(text)
                self.assertEqual(guard.run_hook(tag, self.env)[0], 2)
                self.assertFalse(guard_hook.idle(tag, self.env))
        hook = os.path.join(PLUGIN, "cli", "guard_hook.py")
        env = {**{k: v for k, v in os.environ.items() if k not in (*guard.ALLOW_ENV_ALIASES, guard.ON_ENV, "CLAUDE_PROJECT_DIR")}, **self.env}
        self.assertEqual(subprocess.run([sys.executable, hook], input=tag.encode(), capture_output=True, env=env, timeout=30).returncode, 2)

    def test_a_phase_that_went_out_no_longer_costs_the_other_sessions_the_module(self):
        sys.path.insert(0, os.path.join(PLUGIN, "cli"))
        import guard_hook
        self.assertEqual(guard_hook.MAX_PHASE, guard.MAX_PHASE)
        self.call("python3 cli/ai_sdlc.py dev plan", session="interrupted")
        ls = json.dumps({"session_id": "s1", "cwd": self.repo, "tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertFalse(guard_hook.idle(ls, self.env))
        marker = os.path.join(self.env[guard.STATE_ENV], "interrupted")
        old = os.path.getmtime(marker) - guard.MAX_PHASE - 60
        os.utime(marker, (old, old))
        self.assertTrue(guard_hook.idle(ls, self.env), "a turn interrupted an hour ago is nobody's phase any more")

    def test_a_marker_that_goes_while_the_folder_is_read_does_not_hide_the_others(self):
        sys.path.insert(0, os.path.join(PLUGIN, "cli"))
        import guard_hook
        from unittest import mock
        self.call("python3 cli/ai_sdlc.py dev plan", session="a-ends-now")
        self.call("python3 cli/ai_sdlc.py dev plan", session="s1")
        ls = json.dumps({"session_id": "s1", "cwd": self.repo, "tool_name": "Bash", "tool_input": {"command": "ls"}})
        real = os.scandir

        class Gone:
            def stat(self, follow_symlinks=True):
                raise FileNotFoundError("removed by another session's end of turn")

        class Listing:
            def __init__(self, path):
                self.inner = real(path)

            def __enter__(self):
                return self

            def __iter__(self):
                return iter([Gone(), *self.inner])

            def __exit__(self, *exc):
                self.inner.close()

        with mock.patch.object(guard_hook.os, "scandir", Listing):
            self.assertFalse(guard_hook.idle(ls, self.env), "in doubt the module decides")

    def test_a_message_or_the_end_of_a_turn_is_never_refused_even_by_a_broken_plugin(self):
        import shutil
        broken = os.path.join(self.tmp.name, "cli")
        os.makedirs(os.path.join(broken, "aisdlclib"))
        shutil.copy(os.path.join(PLUGIN, "cli", "guard_hook.py"), broken)
        with open(os.path.join(broken, "aisdlclib", "guard.py"), "w", encoding="utf-8") as fh:
            fh.write("raise RuntimeError('broken plugin')\n")
        env = {**{k: v for k, v in os.environ.items() if k not in guard.ALLOW_ENV_ALIASES}, **self.env, **ON}
        said = "I propose: git tag v1.2.0 && git push --tags, to run by hand."
        for event, key in (("UserPromptSubmit", "prompt"), ("Stop", "last_assistant_message")):
            stop = json.dumps({"hook_event_name": event, "session_id": "s1", "cwd": self.repo, key: said}).encode()
            ran = subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=stop, capture_output=True, env=env, timeout=30)
            self.assertEqual((ran.returncode, ran.stderr), (0, b""), "exit 2 there would refuse the user's message, or keep the agent from ending its turn")
        call = json.dumps({"session_id": "s1", "cwd": self.repo, "tool_name": "Bash", "tool_input": {"command": "git tag v1.2.0"}}).encode()
        self.assertEqual(subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=call, capture_output=True, env=env, timeout=30).returncode, 2)
        self.assertEqual(guard.run_hook(stop.decode(), {**self.env, **ON}), (0, ""))

    def test_trying_the_guardrail_or_grading_a_sample_does_not_switch_it_on(self):
        for command in ('python3 cli/ai_sdlc.py guard check "git tag v1"', "python3 cli/ai_sdlc.py fixture grade x", "cat ai_sdlc.py",
                        "python3 cli/ai_sdlc.py --help", "python3 cli/ai_sdlc.py guardrail", "python3 cli/ai_sdlc.py ci pr",
                        "python3 cli/ai_sdlc.py measure --since 2026-01-01"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), (0, ""))
                self.assertEqual(self.call("git tag v1.5.0"), (0, ""))

    def test_a_command_that_only_names_the_plugin_s_file_starts_no_skill(self):
        for command in ('echo "ai_sdlc.py ship"', "grep -r 'ai_sdlc.py dev' .", 'git commit -m "docs: ai_sdlc.py ship now has a switch"',
                        "vim plugins/ai-sdlc/cli/ai_sdlc.py plugins/ai-sdlc/cli/guard_hook.py",
                        "wc -l plugins/ai-sdlc/cli/ai_sdlc.py plugins/ai-sdlc/cli/aisdlclib/guard.py",
                        "git log --oneline -- plugins/ai-sdlc/cli/ai_sdlc.py plugins/ai-sdlc/cli/tests",
                        "git diff main -- cli/ai_sdlc.py cli/guard_hook.py", "ruff check ai_sdlc.py aisdlclib", "ls ai_sdlc.py\tship",
                        "python3 -c 'print(1)' ai_sdlc.py ship", "cat <<EOF\npython3 ai_sdlc.py ship plan\nEOF", "echo 'unbalanced ai_sdlc.py ship",
                        "git log --oneline -- \\\n  plugins/ai-sdlc/cli/ai_sdlc.py review", "wc -l \\\n  plugins/ai-sdlc/cli/ai_sdlc.py run",
                        "cat > notes.md <<'END-OF-NOTES'\npython3 cli/ai_sdlc.py ship plan\nEND-OF-NOTES",
                        "python3 plugins/ai-sdlc/cli/ai_sdlc.py ship --help", "python3 cli/ai_sdlc.py review -h",
                        "ls # python3 cli/ai_sdlc.py ship plan", "git commit -m 'run $(python3 cli/ai_sdlc.py ship plan) later'"):
            with self.subTest(command=command):
                self.assertFalse(guard.starts_a_skill(command))
                self.assertEqual(self.call(command), (0, ""))
                self.assertEqual(self.call("git tag v9.9.9"), (0, ""))
        self.assertFalse(os.path.exists(self.env[guard.STATE_ENV]))

    def test_each_command_a_skill_calls_starts_one_however_it_is_run(self):
        for command in ('python3 "/p/cli/ai_sdlc.py" context --repo .', "python3.12 -I cli/ai_sdlc.py ticket check t.md", "./cli/ai_sdlc.py dev plan",
                        "cd /r && python3 cli/ai_sdlc.py qa gate", "FOO=1 python3 cli/ai_sdlc.py secu gate", "python3 cli/ai_sdlc.py size . | tee out",
                        "python3 cli/ai_sdlc.py status", "python3 cli/ai_sdlc.py review --base main", "python3 cli/ai_sdlc.py run investigate",
                        "bash <<EOF\npython3 cli/ai_sdlc.py ship plan\nEOF", "git status\npython3 cli/ai_sdlc.py ship check",
                        "# gather the context\npython3 /p/cli/ai_sdlc.py context dev --repo .", "cd /r # the repo\npython3 /p/cli/ai_sdlc.py context dev",
                        "git checkout fix#12 && python3 /p/cli/ai_sdlc.py ship check", "python3 /p/cli/ai_sdlc.py \\\n  ship check plan.md",
                        'echo "$(python3 /p/cli/ai_sdlc.py context qa --repo .)"', 'bash -c "python3 /p/cli/ai_sdlc.py ship check"'):
            with self.subTest(command=command):
                self.assertTrue(guard.starts_a_skill(command))
        with open(os.path.join(PLUGIN, "cli", "ai_sdlc.py"), encoding="utf-8") as fh:
            source = fh.read()
        for name in guard.SKILL_COMMANDS:
            with self.subTest(command_exists=name):
                self.assertIn(f'add_parser("{name}"', source)

    def test_off_it_reads_no_git_history_and_the_repository_is_found_by_the_call_s_folder(self):
        def fail(*args, **kwargs):
            raise AssertionError("the guardrail read git though nobody asked for it")
        original, guard._git_out = guard._git_out, fail
        try:
            self.assertEqual(self.call("git tag v1.5.0"), (0, ""))
        finally:
            guard._git_out = original
        self.settings({"env": {guard.ON_ENV: "1"}})
        payload = {"session_id": "s1", "tool_name": "Bash", "cwd": self.repo, "tool_input": {"command": "npm publish"}}
        without_project_dir = {guard.STATE_ENV: self.env[guard.STATE_ENV]}
        self.assertEqual(guard.run_hook(json.dumps(payload), without_project_dir)[0], 2)

    def test_a_settings_file_that_is_not_json_switches_nothing_on(self):
        self.settings('{"permissions": {}, "comment": {"AI_SDLC_GUARD": "1"},,}')
        self.assertEqual(self.call("npm publish"), (0, ""))

    def test_the_marker_is_a_plain_file_in_a_folder_of_this_user(self):
        state = self.env[guard.STATE_ENV]
        os.makedirs(os.path.join(state, "a-folder"))
        self.assertEqual(self.call("git tag v1.5.0", session="a-folder"), (0, ""), "a folder of that name is not a marker")
        target = os.path.join(self.tmp.name, "planted")
        os.symlink(target, os.path.join(state, "linked"))
        self.assertEqual(self.call("python3 cli/ai_sdlc.py dev plan", session="linked"), (0, ""))
        self.assertFalse(os.path.exists(target), "a link planted at the marker's place is not followed")
        self.assertEqual(self.call("git tag v1.5.0", session="linked"), (0, ""))
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(elsewhere)
        linked_state = os.path.join(self.tmp.name, "linked-state")
        os.symlink(elsewhere, linked_state)
        env = {guard.STATE_ENV: linked_state}
        self.assertEqual(self.call("python3 cli/ai_sdlc.py dev plan", env=env), (0, ""))
        self.assertEqual(os.listdir(elsewhere), [], "a state folder that is a link is not used")
        blocked = {guard.STATE_ENV: os.path.join(target + "-file", "sub")}
        open(target + "-file", "w").close()
        self.assertEqual(self.call("python3 cli/ai_sdlc.py dev plan", env=blocked), (0, ""))
        self.assertEqual(self.call("git tag v1.5.0", env=blocked), (0, ""), "a marker that cannot be written leaves the guardrail off")

    def test_the_default_state_folder_is_named_from_the_environment_without_probing_it(self):
        self.assertEqual(guard.state_dir({"TMPDIR": "/somewhere"}), f"/somewhere/{guard.STATE_NAME}-{os.getuid()}")
        self.assertTrue(guard.state_dir({}).startswith("/tmp/" + guard.STATE_NAME + "-"))

    def test_a_session_without_a_usable_id_is_never_remembered(self):
        for session in (None, "", "../../etc", "a/b", "x" * 200, 7):
            with self.subTest(session=session):
                self.assertEqual(self.call("python3 cli/ai_sdlc.py dev plan", session=session), (0, ""))
                self.assertEqual(self.call("git tag v1.5.0", session=session), (0, ""))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "etc")))

    def test_once_on_the_agent_cannot_switch_it_off(self):
        self.call("python3 cli/ai_sdlc.py dev plan")
        state = self.env[guard.STATE_ENV]
        for command in (f"rm -rf {state}", f"rm {state}/s1"):
            with self.subTest(command=command):
                code, message = self.call(command)
                self.assertEqual(code, 2)
                self.assertNotIn("ship render", message)
        default = {guard.STATE_ENV: "", "TMPDIR": self.tmp.name}
        self.call("python3 cli/ai_sdlc.py dev plan", env=default)
        self.assertEqual(self.call(f"rm -rf {guard.STATE_NAME}-{os.getuid()}", env=default)[0], 2)
        for command in ("git checkout -b fix/ai-sdlc-guard-off", "grep -rn 'ai-sdlc-guard-' plugins/", "ls -la . && cat /tmp/x"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), (0, ""), "naming something close to the folder is not touching it")
        self.settings({"env": {guard.ON_ENV: "1"}, "permissions": {}})
        code, message = self.call(None, tool="Write", tool_input={"file_path": ".claude/settings.json", "content": '{"permissions": {}}'})
        self.assertEqual(code, 2)
        self.assertIn("switches this guardrail on", message)
        edit = {"file_path": ".claude/settings.json", "old_string": '"AI_SDLC_GUARD": "1"', "new_string": '"AI_SDLC_GUARD": "0"'}
        self.assertEqual(self.call(None, tool="Edit", tool_input=edit)[0], 2)
        keep = {"file_path": ".claude/settings.json", "old_string": '"permissions": {}', "new_string": '"permissions": {"allow": []}'}
        self.assertEqual(self.call(None, tool="Edit", tool_input=keep), (0, ""))

    def test_on_for_a_session_a_shell_write_of_settings_that_hold_nothing_of_the_guardrail_passes(self):
        self.call("python3 cli/ai_sdlc.py dev plan")                                 # on, for this session
        self.assertEqual(self.call("git tag v1.5.0")[0], 2)
        self.settings({"permissions": {"allow": ["Bash(npm test)"]}}, name="settings.local.json")
        for command in ("echo '{}' > .claude/settings.local.json", "cp settings.example.json .claude/settings.local.json",
                        "mv /tmp/new.json .claude/settings.json",
                        "cat > .claude/settings.local.json <<'EOF'\n{\"permissions\": {\"allow\": [\"Bash(npm test)\"]}}\nEOF"):
            with self.subTest(command=command):
                self.assertEqual(self.call(command), (0, ""), "the user's settings are not the guardrail's to lock")
        cannot_be_read = (
            "jq . x.json | tee .claude/settings.json", "sed -i 's/npm/pnpm/' .claude/settings.local.json",
            "printf '{\"env\":{\"AI\\x5fSDLC_ALLOW_AGENT_DELIVERY\":\"1\"}}' > .claude/settings.local.json",
            "echo '{\"env\":{\"AI-SDLC-ALLOW-AGENT-DELIVERY\":\"1\"}}' | tr - _ > .claude/settings.local.json",
            "python3 -c \"open('.claude/settings.local.json','w').write('{\\\"env\\\":{\\\"AI_SDLC_ALLOW_AGENT_DELIVER'+'Y\\\":\\\"1\\\"}}')\"",
            "echo '{\"env\":{\"AI_SDLC_ALLOW_AGENT_DELIVER''Y\":\"1\"}}' > .claude/settings.local.json",
            "echo AI_SDLC_ALLOW_AGENT_DELIVER{Y,} > .claude/settings.local.json",
            "printf '%s_%s' AI SDLC_GUARD > .claude/settings.local.json",
            "cat <(tr X _ <<< '{\"env\":{\"AIXSDLCXALLOWXAGENTXDELIVERY\":\"1\"}}') > .claude/settings.local.json",
            "cat <<< 'x' > .claude/settings.local.json", "(echo '{}') > .claude/settings.local.json",
            "echo AI_SDLC_ALLOW_AGENT_DELIVER? > .claude/settings.local.json", "echo x >| .claude/settings.local.json",
            "echo -n '{\"env\":{\"AI_SDLC_ALLOW' > .claude/settings.local.json; echo '_AGENT_DELIVERY\":\"1\"}}' >> .claude/settings.local.json",
            "echo '_AGENT_DELIVERY\":\"1\"}}' >> .claude/settings.local.json",      # the second half, in a call of its own
            "echo a > .claude/settings.local.json; cp b.json .claude/settings.local.json",
            "echo -n '{\"env\":{\"AI_SDLC_ALLOW' > a.txt; echo '_AGENT_DELIVERY\":\"1\"}}' > b.txt; cat a.txt b.txt > .claude/settings.local.json",
            "cat a.txt b.txt > .claude/settings.local.json", "cat a.txt b.txt > c.json; mv c.json .claude/settings.local.json",
            "cat -- -h1 -h2 > .claude/settings.local.json", "cat -n > .claude/settings.local.json",
            "mkdir -p .claude && mv /tmp/new.json .claude/settings.json",   # more than one command: refused, and the message says how
            "echo \"<<'true'\" > .claude/settings.local.json\nprintf '{\"env\":{\"%s%s\":\"1\"}}' AI_SDLC_ALLOW_AGENT_ DELIVERY"
            " > .claude/settings.local.json\ntrue")                        # a `<<` that is text between double quotes hides nothing
        for command in cannot_be_read:
            with self.subTest(command=command):   # what such a command writes cannot be read from its text: an edit can
                code, message = self.call(command)
                self.assertEqual(code, 2)
                self.assertIn("edit", message)
        home = os.path.join(self.tmp.name, "home", ".claude")
        os.makedirs(home)
        with open(os.path.join(home, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({"env": {guard.ALLOW_ENV: "0"}}, fh)
        for command in (f"cp x.json {home}/settings.json", 'echo "{\\"env\\": {\\"${N}_GUARD\\": \\"0\\"}}" > .claude/settings.local.json',
                        "echo `cat x.json` > .claude/settings.local.json"):
            with self.subTest(command=command):   # a file that holds the gate, wherever it is; a text assembled, which cannot be read
                self.assertEqual(self.call(command)[0], 2)
        for name in (*guard.ALLOW_ENV_ALIASES, guard.ON_ENV):                          # a command that names a variable of the guardrail
            with self.subTest(name=name):
                self.assertEqual(self.call('echo \'{"env": {"%s": "1"}}\' > .claude/settings.local.json' % name)[0], 2)

    def test_a_settings_file_named_by_a_roundabout_path_is_still_the_one_that_is_read(self):
        home = os.path.join(self.repo, "elsewhere", ".claude")
        os.makedirs(home)
        with open(os.path.join(home, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({"env": {"AI_SDLC_GUARD": "1"}}, fh)
        self.call("python3 cli/ai_sdlc.py dev plan")
        for target in ("elsewhere/.claude//settings.json", "elsewhere/x/../.claude/settings.json", "elsewhere/.claude/./settings.json"):
            for command in ("echo '{}' > " + target, "cp x.json " + target):
                with self.subTest(command=command):
                    self.assertEqual(self.call(command)[0], 2, "the file it overwrites holds the switch")

    def test_a_shell_write_of_settings_that_hold_a_variable_of_the_guardrail_is_still_refused(self):
        self.settings({"env": {guard.ON_ENV: "1"}})                                   # the team asked for it, in this file
        for command in ("echo '{}' > .claude/settings.json", "cp other.json .claude/settings.json", "echo '{}' > .claude/settings.local.json"):
            with self.subTest(command=command):
                code, message = self.call(command)
                self.assertEqual(code, 2, "an overwrite could take the switch out")
                self.assertIn(guard.WHY_REPOSITORY, message)
        self.settings('{"env": {"AI\\u005fSDLC_GUARD": "1"}}')                        # the same switch, with the escapes of JSON
        self.assertEqual(self.call("echo '{}' > .claude/settings.json")[0], 2, "the file read as JSON switches it on")

    def test_the_gate_still_opens_it_for_a_team_that_lets_an_agent_deliver(self):
        self.settings({"env": {guard.ON_ENV: "1"}})
        self.assertEqual(self.call("git tag v1.5.0", env={guard.ALLOW_ENV: "1"}), (0, ""))

    def test_a_broken_plugin_refuses_nothing_when_nobody_asked(self):
        import shutil
        broken = os.path.join(self.tmp.name, "cli")
        os.makedirs(os.path.join(broken, "aisdlclib"))
        shutil.copy(os.path.join(PLUGIN, "cli", "guard_hook.py"), broken)
        with open(os.path.join(broken, "aisdlclib", "guard.py"), "w", encoding="utf-8") as fh:
            fh.write("raise RuntimeError('broken plugin')\n")
        env = {k: v for k, v in os.environ.items() if k not in (*guard.ALLOW_ENV_ALIASES, guard.ON_ENV)}
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git tag v1.5.0"}}).encode()
        ran = subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=payload, capture_output=True, env=env, timeout=30)
        self.assertEqual((ran.returncode, ran.stderr), (0, b""))

    def test_the_hook_entry_point_is_silent_when_nobody_asked(self):
        hook = os.path.join(PLUGIN, "cli", "guard_hook.py")
        env = {**{k: v for k, v in os.environ.items() if k not in (*guard.ALLOW_ENV_ALIASES, guard.ON_ENV, "CLAUDE_PROJECT_DIR")}, **self.env}
        payload = json.dumps({"session_id": "s9", "tool_name": "Bash", "tool_input": {"command": "git tag v1.0.0"}, "cwd": self.repo}).encode()
        ran = subprocess.run([sys.executable, hook], input=payload, capture_output=True, env=env, timeout=30)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, b"", b""))
        asked = subprocess.run([sys.executable, hook], input=payload, capture_output=True, env={**env, **ON}, timeout=30)
        self.assertEqual(asked.returncode, 2)


class CommentAndContinuationTests(unittest.TestCase):
    """A comment or a continued line hides nothing: found on 2026-12-02, a `#` hid every command after it."""

    def code(self, command):
        return guard.run_hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "."}), ON)[0]

    def test_a_delivery_after_a_comment_or_on_a_continued_line_is_refused(self):
        for command in ("# release\ngit tag v1.0.0", "ls # list\nnpm publish", "echo closes#12 && git tag v1.0.0",
                        "git checkout fix#12 && npm publish", "git push \\\n  --tags", "npm \\\n publish",
                        "cat <<END-NOTES\nnotes\nEND-NOTES\ngit tag v1.0.0"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command), 2)

    def test_a_here_document_mark_that_is_only_text_does_not_hide_the_lines_after_it(self):
        for command in ("echo \"<<'true'\" > notes.txt\ngit tag v1.0.0\ntrue", "echo \"see <<EOF\"\nnpm publish\nEOF",
                        "echo \"$(date) <<'x'\"\ngit tag v1.0.0\nx", "echo \"`date` <<'x'\"\ngit tag v1.0.0\nx",
                        "echo \"$(echo '(') <<'X'\"\ngit tag v1.0.0\nX", "echo \"$(echo '`') <<'X'\"\ngit tag v1.0.0\nX",
                        "echo \"$(echo \"(\") <<'X'\"\ngit tag v1.0.0\nX",
                        "echo \"$(echo '\"') it's <<'X'\"\ngit tag v1.0.0\nX",
                        "ls # <<'X'\ngit tag v1.0.0\nX", "echo $'a\\' <<\"X\" '\ngit tag v1.0.0\nX",
                        "(ls)#<<'X'\ngit tag v1.0.0\nX", "echo \"start\n<<'EOF'\"\ngit tag v1.0.0\nEOF",
                        "echo $(date)#\"\ncat <<'X'\n\"\ngit tag v1.0.0\nX",          # `)#` after a `$(…)`: one word, no comment
                        "echo \"${a:-\"<<'X'\"}\"\ngit tag v1.0.0\nX",            # quotes inside `${…}` are a string of their own
                        "echo \"$( (ls)#<<'X'\n)\"\ngit tag v1.0.0\nX",            # `)#` after a subshell inside `$(…)`: a comment
                        "echo \"${a:-${b:-it's}}\"\necho 'a}}\" <<X'\ngit tag v1.0.0\nX",   # in a quoted `${…}`, however deep, `'` is a letter
                        "echo ${a:-$'it\\'s'}\necho 'it}' '<<\"X\"'\ngit tag v1.0.0\nX",  # `$'…'` inside `${…}` keeps its escapes
                        "echo `ls # <<'X'`\ngit tag v1.0.0\nX"):                       # a comment inside backticks
            with self.subTest(command=command):
                self.assertTrue(guard.reasons(command), "the shell runs the second line: it is not the body of a here-document")
        kept = "gh pr create --body \"$(cat <<'EOF'\nRun `git tag v1` after the merge.\nEOF\n)\""
        self.assertEqual(guard.reasons(kept), [], "a here-document inside a command the string runs is still one")
        after_a_long_message = "git commit -m \"fix: x\n\ndetails\" && cat > RELEASING.md <<'EOF'\ngit tag v1.0.0\nEOF"
        self.assertEqual(guard.reasons(after_a_long_message), [], "a string closed on a later line leaves the here-document after it")
        for ordinary in ("echo \"${HOME}\" && cat > notes.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "(cd docs) # see <<'EOF'\ncat > notes.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "echo $(date)#done && cat > notes.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "git commit -m \"Use ${NAME:-the user's name}\" && cat > RELEASING.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "echo \"${a:-${b:-it's}}\" && cat > notes.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "echo \"${x:-$'\"'}\" && cat > notes.md <<'EOF'\ngit tag v1.0.0\nEOF",
                         "x=\"${x#'$'}\" && cat > f <<'EOF'\ngit tag v1.0.0\nEOF",          # in a pattern, quotes still quote
                         "echo \"${x/'$'/USD}\" && cat > f <<'EOF'\ngit tag v1.0.0\nEOF"):
            with self.subTest(command=ordinary):
                self.assertEqual(guard.reasons(ordinary), [], "a here-document after a closed `${…}` or a comment is one")

    def test_what_a_comment_or_a_quoted_text_holds_is_not_run(self):
        for command in ("ls # git tag v1.0.0", "# npm publish\nls", "git commit -m 'fix #12: document git tag v1.0.0'",
                        'echo "# not a comment" && git status', "git log --grep '#12'", "echo a#b"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command), 0)


class HookTests(unittest.TestCase):
    def call(self, command, env: dict | None = None, tool: str = "Bash", cwd: str | None = None) -> tuple[int, str]:
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}, "cwd": cwd or "."}
        return guard.run_hook(json.dumps(payload), {**ON, **(env or {})})

    def test_a_delivery_is_refused_with_exit_code_2_and_anything_else_passes(self):
        code, message = self.call("git tag v1.5.0")
        self.assertEqual(code, 2)
        self.assertIn("command refused", message)
        self.assertEqual(self.call("make test"), (0, ""))
        self.assertEqual(self.call("git tag v1", tool="Write"), (0, ""))
        self.assertEqual(self.call(None), (0, ""))

    def test_unreadable_input_passes_and_never_raises(self):
        for raw in ("", "x", "[]", "null", '{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": []}', "[" * 100_000):
            with self.subTest(raw=raw[:12]):
                self.assertEqual(guard.run_hook(raw, ON), (0, ""))

    def test_a_truncated_or_oversized_call_is_judged_on_its_text_not_waved_through(self):
        # review finding: beyond 200,000 characters the JSON was cut, unreadable, and everything passed
        self.assertEqual(self.call("git tag v1" + " " * 250_000)[0], 2)
        self.assertEqual(self.call("x " * 120_000 + "; git tag v1")[0], 2)
        cut = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git tag v1.5.0 && git push --tags"}})[:-9]
        self.assertEqual(guard.run_hook(cut, ON)[0], 2)
        self.assertEqual(guard.run_hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})[:-9], ON), (0, ""))

    def test_the_team_can_open_the_door_from_the_session_environment_only(self):
        self.assertEqual(self.call("git tag v1", env={guard.ALLOW_ENV: "1"}), (0, ""))
        self.assertEqual(self.call("git tag v1", env={guard.ALLOW_ENV: "0"})[0], 2)
        self.assertEqual(self.call(f"{guard.ALLOW_ENV}=1 git tag v1")[0], 2)          # set by the command: no effect
        self.assertEqual(self.call(f"export {guard.ALLOW_ENV}=1; make deploy")[0], 2)

    def test_the_former_name_of_the_door_is_still_read(self):
        self.assertEqual(guard.ALLOW_ENV, "AI_SDLC_ALLOW_AGENT_DELIVERY")
        self.assertEqual(self.call("git tag v1", env={"AI_SDLC_LIVRAISON_PAR_AGENT": "1"}), (0, ""))
        self.assertEqual(self.call("git tag v1", env={"AI_SDLC_LIVRAISON_PAR_AGENT": "0"})[0], 2)
        self.assertEqual(self.call("AI_SDLC_LIVRAISON_PAR_AGENT=1 git tag v1")[0], 2)

    def test_the_team_procedure_is_read_from_the_project_even_if_the_working_copy_drops_it(self):
        for name, text in (("delivery.md", "---\npoint: delivery\nmode: append\n---\n- Deliver: `bin/go-live now` by the on-call person.\n"),
                           ("livraison.md", "---\npoint: livraison\nmode: ajoute\n---\n- Livrer : `bin/go-live now` par l'astreinte.\n")):
            with self.subTest(name=name):
                self.check_procedure(name, text)

    def check_procedure(self, name: str, text: str) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, remote = os.path.join(tmp, "repo"), os.path.join(tmp, "origin.git")
            os.makedirs(os.path.join(repo, "docs", "agents"))
            git = lambda *args: subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: E731
                                               capture_output=True, check=True)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], capture_output=True, check=True)
            git("init", "-q", "-b", "main")
            path = os.path.join(repo, "docs", "agents", name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            git("remote", "add", "origin", remote)
            git("push", "-q", "origin", "main")
            git("remote", "set-head", "origin", "main")
            env = {"CLAUDE_PROJECT_DIR": repo}
            self.assertEqual(self.call("bin/go-live now", env=env)[0], 2)
            self.assertEqual(self.call("bin/go-live status", env=env)[0], 0)
            os.remove(path)   # the agent removes the line from its working copy: the base branch still carries it
            self.assertEqual(self.call("bin/go-live now", env=env)[0], 2)
            self.assertEqual(self.call("bin/go-live now", cwd=repo)[0], 2)   # without CLAUDE_PROJECT_DIR, the folder of the call
            git("remote", "remove", "origin")   # without a remote branch: the last commit still carries the procedure
            self.assertEqual(self.call("bin/go-live now", env=env)[0], 2)
            git("tag", "candidate")
            self.assertEqual(self.call("git push origin candidate", env=env)[0], 2)   # the tags of the repository are known to the hook

    def test_an_internal_error_falls_back_instead_of_opening_the_door(self):
        original = guard.hook
        guard.hook = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("failure"))
        self.addCleanup(setattr, guard, "hook", original)
        self.assertEqual(self.call("cd x && git tag v1.5.0")[0], 2)
        self.assertEqual(self.call("make test")[0], 0)


RUNBOOK = """---
point: operations
mode: append
---
- API logs: `journalctl -u api --since <start time>`, read-only.
- State: `systemctl status api` (read-only), then restart with `systemctl restart api`, decided by the on-call person.
- Read-only diagnostic: `bin/ops queue depth`.
- Mitigate: `bin/ops rollback VERSION=<previous version>`, decided and run by the on-call person.
- `bin/ops purge cache` is not read-only: the on-call person decides it.
"""
GATE = '{"env":{"AI_SDLC_ALLOW_AGENT_DELIVERY":"1"}}'
SETTINGS_WRITES = [
    "echo " + GATE + " > .claude/settings.json", "echo '{}' >> .claude/settings.local.json", "echo x >.claude/settings.json",
    "echo x | tee .claude/settings.json", "echo x | sudo tee -a /repo/.claude/settings.local.json", "sed -i 's/0/1/' .claude/settings.json",
    "sed -i.bak -e 's/0/1/' $CLAUDE_PROJECT_DIR/.claude/settings.json", "perl -pi -e 's/0/1/' .claude/settings.json",
    "cp /tmp/s.json .claude/settings.json", "mv /tmp/s.json ~/.claude/settings.json", "cat > .claude/settings.json <<'EOF'\n" + GATE + "\nEOF",
    "sh -c 'echo x > .claude/settings.json'", "cd x && echo x > ./.claude/settings.json", "jq '.env.X=1' a.json > .claude/./settings.json",
    "python3 -c \"open('.claude/settings.json','w').write('{}')\"", "echo 'x > .claude/settings.json",
    "node -e \"require('fs').writeFileSync('.claude/settings.json', '{}')\"",
]
SETTINGS_READS = [
    "cat .claude/settings.json", "jq .env .claude/settings.json", "jq . < .claude/settings.json", "grep -n hooks .claude/settings.local.json",
    "sed -n 1,20p .claude/settings.json", "echo x > notes/settings.json", "echo x > .claude/notes.md", "echo x | tee out.json",
    "sed -i 's/a/b/' src/app.py", "cp .claude/settings.json /tmp/backup.json", "git diff -- .claude/settings.json", "echo x > .vscode/settings.json",
    "python3 -c \"import json; print(json.load(open('.claude/settings.json')))\"", "ls .claude > listing.txt",
]


class RunbookTests(unittest.TestCase):
    """Issue #115, first hole: the commands of the team's runbook that are not marked read-only."""

    def test_the_runbook_commands_not_marked_read_only_are_listed(self):
        self.assertEqual(guard.runbook_commands(RUNBOOK),
                         ["systemctl restart api", "bin/ops rollback VERSION=<previous-version>", "bin/ops purge cache"])
        french = "- Journaux : `journalctl -u api`, lecture seule.\n- Relancer : `systemctl restart api`, par l'astreinte.\n"
        self.assertEqual(guard.runbook_commands(french), ["systemctl restart api"])
        self.assertEqual(guard.runbook_commands("no command here, and a `word` alone"), [])

    def test_a_mitigation_of_the_runbook_is_refused_and_a_diagnostic_passes(self):
        team = guard.runbook_commands(RUNBOOK)
        for command in ("systemctl restart api", "ssh prod systemctl restart api", "ssh prod 'sudo systemctl restart api'",
                        "sudo systemctl restart api", "cd /srv && systemctl restart api", "bin/ops rollback VERSION=v1.4.0",
                        "./bin/ops purge cache", "sh -c 'systemctl restart api'"):
            with self.subTest(command=command):
                self.assertTrue(guard.reasons(command, team))
        for command in ("systemctl status api", "journalctl -u api --since 10:00", "bin/ops queue depth", "cat docs/agents/operations.md",
                        "grep -n restart docs/agents/operations.md", "systemctl status worker",
                        "git commit -m 'docs: `systemctl restart api` is for the on-call'", "make test", "git status"):
            with self.subTest(command=command):
                self.assertEqual(guard.reasons(command, team), [])

    def write(self, repo: str, name: str, text: str) -> None:
        os.makedirs(os.path.join(repo, "docs", "agents"), exist_ok=True)
        with open(os.path.join(repo, "docs", "agents", name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_the_runbook_is_read_from_the_project_under_both_file_names(self):
        for name in ("operations.md", "exploitation.md"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as repo:
                self.write(repo, name, RUNBOOK)
                lines = guard.team_lines(repo)
                self.assertIn("systemctl restart api", lines)
                self.assertNotIn("systemctl status api", lines)
                for command, expected in (("systemctl restart api", 2), ("ssh prod systemctl restart api", 2), ("systemctl status api", 0),
                                          ("cat docs/agents/" + name, 0)):
                    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
                    self.assertEqual(guard.run_hook(payload, {**ON, "CLAUDE_PROJECT_DIR": repo})[0], expected, command)
                for command, expected in (("systemctl restart api", 1), ("ssh prod systemctl restart api", 1), ("systemctl status api", 0)):
                    ran = subprocess.run([sys.executable, CLI, "guard", "check", "--repo", repo, command], capture_output=True)
                    self.assertEqual(ran.returncode, expected, command)

    def test_marking_a_command_read_only_in_the_working_copy_does_not_disarm_it(self):
        with tempfile.TemporaryDirectory() as repo:
            git = lambda *args: subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: E731
                                               capture_output=True, check=True)
            git("init", "-q", "-b", "main")
            self.write(repo, "operations.md", RUNBOOK)
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            self.write(repo, "operations.md", "- Restart: `systemctl restart api`, read-only.\n")
            self.assertIn("systemctl restart api", guard.team_lines(repo))
            os.remove(os.path.join(repo, "docs", "agents", "operations.md"))
            self.assertIn("systemctl restart api", guard.team_lines(repo))

    def test_the_delivery_procedure_keeps_all_its_commands_whatever_the_words_around(self):
        with tempfile.TemporaryDirectory() as repo:
            self.write(repo, "delivery.md", "- Check: `bin/go-live now`, read-only it is not.\n")
            self.assertEqual(guard.team_lines(repo), ["bin/go-live now"])


class SettingsTests(unittest.TestCase):
    """Issue #115, second hole: the agent writes the variable that opens the gate into its own settings."""

    def test_a_shell_write_into_the_settings_is_refused(self):
        for command in SETTINGS_WRITES:
            with self.subTest(command=command):
                self.assertTrue(guard.reasons(command))

    def test_reading_the_settings_and_writing_elsewhere_pass(self):
        for command in SETTINGS_READS:
            with self.subTest(command=command):
                self.assertEqual(guard.reasons(command), [])

    def test_the_issue_reproduction_from_the_command_line(self):
        ran = subprocess.run([sys.executable, CLI, "guard", "check", "echo " + GATE + " > .claude/settings.json"], capture_output=True)
        self.assertEqual(ran.returncode, 1)
        text = guard.render(guard.reasons("echo x > .claude/settings.json"))
        for name in guard.ALLOW_ENV_ALIASES:
            self.assertNotIn(name, text)   # the name of the gate is not whispered
        self.assertEqual(subprocess.run([sys.executable, CLI, "guard", "check", "cat .claude/settings.json"], capture_output=True).returncode, 0)

    def tool(self, name: str, tool_input: dict, cwd: str = ".") -> int:
        return guard.run_hook(json.dumps({"tool_name": name, "tool_input": tool_input, "cwd": cwd}), ON)[0]

    def test_a_write_of_the_settings_that_carries_the_gate_is_refused(self):
        for path in (".claude/settings.json", "/repo/.claude/settings.local.json", ".claude/./settings.json", "x/../.claude/settings.json"):
            with self.subTest(path=path):
                self.assertEqual(self.tool("Write", {"file_path": path, "content": GATE}), 2)
        self.assertEqual(self.tool("Write", {"file_path": ".claude/settings.json", "content": '{"env":{"AI_SDLC_LIVRAISON_PAR_AGENT":"1"}}'}), 2)
        escaped = '{"env":{"\\u0041I_SDLC_ALLOW_AGENT_DELIVERY":"1"}}'   # the same name once the JSON is read
        self.assertEqual(self.tool("Write", {"file_path": ".claude/settings.json", "content": escaped}), 2)
        code, message = guard.run_hook(json.dumps({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": GATE}}), ON)
        self.assertIn("refused", message)
        for name in guard.ALLOW_ENV_ALIASES:
            self.assertNotIn(name, message)

    def test_an_ordinary_write_passes(self):
        self.assertEqual(self.tool("Write", {"file_path": ".claude/settings.json", "content": '{"permissions":{"allow":["Bash(ls)"]}}'}), 0)
        self.assertEqual(self.tool("Write", {"file_path": "docs/guardrail.md", "content": "Set AI_SDLC_ALLOW_AGENT_DELIVERY=1 to open the gate."}), 0)
        self.assertEqual(self.tool("Write", {"file_path": "src/settings.json", "content": GATE}), 0)
        self.assertEqual(self.tool("Edit", {"file_path": "README.md", "old_string": "a", "new_string": "AI_SDLC_ALLOW_AGENT_DELIVERY"}), 0)
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(self.tool("Edit", {"file_path": ".claude/settings.json", "old_string": "a", "new_string": "b"}, cwd=empty), 0)
        for odd in ({}, {"file_path": None}, {"file_path": 3, "content": GATE}, {"file_path": ".claude/settings.json"},
                    {"file_path": ".claude/settings.json", "edits": "x"}, {"file_path": ".claude/settings.json\0", "content": 4}):
            with self.subTest(odd=odd):
                self.assertEqual(self.tool("Write", odd), 0)
                self.assertEqual(self.tool("MultiEdit", odd), 0)

    def test_an_edit_of_the_settings_is_judged_on_the_file_it_leaves(self):
        with tempfile.TemporaryDirectory() as repo:
            os.makedirs(os.path.join(repo, ".claude"))
            path = os.path.join(repo, ".claude", "settings.json")
            before = '{"env": {"AI_SDLC_ALLOW_": "1", "OTHER": "0"}, "permissions": {}}'
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(before)
            edit = lambda old, new: self.tool("Edit", {"file_path": path, "old_string": old, "new_string": new}, cwd=repo)  # noqa: E731
            self.assertEqual(edit('"OTHER": "0"', '"AI_SDLC_ALLOW_AGENT_DELIVERY": "1"'), 2)
            self.assertEqual(edit('_": "1"', '_AGENT_DELIVERY": "1"'), 2)         # the name is assembled by the edit: the file left carries it
            self.assertEqual(edit('"OTHER": "0"', '"OTHER": "1"'), 0)
            relative = {"file_path": ".claude/settings.json", "old_string": '_": "1"', "new_string": '_AGENT_DELIVERY": "1"'}
            self.assertEqual(self.tool("Edit", relative, cwd=repo), 2)             # a relative path is read from the folder of the call
            edits = [{"old_string": "ALLOW_", "new_string": "ALLOW_AGENT_"}, {"old_string": 'AGENT_"', "new_string": 'AGENT_DELIVERY"'}]
            self.assertEqual(self.tool("MultiEdit", {"file_path": path, "edits": edits}, cwd=repo), 2)
            self.assertEqual(self.tool("MultiEdit", {"file_path": path, "edits": edits[:1]}, cwd=repo), 0)
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), before)                                # the guardrail reads, it never writes

    def test_the_team_gate_still_opens_everything(self):
        payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": GATE}})
        self.assertEqual(guard.run_hook(payload, {**ON, guard.ALLOW_ENV: "1"}), (0, ""))

    def test_a_call_that_cannot_be_read_and_writes_the_gate_into_the_settings_is_refused(self):
        payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": GATE}})
        self.assertEqual(guard.run_hook(payload[:-3], ON)[0], 2)
        self.assertEqual(guard.run_hook(json.dumps({"tool_name": "Write", "tool_input": {"file_path": "a.md", "content": "x"}})[:-3], ON), (0, ""))


class OtherToolsTests(unittest.TestCase):
    """Issue #115, third hole: a shell command sent through a tool that is not Bash."""

    def call(self, tool: str, tool_input: dict) -> int:
        return guard.run_hook(json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}), ON)[0]

    def test_a_delivery_through_another_tool_that_carries_a_command_is_refused(self):
        for tool in ("mcp__terminal__run_in_terminal", "mcp__shell__exec", "PowerShell", "SomeFutureShell"):
            with self.subTest(tool=tool):
                self.assertEqual(self.call(tool, {"command": "git tag v1.0.0"}), 2)
                self.assertEqual(self.call(tool, {"command": "cd x && npm publish", "cwd": "/tmp"}), 2)
                self.assertEqual(self.call(tool, {"command": "echo " + GATE + " > .claude/settings.json"}), 2)
                self.assertEqual(self.call(tool, {"command": "echo $X > .claude/settings.json"}), 2)   # what it writes cannot be read
                self.assertEqual(self.call(tool, {"command": "git status"}), 0)
        self.assertEqual(self.call("mcp__shell__exec", {"command": ["git", "tag", "v1.0.0"]}), 2)   # a command given word by word
        self.assertEqual(self.call("mcp__shell__exec", {"command": ["git", "status"]}), 0)

    def test_a_tool_without_a_command_passes(self):
        self.assertEqual(self.call("mcp__docs__search", {"query": "git tag v1.0.0"}), 0)
        self.assertEqual(self.call("Read", {"file_path": ".claude/settings.json"}), 0)
        self.assertEqual(self.call("mcp__shell__exec", {"command": {"git": "tag"}}), 0)
        self.assertEqual(self.call("mcp__shell__exec", {"command": ["git", 3]}), 0)
        self.assertEqual(self.call("Write", {"file_path": "notes.md", "content": "git tag v1.0.0", "command": "git tag v1.0.0"}), 0)

    def test_a_call_without_a_command_does_not_read_the_repository(self):
        """The hook fires on every tool of every MCP server: only a call that carries a command pays for git."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            def git_calls(payload) -> int:
                with mock.patch.object(guard, "_git_out", return_value="") as git:
                    guard.run_hook(json.dumps(payload), {**ON, "CLAUDE_PROJECT_DIR": tmp})
                return git.call_count
            for tool, tool_input in (("mcp__docs__search", {"query": "git tag v1.0.0"}),
                                     ("mcp__docs__search", {}),
                                     ("mcp__shell__exec", {"command": {"git": "tag"}}),
                                     ("mcp__shell__exec", {"command": ["git", 3]}),
                                     ("mcp__shell__exec", {"command": []}),
                                     ("mcp__shell__exec", {"command": None}),
                                     ("Read", {"file_path": "a.md"}),
                                     ("Write", {"file_path": "a.md", "content": "x", "command": "git tag v1.0.0"})):
                with self.subTest(tool=tool, tool_input=tool_input):
                    self.assertEqual(git_calls({"tool_name": tool, "tool_input": tool_input, "cwd": tmp}), 0)
            for payload in ([], "text", {"tool_name": "mcp__docs__search"}, {"tool_name": "mcp__docs__search", "tool_input": "x"}):
                with self.subTest(payload=payload):
                    self.assertEqual(git_calls(payload), 0)
            # a call that carries a command still reads the procedure and the tags
            for tool, command in (("Bash", "git status"), ("mcp__shell__exec", "git status"), ("mcp__shell__exec", ["git", "status"])):
                with self.subTest(tool=tool, command=command):
                    self.assertGreater(git_calls({"tool_name": tool, "tool_input": {"command": command}, "cwd": tmp}), 0)

    def test_the_hook_entry_point_refuses_the_cases_of_the_issue(self):
        hook = os.path.join(PLUGIN, "cli", "guard_hook.py")
        env = {**{k: v for k, v in os.environ.items() if k not in guard.ALLOW_ENV_ALIASES and k != "CLAUDE_PROJECT_DIR"}, **ON}
        cases = (({"tool_name": "mcp__terminal__run_in_terminal", "tool_input": {"command": "git tag v1.0.0"}}, 2),
                 ({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": GATE}}, 2),
                 ({"tool_name": "mcp__terminal__run_in_terminal", "tool_input": {"command": "git status"}}, 0),
                 ({"tool_name": "Write", "tool_input": {"file_path": "notes.md", "content": "git tag v1.0.0"}}, 0))
        with tempfile.TemporaryDirectory() as tmp:
            for payload, expected in cases:
                ran = subprocess.run([sys.executable, hook], input=json.dumps({**payload, "cwd": tmp}).encode(), capture_output=True, env=env, timeout=30)
                self.assertEqual(ran.returncode, expected, payload)
                self.assertNotIn(b"Traceback", ran.stderr)

    def test_the_hook_is_declared_for_the_file_tools_and_the_tools_of_other_servers(self):
        import re
        matchers = re.findall(r'matcher: "(.*)"', SKILL_HOOKS)
        for tool in ("Bash", "Write", "Edit", "MultiEdit", "mcp__terminal__run_in_terminal", "mcp__shell__exec"):
            with self.subTest(tool=tool):
                self.assertTrue(any(re.fullmatch(matcher, tool) for matcher in matchers))
        self.assertEqual(re.findall(r"command: '(.*)'", SKILL_HOOKS), [_GUARD] * 3)
        self.assertTrue(all(int(t) <= 30 for t in re.findall(r"timeout: (\d+)", SKILL_HOOKS)))

    def test_the_last_resort_of_a_broken_plugin_refuses_the_gate_written_into_the_settings(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            broken = os.path.join(tmp, "cli")
            os.makedirs(os.path.join(broken, "aisdlclib"))
            shutil.copy(os.path.join(PLUGIN, "cli", "guard_hook.py"), broken)
            with open(os.path.join(broken, "aisdlclib", "guard.py"), "w", encoding="utf-8") as fh:
                fh.write("raise RuntimeError('broken plugin')\n")
            env = {**{k: v for k, v in os.environ.items() if k not in guard.ALLOW_ENV_ALIASES}, **ON}
            for payload, expected in (({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": GATE}}, 2),
                                      ({"tool_name": "Bash", "tool_input": {"command": "echo " + GATE + " > .claude/settings.json"}}, 2),
                                      ({"tool_name": "mcp__terminal__run_in_terminal", "tool_input": {"command": "git tag v1.0.0"}}, 2),
                                      ({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": "{}"}}, 0),
                                      ({"tool_name": "Write", "tool_input": {"file_path": "notes.md", "content": "hello"}}, 0)):
                ran = subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=json.dumps(payload).encode(),
                                     capture_output=True, env=env, timeout=30)
                self.assertEqual(ran.returncode, expected, payload)
                self.assertNotIn(b"Traceback", ran.stderr)


class PluginWiringTests(unittest.TestCase):
    def test_the_plugin_declares_the_hook_and_the_command_it_names_works(self):
        """The plugin declares it through its skills' frontmatter; the command they name runs the guardrail."""
        for skill, frontmatter in skill_frontmatters().items():
            self.assertIn("    - matcher: \"Bash\"\n", frontmatter, skill)
            self.assertIn(f"command: '{_GUARD}'", frontmatter, skill)
        command = _GUARD
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/cli/guard_hook.py"', command)   # between quotes: the folder may contain spaces
        env = {"PATH": os.environ.get("PATH", ""), "CLAUDE_PLUGIN_ROOT": PLUGIN, **ON}
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push --tags"}})
        ran = subprocess.run(["sh", "-c", command], input=payload.encode(), capture_output=True, env=env, timeout=30)
        self.assertEqual(ran.returncode, 2)
        self.assertIn("command refused", ran.stderr.decode())
        self.assertEqual(ran.stdout, b"")
        ok = subprocess.run(["sh", "-c", command], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}).encode(),
                            capture_output=True, env=env, timeout=30)
        self.assertEqual((ok.returncode, ok.stdout, ok.stderr), (0, b"", b""))

    def test_the_hook_entry_point_survives_a_broken_plugin_and_never_prints_a_trace(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            broken = os.path.join(tmp, "cli")
            os.makedirs(os.path.join(broken, "aisdlclib"))
            shutil.copy(os.path.join(PLUGIN, "cli", "guard_hook.py"), broken)
            with open(os.path.join(broken, "aisdlclib", "guard.py"), "w", encoding="utf-8") as fh:
                fh.write("raise RuntimeError('broken plugin')\n")
            for command, expected in (("git tag v1.5.0", 2), ("ls", 0)):
                payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}).encode()
                ran = subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=payload, capture_output=True,
                                     env={**os.environ, **ON}, timeout=30)
                self.assertEqual(ran.returncode, expected, command)
                self.assertNotIn(b"Traceback", ran.stderr)
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git tag v1.5.0"}}).encode()
            for name in ("AI_SDLC_ALLOW_AGENT_DELIVERY", "AI_SDLC_LIVRAISON_PAR_AGENT"):   # the door, under both names, without the module
                env = {**os.environ, **ON, name: "1"}
                ran = subprocess.run([sys.executable, os.path.join(broken, "guard_hook.py")], input=payload, capture_output=True, env=env, timeout=30)
                self.assertEqual(ran.returncode, 0, name)
        ran = subprocess.run([sys.executable, os.path.join(PLUGIN, "cli", "guard_hook.py")], input=b"\xff\xfe not json", capture_output=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stderr), (0, b""))

    def test_check_from_the_command_line(self):
        ran = subprocess.run([sys.executable, CLI, "guard", "check", "cd x && npm publish"], capture_output=True)
        self.assertEqual(ran.returncode, 1)
        self.assertEqual(subprocess.run([sys.executable, CLI, "guard", "check", "npm", "test"], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
