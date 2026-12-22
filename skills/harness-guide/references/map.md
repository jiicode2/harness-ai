# Map: what you want → what to use

Every skill and every top-level command of both plugins has its line here; `cli/tests/test_guide.py` fails when one is missing. Skills of the `ai-sdlc` plugin need it installed: `/plugin install ai-sdlc@harness-ai`.

## First: maybe nothing

A model reads a repository well. If the user only wants to code, fix or explain something, no skill is needed: answer the request itself. A short `AGENTS.md` (what the agent cannot discover alone, the forbidden actions) is the one thing almost every repository gains from; beyond that, each level is a choice, and stopping is fine (`${CLAUDE_PLUGIN_ROOT}/docs/maturity.md`).

Not sure which of the lines below fits: `harness-guide`, the skill that reads this map.

## The AI setup of one repository (plugin `harness-ai`)

| You want to… | Use | Not this |
|---|---|---|
| Start with Claude Code, Copilot or Cursor on a repository; write or redo `AGENTS.md` / `CLAUDE.md` | `harness-init` | `harness-step` once level 1 is reached |
| Know where the repository stands, what the next step is, go up one level, or stop at one | `harness-step` | `harness-audit` for a full review |
| Keep the level in view above the prompt while you work | the plugin harness-hud, a Claude Code mod installed apart from this one (its install line is in the README, under "Install the skills"); its command harness-hud opens the pane | it only shows the state last written: `harness-medals` to have it explained, `harness-step` to move |
| Have the level told as a medal, the unlocked achievements, a badge or the medals page | `harness-medals` | it changes nothing but its medals file: to move, `harness-step` |
| Get a quick review without the step-by-step path: what is there, what the setup does not do, what is wrong level by level with P1, P2, P3; then have only what you name fixed ("fix the P1 of level 2"). Also to understand a setup you did not write, a large agent framework included | `harness-review` | `harness-audit` for one verdict per file and a written report; `harness-init` then `harness-step` to be guided through the whole setup |
| Audit an existing setup: is each rule, skill, agent, script and workflow in its place, what still serves | `harness-audit` | `harness-design` for one piece only |
| Have one skill, agent or rule reviewed and explained: what is good, what is weak, which concept is behind it; nothing is written, no level is mentioned | `harness-coach` | `harness-design` to place the pieces and set up the files |
| Have a pull request or a branch that changes a skill, an agent or a rule reviewed: is the harness better than before, piece by piece, reading only what the change touches | `harness-change` | `harness-coach` to read one whole skill as it stands; the ai-sdlc skill `review` for the code of the change |
| Know whether an agent really works better with the new version of a skill, an agent or an instruction file: fresh agents play the same requests with both versions, a program grades; the plan and its cost are shown first and nothing starts without a yes | `harness-trial` | `harness-change` to compare the two texts, which costs no run |
| Create one skill, agent, rule, hook or tool, or put an existing one right: "skill or agent?", "should this be code?", "where do I put this?" | `harness-design` | `harness-coach` to understand first, without changing anything |
| Turn what happened in PRs and reviews (`rule:` comments, fixes after the fact, reverts) into rules | `harness-harvest` | `harness-audit` if no change is wanted |
| Make a video game with an agent: the development loop sized to one hour, a jam or weeks, the engine's traps, and the lines an `AGENTS.md` needs for a game | `harness-game` | `harness-init` for a repository that is not a game; the game's design (concept, mechanics to cut) is the owner's |

## A team's path from ticket to production (plugin `harness-ai`)

| You want to… | Use | Not this |
|---|---|---|
| Know whether LangChain, LangGraph, Temporal, a workflow engine or Rust is needed, before building | `flow-why` | `flow-place` once a flow is written |
| Write down how a ticket type goes from ticket to production, as one checked file | `flow-map` | `harness-step` for one repository's level |
| Know where each step of that flow belongs, and whether one needs an engine | `flow-place` | `harness-design` for a piece inside one repository |

## One ticket or one change (plugin `ai-sdlc`)

| You want to… | Use | Not this |
|---|---|---|
| Know whether a ticket is ready for an agent, and what it lacks | `ticket` | `dev` to do it |
| Have a ticket developed up to the pull request | `dev` | `review` to read someone's change |
| Have the tests derived from the acceptance criteria, and checked by a program | `qa` | `dev` writes the code |
| Have a PR or a branch reviewed | `review` | `secu` for the security angle only |
| Look at a change for secrets, scanners, sensitive places | `secu` | `review` for a general review |
| Prepare a release: what ships, is CI green on that commit, version and notes (nothing is published) | `ship` | it never deploys |
| Investigate a production incident and turn it into a ticket (nothing is touched in production) | `run` | `dev` to fix it, `ship` to deliver the fix |

## Neighbours that are often confused

- **review, the guided path, or audit?** A first look that writes nothing and leaves you the choice of what to fix: `harness-review`. The whole setup built with you, one level at a time: `harness-init`, then `harness-step`. One verdict on every file, with removals and a report kept in the repository: `harness-audit`.
- **init, step or audit?** Nothing yet, or a long file to redo: `harness-init`. Level 1 reached and you want the next thing: `harness-step`. You want a verdict on everything that exists, with removals: `harness-audit`.
- **coach or change?** `harness-coach` reads one whole artifact as it stands. `harness-change` reads a pull request on it: only the changed lines, before and after, and says better or worse.
- **change or trial?** `harness-change` reads both texts and says whether each piece is better held. `harness-trial` has agents work with both and says whether the results are better: it spends tokens, on the user's yes.
- **change or review?** A pull request on a skill, an agent or a rule, for what it does to the harness: `harness-change`. A pull request for its code, with the team's checklist: the ai-sdlc skill `review`.
- **coach or design?** Both read one piece with the same grid. `harness-coach` explains and stops: what holds, what does not, in named concepts. `harness-design` shows the plan and sets up the files.
- **design or audit?** One piece, new or existing: `harness-design`. The whole setup: `harness-audit`.
- **harvest or audit?** Evidence from real PRs, with a PR of changes: `harness-harvest`. A review of what exists today: `harness-audit`.
- **game or init?** A video game: `harness-game`, which writes the instruction lines a game needs and sets up its loop. Any other repository: `harness-init`.
- **step or medals?** Both start from the same measurement; `harness-medals` only shows it, `harness-step` acts on it.
- **flow-place or harness-design?** A step of a team workflow spanning tickets and repositories: `flow-place`. A rule, script or hook inside one repository: `harness-design`.
- **review or secu?** Both only comment. `secu` runs the scanners and looks at the sensitive places; `review` reads the whole change.

## Commands without a skill

The `harness-ai` plugin installs the whole repository, so both command lines are under its folder: `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" <command>` and `python3 "${CLAUDE_PLUGIN_ROOT}/plugins/ai-sdlc/cli/ai_sdlc.py" <command>` (from a clone: `cli/harness.py`, `plugins/ai-sdlc/cli/ai_sdlc.py`). `--help` on each says the rest.

| Command | What it gives |
|---|---|
| `harness status` | the level 0 to 4 and the next action; `--map` in plain words, `--page` as one HTML page |
| `harness target` | declares where you want to stop: beyond it, nothing is proposed |
| `harness ignore` | sets a check of the levels aside, with its reason: the level is then reached without it, shown as set aside; alone, lists the checks |
| `harness session` | `measure`: what one Claude Code session cost (an estimate for the whole session, and output tokens by skill), how many prompts you typed and how many tool calls were refused or interrupted; `note "…"`: your own words on what suited you or not; `list`: the sessions measured. Kept on the machine, nothing is sent |
| `harness review` | what is there (every instruction file, skill, agent, command, hook and workflow, with its size) and what is wrong level by level, each finding P1 to P3; `--inventory` for the list alone, `--findings` to check and merge what a reader found, `--level` and `--priority` for the list to fix. Writes nothing |
| `harness rules` | each rule of `AGENTS.md`, its date, its guardrail, its why |
| `harness medals` | the medal and the achievements, `--page` for the page |
| `harness commands` | the commands an agent does not guess: what the CI really runs |
| `harness fresh` | what has aged: a skill citing a vanished file, a late harvest |
| `harness place` | where a piece of a harness goes, from closed questions (`grid`, `one`, `plan`); `review` tells an existing piece as named concepts |
| `harness change` | what a pull request or a branch changes in a harness, against its base: `scope` lists the skills, agents, instruction files, hooks, settings and workflows it touches, their changed lines and their numbers before and after; `review` takes a reader's pieces of that change and says for each better, worse, same, added in its place or out of place, lost, removed as dead weight, removed and held by nothing (a regression) or waiting, which changed paragraphs and list items no piece covers, then one overall line |
| `harness trial` | `plan`: what a before-and-after test of a skill, an agent or an instruction file would play and cost; `run`: plays it, only with the code of the plan shown, and spends tokens; `report`: both versions side by side and one verdict; `gate`: the hook the skill declares, which asks the user before `run` |
| `harness try` | for a skill, agent or hook of a plugin this machine has installed: which copy is installed, the command that loads the working copy for one session, whether an update would bring the change. Runs nothing |
| `harness report` | a one-page HTML assessment, always in the same format |
| `harness serve` | a local page that follows the state (http://127.0.0.1:8787) |
| `harness game` | the video-game profile: `loop` (the pieces of a game's development loop for its scale), `detect`, `set`, `command`, `run` (judges a run by its exit code, its error lines and the game's ready line), `runner`, `instructions`, `profile` |
| `harness flow` | a ticket workflow on paper: `fit`, `new`, `check`, `place`, `next`, `status`, `replay` |
| `harness harvest` | the GitHub evidence `harness-harvest` reads |
| `harness audit` | `check`: the file `harness-audit` writes is one `harness status` counts; `render`: the report of that audit in its fixed sections, written from the file |
| `harness fixture`, `harness bench`, `harness keys`, `harness progress` | for this repository's own maintenance: sample projects, the task bench, answer keys, the progress plan |
| `ai_sdlc.py context`, `ai_sdlc.py status` | what the base checklists are and what the team added in its repository |
| `ai_sdlc.py review`, `ai_sdlc.py size`, `ai_sdlc.py dev`, `ai_sdlc.py ticket`, `ai_sdlc.py qa`, `ai_sdlc.py secu`, `ai_sdlc.py ship`, `ai_sdlc.py run` | the deterministic half of each `ai-sdlc` skill |
| `ai_sdlc.py ci` | the same gates in a pipeline: `ci pr` on a pull request, `ci main` on the delivery branch |
| `ai_sdlc.py measure` | a team's pull-request signals over a period, agent authors apart |
| `ai_sdlc.py guard` | says whether a shell command delivers (tag, publish, deploy); the hook the plugin's skills declare, which runs only in a session where one was used, refuses it there where the guardrail was asked for (`AI_SDLC_GUARD=1` in the repository's settings or the session's environment) or while a skill of the plugin is at work in the session, until your next message, and nowhere else |
| `ai_sdlc.py fixture` | grades the sample cases of the plugin |

## Where to read more

These pages ship with the `harness-ai` plugin, not with the user's repository: read them under the plugin folder.

| Question | Read |
|---|---|
| What the five levels are, and why stopping is fine | `${CLAUDE_PLUGIN_ROOT}/docs/maturity.md` |
| What each skill can really do today, and how it was measured | `${CLAUDE_PLUGIN_ROOT}/docs/capabilities.md` |
| How to decide where a step of a workflow goes | `${CLAUDE_PLUGIN_ROOT}/docs/workflow-harness/decide.md` |
| LangChain, LangGraph, engines, Rust, cost | `${CLAUDE_PLUGIN_ROOT}/docs/workflow-harness/` (`langchain.md`, `langgraph.md`, `engines.md`, `rust.md`, `costs.md`) |
| The ticket-to-production plugin, its design and a course | `${CLAUDE_PLUGIN_ROOT}/docs/ai-sdlc/README.md`, `${CLAUDE_PLUGIN_ROOT}/docs/ai-sdlc/course/index.html` |
| Examples of what the commands produce | `${CLAUDE_PLUGIN_ROOT}/docs/examples/` |
| Sample projects with their traps, to try a skill | `${CLAUDE_PLUGIN_ROOT}/fixtures/` |
