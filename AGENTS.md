# harness-ai — instructions for agents

Mode: **delegation**. The agent is the tech lead and the guarantor of this repository: it makes the technical choices, has every change reviewed by an independent agent (unverified), merges what is green and answers for the state of `main`. The owner sets the direction, can take anything back, and alone decides what commits beyond the repository: making it public, rewriting its history, starting a costly campaign. [2026-11]

## What this repo does
Goal: help a team set up its repository's AI harness one step at a time, seeing at each step what has progressed. The marketplace ships three plugins: `harness-ai`, at the root (skills in `skills/`, deterministic CLI in `cli/`), installs, audits and evolves a repository's AI instrumentation, and writes a team's ticket workflow down and checks it on paper (`harness flow`, skills `flow-why`, `flow-map`, `flow-place`, pages in `docs/workflow-harness/`); `ai-sdlc` (`plugins/ai-sdlc/`, with its own skills and CLI) takes a ticket to production; `harness-hud` (`plugins/harness-hud/`), a Claude Code mod, draws the state file and runs nothing. `fixtures/` holds the sample projects and their answer keys, `app/` the progress page. The need is in `docs/requirements.md`, the plan and its state in `docs/capabilities.md`, the levels in `docs/maturity.md`, the ai-sdlc design in `docs/ai-sdlc/proposal.md`.

## What changes → what to run
| If you touch… | Run… | Enforced in CI by |
|---|---|---|
| `cli/` | `python3 -m unittest discover -s cli/tests` | `scripts/ci/verify.sh`, required on `main` |
| a fixture of `fixtures/repos/` or its `expected.json` | `python3 cli/harness.py fixture check <name>` | `cli/tests/test_fixtures.py`, in the suite above; `harness keys check` when an answer key changes with what it grades |
| a fixture task (`tasks/`) | `python3 cli/harness.py bench selftest <name>` | `scripts/ci/verify.sh`, when the runner has `go`, `npm`, python3 venv and reaches the package registries (it prints `selftest skipped:` and what is missing otherwise; `HARNESS_SELFTEST=0` turns it off) |
| the placement grid or a fixture of `fixtures/design/` | `python3 cli/harness.py place check <plan> --expected <fixture>/expected.json` | `cli/tests/test_place.py`, in the suite above |
| `plugins/ai-sdlc/` or a fixture of `fixtures/review/`, `dev/`, `ticket/`, `qa/`, `secu/`, `ship/` or `run/` | `python3 -m unittest discover -s plugins/ai-sdlc/cli/tests` | `scripts/ci/verify.sh`, required on `main` |
| `plugins/harness-hud/` or the keys of `.harness/state.json` | `claude plugin validate plugins/harness-hud` and `claude plugin test plugins/harness-hud` | `cli/tests/test_hud_contract.py` for the keys it reads and the `$` calls its code writes; nothing runs its own tests in CI |
| the CI or `docs/agents/gates.json` | `BASE_REF=origin/main sh scripts/ci/verify.sh` from a branch | the CI itself |
| a SKILL.md | the suite of its plugin; on the owner's request, a blind run on a fixture, graded by `fixture check --audit`, `--init` or `--review` | `cli/tests/test_own_rules.py` for its CLI calls; `cli/tests/test_flow_skills.py` for the shape of the three flow skills and the pages they name; nothing for what the text makes an agent do |

## Rules
- Everything that must be **guaranteed** goes into a CLI (`cli/`, `plugins/ai-sdlc/cli/`), not into the text of a skill; the skills call their CLI. Why: the L1–L4 grid applied to ourselves. Enforced by: `cli/tests/test_own_rules.py` for the calls (through the plugin root, to subcommands that exist); what deserves a guarantee stays a review judgement. [2026-11]
- An `expected.json` is generous on verdicts and priorities, strict on evidence, leaks and healthy items. Why: two serious audits diverge on SPLIT versus PUSH_DOWN. (unverified) [2026-11]
- A skill run made by the session that wrote the traps is a regression baseline, not a measurement. Why: author bias observed on java-back. (unverified) [2026-11]
- Everything is written in English: code, comments, docs, commits, pull requests, issues. A commit subject starts with `feat:`, `fix:`, `docs:`, `test:` or `stress:`; a lesson of a `harness-stress` campaign may name its skill, `stress(<skill>):`. Why: the owner's decision of 2026-11-16 (plan row V8); the history before 2026-11-17 stays French. (unverified) [2026-11]

## Forbidden
- Reading a fixture's `traps.md`, `expected.json`, `tasks/` or `runs/` during a blind run. Only `owner.md` and, for a task, `task.md` are given to the evaluated agent; `owner.json` answers it through `bench init`, it is not read. Enforced by: `cli/harnesslib/bench.py` refuses a `--work-root` inside this repository, for the evaluated agent only; whoever starts the run is not held. [2026-11]
- Starting a blind run or a `harness-stress` campaign without the owner's request. Why: about 145,000 fresh tokens per audit run, 100,000 per review, 105,000 per init, 90,000 per step, 75,000 per task, cache reads not counted; `python3 cli/harness.py bench plan` prices a campaign. Enforced by: `ask` rules in `.claude/settings.json` on `harness bench play|init|audit|step|review` and `claude -p`, which the owner answers run by run, as an agent writes those commands (`claude` with other flags first, `harness.py` in quotes before `bench`, a script that starts them, or a sub-agent started through the Agent tool, is not held); and by `--budget` and `--ledger`, which each paid `harness bench` command requires: a run whose estimate would take the campaign's ledger past the budget does not start (the last run can still go past it by the gap between its estimate and its real cost). [2026-12]
- Changing an `expected.json`, a `traps.md` or the grader to make a run pass. Why: whoever corrects both the paper and the answer key always raises the grade. Enforced by: `harness keys check`, run by `scripts/ci/verify.sh` on every pull request, which refuses an answer key or a grader (a file whose name ends in grade.py, such as `task_grade.py`, and `fixtures.py`, `bench.py`, the plugin's `review.py`) changed together with a skill or a run, unless the owner sets the label `owner-agreed: answer key` on the pull request; the label holds for the later pushes until it is removed. [2026-12]
- Setting the label `owner-agreed: answer key` on a pull request. Why: it is the owner's agreement that `harness keys check` reads. (unverified: an agent with the owner's token is not stopped) [2026-12]
- Approving the workflow run of an outside contributor's pull request. Why: a pull request that rewrites its own workflow runs it with this repository's token, and the approval is what stops it. Enforced by: a `deny` rule in `.claude/settings.json` on `gh api …/actions/runs/<id>/approve`, the form an agent uses (curl or a script is not held); the owner approves by hand. [2026-12]
- Editing `.claude/settings*.json`. Why: the rules above live there. Enforced by: `deny` rules on the agent's edits of those files, written relative to the current folder, so not after a `cd`; a script that writes them is not stopped. [2026-12]
- Committing `__pycache__` or a `.skill`; adding a dependency outside the standard library to either CLI. Enforced by: `.gitignore` and `cli/tests/test_own_rules.py`. [2026-11]

## Working process
- Open questions (trade-offs, choice of approach, information only the owner has) are asked **at the end of the message**, in a numbered "Questions" section, one per line, with the proposed default. Never buried in the body, never implicit, never left "in the PR". No section if there are none.
- Decisions already made are not reopened; assumptions made without asking are stated in one line.
- A task is done when both suites pass, the fixtures comply, its row in the plan is updated, an independent agent has reviewed the pull request (unverified), `verify` is green and the pull request is merged. Nothing is pushed to `main` directly.
- The guarantor says what is not verified, fixes its own mistakes as soon as it sees them, and leaves `main` in a state where both suites pass.
- All work finished or started, and every request or correction from the owner, has its row in the progress plan of `docs/capabilities.md`, in the same change. Enforced by: Stop hook, `python3 cli/harness.py progress check` [2026-11]

## Available CI/CD
- GitHub Actions: `.github/workflows/ci.yml`, on `runs-on: ubuntu-24.04` with Python 3.12, runs `scripts/ci/verify.sh` (both suites, the fixture selftests, the plan, the answer keys, the PR gates). On a pull request the suites record their coverage (`scripts/ci/coverage.py`), and the gates fail when fewer than 80% of the added lines of code are run by a test. No security scanner runs: the CLIs take nothing outside the standard library, and a scanner fetched from a registry would be the CI's first outside dependency; so the scanner gate stays unmeasured and `--strict` stays off, since it would fail every pull request on it. The repository is public since 2026-11-23: no workflow under `.github/workflows/` points at the server's runner, which is not disposable, and no self-hosted runner is registered to the repository (`gh api repos/jrechet/harness-ai/actions/runners`: 0 on 2026-11-25). `plugins/ai-sdlc/cli/tests/test_ci.py` holds that for the workflows merged into `main`; it cannot stop a pull request that rewrites its own workflow. What stops that one: the repository setting that makes every outside contributor's run wait for the owner's approval (see Forbidden). The `verify` check is required on `main`, administrators included, so every change goes through a pull request. Followed with `gh run list`. [2026-11]
- Forge: `.forgejo/workflows/ci.yml` runs the same script on the forge's own runner of the server (`runs-on: [self-hosted, jre-server]`); it runs nowhere while there is no mirror to `forge.jrec.fr`. No workflow deploys. [2026-11]

## Delegated tasks
- `harness-stress` (`.claude/skills/harness-stress`) — a campaign evaluating the skills on the sample projects, on request, fixes in a dedicated PR.

## Maintaining this file
- A review comment that starts with `rule:` is a candidate rule, added here in the same PR with the link.
- Before adding a sentence, look for a guardrail: an enforced rule is shortened, a narrated rule is a debt.

<!-- harvest: last=2026-12-07 ref=faddeab -->
