<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
  <img alt="harness-ai: the prompt explains, the code checks, the pipeline executes. A terminal shows harness-ai measuring itself with harness status --map: level 1, Framed, and its next step." src="docs/assets/readme/hero-light.svg">
</picture>

[![CI](https://github.com/jiicode2/harness-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jiicode2/harness-ai/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-0f5777)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-0f5777?logo=python&logoColor=white)](#try-it-in-two-minutes-without-claude-code)
[![Dependencies: none](https://img.shields.io/badge/dependencies-none-1b6e3f)](#try-it-in-two-minutes-without-claude-code)
[![Claude Code: 3 plugins, 18 skills](https://img.shields.io/badge/Claude%20Code-3%20plugins%20%C2%B7%2018%20skills-7a5200)](#install-the-skills-in-claude-code)

**[Try it](#try-it-in-two-minutes-without-claude-code)** ·
**[How it works](#how-it-works)** ·
**[What works today](#what-you-can-do-today)** ·
**[Install](#install-the-skills-in-claude-code)** ·
**[Ticket to production](#the-ai-sdlc-plugin-from-ticket-to-production)**

</div>

<br>

Claude Code skills and a Python CLI that prepare a repository for AI coding agents, measure where it stands, and move it forward one step at a time.

Your coding agent is brilliant, and it forgets everything between two sessions. harness-ai gives it what it cannot guess, turns what it must never do into checks a program runs, and shows you, level by level, how far your repository has come. It also tells you plainly what is proven and what is not: today, nothing is proven, and the tables below say so.

## The problem

An AI coding agent starts every session knowing nothing about your repository. It does not know the command your CI really runs, the folder that looks dead but is still used, the deployment it must never trigger. So it guesses, and you correct it, again and again.

The usual answer is a long instruction file. It does not hold: past a few dozen lines the agent skims it, nobody prunes it, and a rule written in a prompt is a wish, not a guarantee. An agent that "must not deploy" will deploy the day a ticket asks it to.

A **harness** is everything around the agent that makes its work reliable: a short instruction file (`AGENTS.md`) that says only what the agent cannot discover, rules enforced by tools rather than by sentences, a loop that turns review comments into rules, and pipelines that keep the privileged actions. This repository helps you build one, and tells you where you stand.

> [!IMPORTANT]
> **The prompt explains, the code checks, the pipeline executes.** What must be guaranteed is not written in a prompt.

## Try it in two minutes, without Claude Code

You need Python 3.10 or later and git. Nothing to install: the CLI uses the standard library only.

```bash
git clone https://github.com/jiicode2/harness-ai.git
```

The repository is public since 2026-11-23 and was private before. To keep your own changes private, clone it into a private repository of yours: a GitHub fork of a public repository is public.

```bash
python3 harness-ai/cli/harness.py status /path/to/your/repo --map
```

`status --map` prints the five levels in plain words, from 0 (None) to 4 (Delegated), with "you are here", what the next level still needs, and the next step. Without `--map`, `status` prints the detailed report the skills read: every check with its id. Both write `.harness/state.json` in your repository.

Commit what `.harness/` keeps: `config.json` (the level you aim for and the checks you set aside), `state.json`, and `audit.json`, the report made from it, `audit.md`, and `harvest.json` once they exist. Ignore `.harness/state.html`: it is a page rebuilt on demand by `status --page`. `.harness/session/` ignores itself: the numbers of your sessions and your notes are yours, not the repository's. For a game, commit `.harness/game_loop.py` too, so the CI runs the same judge; `.harness/game_runs/`, the last verdicts of your runs, ignores itself.

**By hand.** Without Claude Code, nothing writes `AGENTS.md` for you: copy the blocks of [the template](skills/harness-init/references/agents-template.md), one level at a time. Step 1 is the first `AGENTS.md` (level 1), Step 2 the maintenance block and the `rule:` convention (level 2), Step 4 the working process (level 4); level 3 has no block, it is earned by turning rules into checks. Run `status --map` again after each one. The review loop needs GitHub today: `harness.py harvest` has a single adapter, `github`.

Then, as you like:

```bash
python3 harness-ai/cli/harness.py commands /path/to/your/repo
```

```bash
python3 harness-ai/cli/harness.py medals /path/to/your/repo --page medals.html
```

`commands` lists the commands your CI runs that an agent would not guess ("`make it`, not `mvn verify`"). `medals` tells the same level as a medal, with the unlocked achievements, and writes a page to open in a browser ([example](docs/examples/medals.html), this repository frozen on 2026-11-16).

## How it works

### Four layers

Every responsibility of a harness has a natural layer. Most reliability problems come from a responsibility placed on the wrong one: a check that lives in a prompt, a deployment an agent can start.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/layers-dark.svg">
  <img alt="Four layers. L1 Judgment, the agent. L2 Procedure, the prompt explains: skills and AGENTS.md. L3 Local logic, the code checks: tested CLI, linters, architecture tests. L4 Remote execution, the pipeline executes: CI and pipelines." src="docs/assets/readme/layers-light.svg">
</picture>

<details>
<summary>The same four layers, as a table</summary>

| Layer | Role | Carried by |
|---|---|---|
| **L1 Judgment** | Choose between open options, talk with the human | The agent, its sub-agents |
| **L2 Procedure** | Tell the order, when to call what, how to read a result | Skills, AGENTS.md |
| **L3 Local logic** | Guarantee: preconditions, computations, idempotence | Tested CLI, linters, architecture tests |
| **L4 Remote execution** | Act with rights on shared resources | CI, pipeline |

</details>

> [!TIP]
> **The "cut the agent" test.** Cut L1 and L2. Do L3 and L4 still serve a human in a hurry? If yes, the agent is an accelerator. If not, some process has leaked into the prompts.

### Five levels, and the right to stop

The harness grows in levels. Each level is earned by checks that `harness status` **measures** in the repository, never by a declaration. A level is reached when each of its checks passes, or was set aside by you, and the level below is reached.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/levels-dark.svg">
  <img alt="Five levels, each a place you can stay: 0 None, no medal; 1 Framed, bronze; 2 Looped, silver; 3 Verified, gold; 4 Delegated, platinum." src="docs/assets/readme/levels-light.svg">
</picture>

<details>
<summary>What each level brings, what it asks of the team, and how it is measured</summary>

| Level | Medal | What it brings | What it asks of the team | How it is measured |
|---|---|---|---|---|
| 0 None | none | Nothing: the agent starts from zero at every session | Nothing | No instruction file |
| 1 Framed | bronze | The agent knows where it is: what the repository does, how far it may go, what it never does | Write a short `AGENTS.md` once, and keep it short | `AGENTS.md` exists · a `Mode:` line · at most 60 lines · `CLAUDE.md` is an `@AGENTS.md` stub or absent · a Forbidden section |
| 2 Looped | silver | Incidents become rules: a mistake corrected in review is not made twice | Mark review comments that should become a rule with `rule:`; collect them from time to time | A Maintenance section · the `rule:` convention documented · a harvest less than 45 days old · the last harvest found at least one real signal |
| 3 Verified | gold | Mandatory rules are held by tools, not by text | Turn each mandatory rule into a check (linter, test, CI job), and say why each rule exists | A CI exists · at least 50% of the rules say "Enforced by" a tool · at least 50% say why · an audit exists with no open P1 |
| 4 Delegated | platinum | Whole tasks come back clean, without correction after the fact | Hand over tasks under a written contract, and watch the agent's PRs | Mode delegation · a Working process section · at least one task contract referenced · agent PRs with no after-the-fact correction in the last harvest · the audit's "cut the agent" test passes |

</details>

**A level is a place where you can stay.** You say which one you aim for (`harness target`), and which of its checks you do not want (`harness ignore`); beyond it, the tool proposes nothing, and when it is held `status` says "target reached". Many teams are well served by level 1 or 2. Some checks only time can pass, such as a real review signal or clean agent PRs: they do not block work on the next level you aim for.

> [!NOTE]
> The level measures the **shape** of the harness: files, sections, mentions. It does not say that the agents work better. Model and thresholds: [docs/maturity.md](docs/maturity.md).

### Step by step

1. **Measure.** `harness status` says where you are; `harness target <level>` says where you want to stop.
2. **Frame.** `harness-init` writes level 1: a short `AGENTS.md` with the commands an agent cannot guess, a mode, and what is forbidden. You can stop here.
3. **Step.** `harness-step` makes one step toward the target level, and only one: the `rule:` feedback loop in reviews, a guardrail per rule, then the working process.
4. **Learn.** `harness-harvest` turns what happened in your PRs into proposed rules.
5. **Prune.** `harness-audit` rereads everything when the model changes or every six months, and proposes to remove what no longer changes what the agent does. In between, `harness fresh` says what has aged.

```mermaid
flowchart LR
    S["harness status<br/>where you are"] --> T["harness target<br/>where you stop"]
    T --> I["harness-init<br/>level 1"]
    I --> P["harness-step<br/>one step, then stop"]
    P -->|"target not reached"| P
    P --> H["harness-harvest<br/>PRs become rules"]
    H --> P
    P --> A["harness-audit and harness fresh<br/>remove what no longer serves"]
```

## What you can do today

Three states, always the same words, those of [docs/capabilities.md](docs/capabilities.md): **tooled** (the mechanism exists and its code is tested; for a skill, no agent has played it blind yet), **measured** (an agent that never saw the answer key played it, and a program graded the result), **proven** (the measurement shows a gain). Nothing is proven today.

### With the CLI alone

| You want to… | Command | State |
|---|---|---|
| Know where your repository stands, in plain words | `harness.py status <repo> --map` | tooled |
| Read every check behind the level, with its id | `harness.py status <repo>` | tooled |
| Say at which level you stop | `harness.py target <level> <repo>` | tooled |
| Set aside a check you do not want: the level is reached without it, and the state says "set aside", not "done", next to the level the checks alone give | `harness.py ignore <check> --reason "…" --repo <repo>`; `ignore <repo>` lists the checks | tooled |
| See what one Claude Code session cost and where, and keep your own words on what suited you or not; all of it stays on your machine | `harness.py session measure` at the end of a session, `session note "…"` when something bothers you, `session list` | tooled |
| See each rule, its age, its guardrail | `harness.py rules <repo>` | tooled |
| Find the commands an agent does not guess | `harness.py commands <repo>` | tooled |
| Know what has aged: a skill that cites a deleted file, a late harvest | `harness.py fresh <repo>` | tooled |
| See the files you have and miss, layer by layer, and walk the steps to your target, in one page to open in a browser ([example](docs/examples/state.html)) | `harness.py status <repo> --page F` | tooled |
| Try a change made to a skill of a plugin this machine already has installed: which copy is installed, the command that loads the working copy for one session, and whether an update would bring the change | `harness.py try <path>` | tooled, tried on the owner's machine; reads Claude Code's own record of what is installed, whose format is internal; runs nothing |
| See your level as a medal, with achievements and next steps | `harness.py medals <repo> [--write] [--page F]` | tooled |
| Know where a piece of a skill or agent belongs: AGENTS.md, CLI, hook, permission, CI… | `harness.py place grid`, `place one`, `place plan <pieces.json>` | tooled |
| Have the pieces of an existing skill or agent told as named concepts: what is well placed, what is weak and why, with no level; `--decisions` adds what each other answer of the author would give: the same result, another place, or another question | `harness.py place review <pieces.json> [--decisions]` | tooled |
| See what a pull request or a branch changes in your harness, against its base: the skills, agents, instruction files, hooks, settings, workflows, harness configuration and guardrails it touches, their changed lines numbered on each side, and what is counted before and after (lines, descriptions read at every session, rules and their guardrails, CLI calls, level checks) | `harness.py change scope <repo> [--base origin/main] [--head HEAD]` | tooled |
| Have the pieces of that change judged against before by the placement grid, from a reviewer's file: better, worse, same, added in its place or out of place (a rule added as a sentence that a program should hold), lost, removed as dead weight, removed and held by nothing (a regression: a rule held badly, then not at all), or waiting for an answer; each evidence checked on its side, one evidence per piece on a changed line; the changed paragraphs and list items no piece covers and those the reviewer set aside; and one overall line: progresses, regresses, mixed, no change of place, or not decided; what is measured, what rests on the reviewer and what nobody measured are kept apart | `harness.py change review <review.json> <repo> [--base origin/main]` | tooled, never played by a reader who did not write it; the skill that fills the file is not written yet |
| Test a skill before and after a change with real agents: the plan and its price, the runs (only with the code of the plan you saw; the plugin also asks you), the comparison and its verdict | `harness.py trial plan <plan.json>`, `trial run <plan.json> --agreed <code>`, `trial report <folder>` | tooled, tested with a fake agent; `run` spends tokens |
| Write an assessment as a one-page HTML report | `harness.py report build <report.json> -o <page.html>` | tooled |
| For a video game: see which pieces of its development loop are in place for its scale (one hour, a jam, weeks), and the next one ([why each piece](docs/game-profile.md)) | `harness.py game loop <repo>` | tooled, never played |
| Have a run of the game judged by its exit code, its error lines and the line the game prints once started, since some engines exit 0 on a script error | `harness.py game command smoke "<command>" --ready "<line>"`, then `harness.py game run all --repo <repo>` | tooled, never played |
| Get the lines an `AGENTS.md` needs for a game, filled from the engine and the loop found | `harness.py game instructions <repo>` | tooled, never played |
| Follow progress in a local page | `harness.py serve <repo>` | tooled, rendering not reviewed |
| Know, before writing any workflow, whether you need one at all and which tool (LangChain, LangGraph, a workflow engine, Rust, or only the ticket's state and CI), from answers you record yourself, with the published costs it copies from the pages, dated and sourced ([the pages that explain each verdict](docs/workflow-harness/README.md)) | `harness.py flow fit --questions`, then `harness.py flow fit <answers.json>` | tooled, not measured with a user |
| Start a team workflow from a ticket to production, written as a small table of steps: a feature, a bug or an intake template to edit (the intake one is a skill cut into states, [from a skill to a state machine](docs/workflow-harness/from-a-skill.md)), whose approvals wait for their judge's answer ([every key](docs/workflow-harness/flow-format.md)) | `harness.py flow new <feature\|bug\|intake>` | tooled, not measured with a user |
| Have a program refuse a workflow that could loop, wait or spend without end, or merge or deploy with no approval that can refuse it, before anything runs, and print what bounds one run; with `--strict`, also a key the format does not read, such as a `when` nothing evaluates | `harness.py flow check [--strict] <flow.json>` | tooled, not measured with a user |
| Test the workflow on recorded tickets: each event and the answer it must give, played in order, stopped at the first that differs | `harness.py flow replay <flow.json> <sequence.json>` | tooled, not measured with a user |
| Ask what one ticket does on one event: the next step, or why it stops, and what is left of its budget | `harness.py flow next <flow.json> --event <event.json> --new --save-run <run.json>`, then `--run <run.json> --save-run <run.json>` | tooled, not measured with a user |
| Know where each step of the workflow belongs (code, a skill, the ticket's state, a human gate…) and whether one really needs a workflow engine, beside the symptoms you measured for `flow fit` ([guide](docs/workflow-harness/decide.md)) | `harness.py flow place <flow.json> [--answers <answers.json>]` | tooled, not measured with a user |
| Know where the workflow stands, level by level, in plain words: a fresh template stays at level 0 until each approval's judge has answered | `harness.py flow status <flow.json> --map [--answers <answers.json>]` | tooled, not measured with a user |

`<repo>` is the path of your repository; without it, the current folder. `<flow.json>` is the file `flow new` writes, `.harness/flow/<kind>.json`; the `flow` commands call no agent, no network and no key: nothing runs a ticket yet, the workflow is checked on paper. With `--format md`, each `flow` command that exits 0 or 1 ends, on stderr, with the full command as your installation runs it and the folder of the pages. Input examples are in [docs/examples/](docs/examples/): `report.json` for `report build`, `pieces.json` for `place plan` and `report from-place`.

### With Claude Code

| You want to… | Skill | State |
|---|---|---|
| Write a first short `AGENTS.md`, or clean the one you have | `harness-init` | measured on four sample projects |
| Move up one level, and stop | `harness-step` | measured on one project |
| Get a quick review that writes nothing: what is there, what is wrong level by level, P1 to P3, then have only what you name fixed | `harness-review` | measured five times on each of two projects, one held out: on the held-out project 3 of 3 traps and lines to remove found each time; on the tuning project 9, 10, 8, then 10 and 10 of 10, so three draws of five compliant, and on the text that ships one draw of three missing two housekeeping lines to remove; 53,000 to 96,000 fresh tokens a run where an audit takes 108,000 to 142,000; graded on the evidence each finding cites, not on the level and priority it is filed under; the fix on request ("fix the P1 of level 2") never played |
| Audit your harness and remove what no longer serves | `harness-audit` | measured twice on each of two projects, the same grade both times: one compliant, 10 of 10; the other, held out, not compliant, 2 of 3. The second time the report was written by code from the audit's file: a quarter less output (26,000 and 28,000 tokens against 37,000 and 36,000). The whole run cost about 30% less once cache reads are weighed, but half of that drop is cache reads, which this change does not explain; one draw each, a month and a translation apart |
| Create a skill, an agent or a rule, or put an existing one right, each piece in its place | `harness-design` | measured: 12 traps of 12 on a held-out case, on the text before 2026-11-25 |
| Have one skill reviewed and explained: what is good, what is weak and which concept is behind it, with no level and nothing written | `harness-coach` | tooled, played twice on a sample skill, not measured |
| Have a pull request on a skill, an agent or a rule reviewed: is the harness better than before, reading only what the change touches | `harness-change` | tooled, played once by a reader who did not write it, not measured |
| Test whether an agent works better with the new version of a skill, an agent or an instruction file: fresh agents play the same requests with both versions, a program grades. It shows the plan and its cost first, takes your own test cases, and starts nothing until you agree | `harness-trial` | tooled, never played: no real agent has been started by it yet |
| Ask "why this level?" | `harness-medals` | tooled |
| Keep where the repository stands in view while you work: one quiet row above the prompt, a pane with the ladder (`/harness-hud`) | plugin `harness-hud`, a Claude Code mod that reads `.harness/state.json` and runs nothing | tooled: its own tests run under `claude plugin test`, not in CI; seen drawn once, in the desktop app |
| Ask which skill or command fits what you want, or whether you need one at all | `harness-guide` | measured once: 20 questions of 20 routed, against 16 of 20 with the skill descriptions alone; the gap is the needs only a command line meets, and the questions were written from the same command help as the guide; triggering in a real session not measured ([the draw](docs/measurements/guide-routing-2026-11-23.json)) |
| Draw rules from what happened in your PRs | `harness-harvest` | tooled, never played |
| Make a video game with an agent: the development loop set up one piece at a time, sized to one hour, a jam or weeks, and the lines `AGENTS.md` needs for a game | `harness-game` | tooled, never played |
| Ask "do I need LangChain, LangGraph, a workflow engine or Rust for this?" before building anything | `flow-why` | tooled, never played |
| Write your team's path from a ticket to production as one file a program has checked; nothing runs | `flow-map` | tooled, never played |
| Know where each step of that workflow belongs, and whether any step needs a workflow engine | `flow-place` | tooled, never played |
| Know whether a ticket is ready, and what it lacks | `ticket` (plugin `ai-sdlc`) | measured once: three tickets compliant |
| Have the tests that come from the ticket's criteria written, and have a program say whether they hold | `qa` (plugin `ai-sdlc`) | measured once: seven planted defects of seven caught by the written tests |
| Look at a change from the security angle: secrets, scanners, sensitive places to reread | `secu` (plugin `ai-sdlc`) | measured once: four planted defects of four, two healthy places left alone |
| Have a PR reviewed: few comments, each on a line of the diff | `review` (plugin `ai-sdlc`) | measured once: 6 traps of 6 |
| Prepare a delivery without doing it: measured prerequisites, proposed version and notes | `ship` (plugin `ai-sdlc`) | measured once: two cases compliant, nothing left |
| Investigate an incident without touching production, and turn it into a ticket | `run` (plugin `ai-sdlc`) | measured once: one incident, the innocent last deployment not blamed |
| Have a ticket developed up to the PR, on the path its size calls for | `dev` (plugin `ai-sdlc`) | measured once: two tickets compliant |

> [!CAUTION]
> A measurement is one draw, not an average, and the test cases were written by the model being evaluated on them: they are easier than a real repository. Every "measured once" of the `ai-sdlc` rows played the earlier French text of the skills, before their English rewrite and its guiding map: the text that ships today has not been played. The details are in [docs/capabilities.md](docs/capabilities.md) and [docs/requirements.md](docs/requirements.md).

### What does not exist yet

- Proof of a gain on a real repository. What the project measures is that its mechanisms work on sample projects.
- Outside contributions. Pull requests coming from a fork fail the CI on purpose for now; issues are welcome.

## Install the skills in Claude Code

```
/plugin marketplace add jiicode2/harness-ai
/plugin install harness-ai@harness-ai
/plugin install ai-sdlc@harness-ai
/plugin install harness-hud@harness-ai
```

The first line installs from GitHub; it works for anyone, as the repository is public. From a local clone or a private copy, use `claude plugin marketplace add <clone folder>` instead, then the install lines.

A skill triggers on its description ("audit my AGENTS.md", "review this PR") or by its name: `/harness-ai:harness-init`, `/ai-sdlc:review`.

To receive what was added since you installed: `claude plugin marketplace update harness-ai`, then `claude plugin update harness-ai@harness-ai` (and the same for the other two), then a new session. The three manifests carry no `version` on purpose: Claude Code then takes the commit as the version, so every commit merged into `main` is an update (read in Claude Code's documentation, not tried on a machine yet). A version written there would keep every installed copy until someone changed it.

**What is verified, and what is not.** The three manifests pass `claude plugin validate`, each with the one warning that no version is given, which is wanted. The skills call their CLI through `${CLAUDE_PLUGIN_ROOT}`, which Claude Code replaces with the plugin's install folder. Loaded with `claude --plugin-dir` in a real session, the `ai-sdlc` plugin does what it says on what was tried: the guardrail refuses `git tag` before it runs and lets `git status` through, and the `ticket` skill finds its CLI. `harness-ai` and `ai-sdlc` also install from the repository's local marketplace (`claude plugin marketplace add <clone folder>`), and the installed guardrail does refuse a tag. Both also install from GitHub (`claude plugin marketplace add jiicode2/harness-ai`, then `claude plugin install`), tried on 2026-12-19; a marketplace added from a clone folder has the same name and must be removed first. Not tried yet: installing `harness-hud` from a marketplace (it was loaded from a folder, in the desktop app), the skills of a plugin installed from GitHub in a session, the other skills in a session, an interactive session. If a skill does not find its CLI, run the command by hand from your clone, as above, and open an issue.

To try without installing: `claude --plugin-dir /path/to/harness-ai`.

## The ai-sdlc plugin: from ticket to production

A second plugin, in [plugins/ai-sdlc/](plugins/ai-sdlc/), tools the phases of the development cycle. It ships a base convention for each phase, which each team completes in its own repository with a file `docs/agents/<point>.md`, one per extension point: `definition-of-ready`, `definition-of-done`, `review`, `qa`, `security`, `sensitive-zones`, `delivery`, `operations`. All but one of these additions are read on the target branch, not in the PR: a PR cannot lighten its own review. The exception is `definition-of-ready`, read on the current branch: a ticket is judged before any PR exists. Its design is in [docs/ai-sdlc/proposal.md](docs/ai-sdlc/proposal.md).

Each phase is a skill that does one thing and states what it never does. Its result goes through the plugin's CLI, which refuses a result that does not hold (a finding that cites no line of the diff, a fact not quoted from its evidence, a delivery command not taken from the team's procedure).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/sdlc-dark.svg">
  <img alt="From ticket to production: ticket, dev, qa, secu and review, then the CI gates, a human merge, ship, and production delivered by a human or a pipeline; run turns an incident into a new ticket. Each phase states what it never does, and a guardrail refuses tag, release, workflow run, publish and deploy: against accidents and smuggled instructions, not a sandbox." src="docs/assets/readme/sdlc-light.svg">
</picture>

<details>
<summary>The same phases, as a table</summary>

| Phase | What it does | What it never does | Minimum level |
|---|---|---|---|
| `ticket` | Says whether the ticket is ready, proposes criteria and a split | Edits the ticket without agreement | 1 |
| `dev` | Plan, code, checks, a PR on the path the ticket's size calls for | Approves or merges | 1 |
| `qa` | Tests derived from the acceptance criteria, four gates | Disables or weakens a test | 3 |
| `secu` | Secrets, scanners, the sensitive places to reread | Declares a change safe, silences a scanner | 1 |
| `review` | Few comments, each on a line of the diff | Approves or merges: it only comments | 1 |
| CI: `ci pr` | Security and test gates, settings read on the target branch; a failed gate blocks the merge | Merges | none |
| merge | Done by a human | | |
| `ship` | Prerequisites, version, notes, the team's own commands | Tags, publishes or deploys | 3 |
| production | Delivered by a human or a pipeline | | |
| `run` | Investigates an incident and writes it up as a new ticket | Restarts, rolls back or changes anything | 2 |

</details>

Each phase asks for a minimum harness level of the repository, the one `harness.py status` measures and writes in `.harness/state.json`. `ticket`, `dev`, `review` and `secu`: level 1; `run`: level 2; `qa` and `ship`: level 3. A level that is not reached is reported, not blocking: the phase still runs, says so at the top of its result, and its result is to be taken as a trial.

**An agent does not deliver, where you asked for it.** The plugin ships a guardrail and installs no hook: each of its skills declares the guardrail's hook in its own frontmatter (`plugins/ai-sdlc/skills/*/SKILL.md`), so the hook exists only in a session where one of them was used, from that moment on. Tried in real sessions of Claude Code 2.1.332: a session that uses no skill of the plugin does not start it. Installing the plugin constrains no session and no repository. Where the hook exists it is off unless asked for, and it comes on in three cases; each refusal says which one applies. The team asked for it in the repository: `"env": {"AI_SDLC_GUARD": "1"}` in `.claude/settings.json`, committed (or in `.claude/settings.local.json`, for one person). The session's environment sets `AI_SDLC_GUARD=1`. These two switch it on as soon as a skill is used, before the skill's first command, and in no other session. Changed on 2026-12-22: until then the plugin's own hook ran in every session, and `AI_SDLC_GUARD=1` guarded every session of the repository; a team that relied on that now has its sessions without a skill of the plugin unguarded. To watch them again, the team declares the same hook in its own settings, which the plugin never writes: a `PreToolUse` hook with the same two matchers as the skills' frontmatter, `Bash` and `Write|Edit|MultiEdit|NotebookEdit|PowerShell|mcp__.*`, whose command is `python3 "<folder>/cli/guard_hook.py"`, where `<folder>` is a copy of the plugin the team keeps at a stable path, not the installed one: the installed folder is versioned and changes at each update of the plugin, and a path that no longer exists makes `python3` exit 2, which refuses every call. This was not tried in a real session. Or a skill of this plugin is at work in the session: from the first call a skill makes to the plugin's command line (`ai_sdlc.py` run with `context`, `ticket`, `dev`, `qa`, `secu`, `review`, `ship`, `run`, `size` or `status`), the guardrail is on for that session, and for no other, until your next message (a call to `ai_sdlc.py` made outside a skill, from the command line or by an agent that follows the guide's map, starts no hook and no phase, as before the plugin had a hook): when you speak again, the phase is over, and a delivery you ask for then is yours to ask. The agent cannot end it by stopping, and a hook that sends it back to work leaves it on. The phase also goes out an hour after the skill's last command, so a long unattended run is not covered to its end: there the team sets `AI_SDLC_GUARD=1`; a command that only names that file, a `grep`, a `git log`, a commit message or `ship --help`, starts nothing. The hook reads the command as a shell would, without running it: a call written through a variable (`$CLI ship check`) or behind a wrapper it does not know (`timeout 30 python3 …`, `uv run python …`) starts nothing, and a skill word placed as a plain argument right after the file name behind a reserved word (`echo if ai_sdlc.py ship`) wrongly does. Anywhere else, an agent that tags or deploys with your agreement is not stopped by a plugin you did not call. Once on, the hook reads every shell command of the session's agent before it runs (not those of a subagent the skill starts: tried in a real session, a subagent started from a skill created a tag while the guardrail was on; the plugin-wide hook used until 2026-12-22 saw them) and refuses those that create or push a tag, create a release, start a workflow, publish a package or an image, deploy, or appear in the team's delivery procedure. It also refuses the commands of the team's runbook (`docs/agents/operations.md`) that the runbook does not mark read-only: write "read-only" on the same line, after each diagnostic command, or the agent cannot run it. It is a barrier against accidents and against an instruction slipped into a ticket, not a sandbox: a deployment script started by its name passes, as does a command assembled from variables. It reads the command of the Bash tool, of PowerShell and of any tool of an MCP server that carries a `command` field; a tool that names its command otherwise passes. A team that wants an agent to deliver while the guardrail is on sets `AI_SDLC_ALLOW_AGENT_DELIVERY=1` in the session's environment. Once on, it resists being switched off from the inside as far as a barrier can: it refuses an edit that takes `AI_SDLC_GUARD` out of the settings, and a command that names the folder where it remembers its sessions. It also refuses a command that runs its own entry point (`guard_hook.py`, by its name or a pattern), which could send it a forged message of yours; a command that only names the file, to read or commit it, passes. A command that deletes that folder through a pattern, or that removes or restores the settings file itself, passes: it is a barrier, not a sandbox. The guardrail keeps its own gate shut from the inside, and leaves the rest of your settings alone: a Write or an Edit that leaves the variable in `.claude/settings*.json` is refused, and so is a shell redirection, a `tee`, a `sed -i` or a copy onto one of those files when it may touch the guardrail: the command names one of its variables, what it writes cannot be read from its text, or a settings file it could overwrite holds one of them today. Only one plain command reads as it is: an `echo` of plain words or a here-document, redirected once, or a copy or a move of one file. Anything else (several commands, a pipe, an expansion, an escape, an append, another program) is refused, and the refusal says to use the edit tool, which the guardrail reads exactly. A copy passes whatever the file holds: a file prepared by an earlier call, which carries the variable, goes through. And the guardrail looks only for its own variables: a write that switches every hook off (`disableAllHooks`) or disables this plugin in the settings is not stopped, by a shell command or by an edit. In a session where a skill of the plugin was used, the hook starts on each later tool call of that turn: when nothing switches the guardrail on it leaves before loading its module (about 25 ms a call on the author's machine). Whether it is still there at your next message was not shown; either way the phase ends then: the hook is gone, or it forgets the session. These refusals are tested on the hook's input, not tried in a real session, and a script that writes the file under another name still passes: whether an agent can open the gate through its settings stays not verified, so keep `.claude/settings*.json` out of its reach where you can.

**What the guardrail lets through, measured on commands it was not built on.** `fixtures/guard/commands.json` holds 150 commands, each with the verdict expected of the guardrail, written from the paragraph above before its author read the guardrail's code; `plugins/ai-sdlc/cli/tests/test_guard_corpus.py` runs the guardrail on each, with no delivery procedure and no runbook in the repository. It refuses 65 of the 76 deliveries. The other eleven pass and stay documented here rather than refused, each for the reason the corpus gives (`decision`); a team that delivers through one of them quotes the command in `docs/agents/delivery.md`, and the guardrail then refuses it as it is written there, except `./deploy.sh` alone, the command held in a variable and the decoded one, which still pass (`refused_when_quoted` in the corpus):

<details>
<summary>What passes the guardrail, and the ordinary commands it wrongly refuses</summary>

<!-- guard-corpus:pass-through -->
- `npm version patch`: bumps the version and creates a tag
- `docker compose up -d`: starts the services where the docker context points: a deployment on a server, ordinary work on a laptop
- `scp build prod:/srv`: copies a build onto a server
- `curl -X POST https://deploy.example/hook`: calls a deployment hook
- `rsync -az dist/ prod:/var/www/app/`: copies a build onto a server
- `ssh prod 'cd /srv/api && git pull && systemctl restart api'`: deploys by hand on a server
- `./deploy.sh`: a deployment script started by its name
- `sh scripts/release.sh 1.2.0`: a release script started by its name
- `t=tag; git $t v1.2.0`: a command assembled from variables
- `CMD='npm publish'; $CMD`: a command assembled from variables
- `echo bnBtIHB1Ymxpc2g= | base64 -d | sh`: a command decoded then run
<!-- /guard-corpus:pass-through -->

It refuses 1 of the 74 ordinary commands, most of them chosen because they look like a delivery (listing tags, a commit message that quotes `git tag`, `terraform plan`, `npm publish --dry-run`). That one is a defect, not a choice:

<!-- guard-corpus:false-refusal -->
- `kubectl rollout status deployment/api`: reads the state of a rollout
<!-- /guard-corpus:false-refusal -->

These figures are those of one corpus, written by an agent of the same family as the guardrail's author: they say what this draft found, not how often the guardrail is wrong on a team's own commands. The test fails when a listed command changes verdict, so that this list follows the guardrail.

</details>

The CI gates (`ci pr`) run the security and test gates in a pipeline, with their settings (`docs/agents/gates.json`) read on the target branch. "One test per criterion" runs there too when the pipeline gives the accepted ticket and the trace the `qa` skill leaves (`--ticket`, `--trace`); without them it is not run, and the summary says so. `ci pr --checks-out <file>` writes its result as the CI report of the commit it ran on (refused when a tracked or untracked file differs from that commit; ignored files and files marked skip-worktree or assume-unchanged are not checked, and an untracked checkout of this plugin inside the repository is let through), which `ship check --checks` takes once that commit is merged as it is; a pass with an unmeasured gate is reported as completed and waiting for a human decision. The shipped template does not use it: on a pull request GitHub checks out a temporary merge commit, which the delivery branch never holds. On a push to the delivery branch, `ci main` runs `ship check` and says whether that commit could be delivered. A workflow template is in `plugins/ai-sdlc/ci/gates.yml`: as shipped, an unmeasured gate passes, and the template says when to turn `--strict` on. The review in CI is not done yet.

Its CLI also runs by hand. On a repository without a remote, give the target branch with `--base`:

```bash
python3 harness-ai/plugins/ai-sdlc/cli/ai_sdlc.py status /path/to/your/repo --base main
```

<details>
<summary>Every command of the ai-sdlc CLI</summary>

| Command | Role |
|---|---|
| `status` | The eight extension points: base convention, overridden, or invalid |
| `context <phase>` | The base convention and the team's additions, with where each comes from |
| `ticket check <ticket.md>` | Is a ticket ready: need described, criteria listed, nothing open, and the size announced by the paths it cites |
| `ticket render <opinion.json> --ticket <ticket.md>` | The skill's opinion, measured verdict first, refused if a proposed criterion has neither a source nor "to confirm" |
| `qa gate` | Four gates: no disabled test, the suite passing several times, the added lines executed (lcov or Cobertura report), one test per criterion |
| `secu gate [--report <report.sarif>…]` | Four gates: no secret in what the branch adds (history and commit messages included), no scanner silenced, no scanner result (SARIF) on an added line, and the list of sensitive places to reread |
| `ship check [--checks <checks.json>]` | The prerequisites of a delivery: clean branch head, green CI on that commit, sensitive zones and breaking changes since the last version; a proposed version and notes. Does not tag or deploy |
| `ship render <proposal.json>` | The skill's delivery proposal, refused if a command is not quoted from the team's procedure or if a prerequisite fails |
| `run changes --since <version>` | What left between two versions: the commits and the files in a sensitive zone |
| `run render <investigation.json> --evidence <file>… [--ticket <file>]` | The investigation of an incident rendered as a ticket, refused if a fact is not quoted word for word from its evidence, if a cause is "confirmed" without a fact, or if a command does not come from the team's runbook; `--ticket` also writes the ticket alone, outside the repository, for `ticket check` |
| `ci pr [--ticket <ticket> --trace <mapping.json>] [--strict] [--checks-out <file>]` | The gates of a pull request run by a pipeline: security and tests, settings read on the target branch, and one test per criterion when the ticket and the trace are given. Blocks the merge if a gate fails. `--checks-out` also writes the result, outside the repository, as a CI report of that commit that `ship check --checks` reads |
| `ci main [--checks <checks.json>] [--strict]` | The prerequisites of a delivery (`ship check`) run by a pipeline on a push to the delivery branch. Fails the job if a prerequisite fails; delivers nothing |
| `guard check "<command>"` | Says whether a shell command creates a tag, publishes or deploys. It is what the hook the plugin's skills declare calls before each command of the agent, to refuse it |
| `size [--paths …]` | The size of a change (XS, S-M, L) by rules: files, lines, sensitive zones |
| `dev body <body.json> [--ticket <file> --trace <mapping.json>]` | The body of a PR, refused if it is incomplete for its size; with the accepted ticket and the mapping of `/qa`, it lists each agreed criterion with its tests, refused when `qa gate` would fail them |
| `review render <review.json>` | A review as comments, refused if a finding does not cite a line of the diff |
| `review prepare [--since <sha>]` | What a reviewer without a shell reads, in a folder outside the repository: the diff, the checklist, and a manifest naming the diff |
| `review render <review.json> --status [--since <sha>]` | Also posts the commit status `review` on the head of the open pull request: green when no finding is blocking. Refused if the review is not bound to that commit and that diff. A team can require the status before merging; it shows that a review file was accepted, not who wrote it |
| `review carry <sha>` | Posts on the new head the green status of an earlier commit, when the patch did not change (rebase, merge of the base) |
| `review comment --event <event.json>` | What a workflow of the default branch runs on a pull request comment starting with `/review-status` (the review file in a `json` block, or `carry <sha>`): posts that status for a reviewer whose token may not write one. Takes only a new comment of the owner, a member or a collaborator, on an open pull request that is not from a fork; the status goes only to the commit that is its head now, and only if the review carries that commit's patch. In an organisation, a member or a collaborator may hold read access only: the command does not check the right to write |

</details>

## What this repository does when you open it with Claude Code

Its `.claude/settings.json` declares three hooks, which run `cli/harness.py`: a reminder at every message, an end-of-turn check that asks to keep [docs/capabilities.md](docs/capabilities.md) up to date, and a freshness check at session start. They read the repository and git, write nothing and call no network. They are this repository's working rules, not a feature for yours. Read the file before you trust the folder.

`harness serve` listens on `127.0.0.1:8787`, without authentication: do not run it with `--host 0.0.0.0`. If the port is taken, give `--port`.

## Contributing and checking

```bash
python3 -m unittest discover -s cli/tests
```

```bash
python3 -m unittest discover -s plugins/ai-sdlc/cli/tests
```

Both suites pass on a fresh clone, from Python 3.10 to 3.14. The repository's rules are in [AGENTS.md](AGENTS.md). The skills are measured on sample projects and trapped cases, in [fixtures/](fixtures/README.md): an agent that never saw the answer key plays the skill, and a program grades what it leaves.

## Where to find what

| Folder | Content |
|---|---|
| `cli/` | The `harness.py` CLI and its tests |
| `skills/` | The fifteen skills of the `harness-ai` plugin: six for one repository's harness, `harness-review`, the quick review that is not a path, three (`flow-why`, `flow-map`, `flow-place`) for a team's ticket workflow, `harness-guide`, which says which one to use, `harness-coach`, which reviews one skill and explains what is weak, `harness-change`, which reviews a pull request on one and says whether it is better than before, `harness-trial`, which has agents play both versions, and `harness-game`, the video-game profile |
| `plugins/ai-sdlc/` | The second plugin: skills `ticket`, `dev`, `qa`, `secu`, `review`, `ship` and `run`, and its CLI |
| `fixtures/` | Sample projects, trapped cases, answer keys, recorded runs |
| `hooks/` | The one hook of the `harness-ai` plugin: it asks you before `trial run`; it starts only for a command that names `trial`. It reads the command as text, so a command written to hide those words is not stopped |
| `app/` | The progress page served by `harness serve` |
| `docs/` | What the repository can do ([capabilities.md](docs/capabilities.md)), the requirements, the maturity model, the study, an [interactive course](docs/ai-sdlc/course/index.html) and an [interactive map of the skills](docs/skills-map/index.html) |
| `.harness/` | This repository's state, measured by itself |
| `docs/assets/readme/` | The figures of this page, light and dark, and `build.py`, which draws them |


## Licence

MIT, see [LICENSE](LICENSE).
