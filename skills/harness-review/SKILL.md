---
name: harness-review
description: Gives a quick review of the AI setup of a repository, without entering the level-by-level path — lists by code what is there (instruction files, skills, agents, commands, hooks, workflows), says in a few lines what the setup does and what it does not do, then what is wrong level by level, each finding P1, P2 or P3 with a path and a line as proof; writes nothing, sets nothing up, and then fixes only what the user names. Use when the user wants a first opinion or a short list ("just review my setup", "tell me what is wrong", "what is critical here?"), wants to understand a setup they did not write (a third-party repository, a large agent or SDLC framework: what it does, what it does not do, what to change first), or names findings to fix after a review ("fix the P1 of level 2", "fix 3.P2.a") — also in French: « fais juste une petite revue », « dis-moi ce qui ne va pas », « aide-moi à comprendre ce framework », « règle les P1 du niveau 2 » — even without the word review. Do not use to be guided through the whole setup from the start (harness-init, then harness-step), for a full audit with one verdict per file and a written report (harness-audit), to review one single skill or agent (harness-coach), or to review a pull request that changes one (harness-change).
---

# Harness review — what is there, what is wrong, and nothing else

A review is the short way in: one screen, no file written, no level to aim for. The user reads it, then decides: stop there, have one group of findings fixed, or ask for the guided path.

Three rules:
- **Nothing is written, nothing is set up.** No file in the repository, no `.harness/`, no target asked. The findings file lives in a temporary folder outside the repository.
- **The user leads.** The review ends on a list and stops. What gets fixed is what they name, and nothing next to it.
- **Every finding has a proof.** A path and a line the user can open. The command refuses a finding whose evidence does not exist: a finding you cannot prove goes out, it is not reworded.

## Steps

### 1. Say what will happen
Three lines before reading anything, in the user's language: **Goal** (say what is there and what is wrong, most serious first) · **What you get** (one screen: what the setup is, what it does not do, the findings level by level with P1, P2, P3) · **What it does not do** (it writes nothing; you choose what gets fixed afterwards). Do not show the level ladder, do not ask for a target. Ask a question only when the scope cannot be guessed (several setups in one repository).

### 2. List what is there, by code
`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" review --inventory <repo>` gives every artifact by kind, with its size and what it says of itself, in one call. Do not list folders by hand. With more than forty artifacts of a kind, `--all` lists the rest.

### 3. Read what decides, not everything
Read in full what is small and decides the rest: the instruction files, the hooks, the CI workflows, the plugin manifests, and the scripts they call. For skills, agents and commands: up to fifteen, read them all; beyond, read the entry points (those the instruction files, the commands or the manifests name), the three biggest, and one or two per family, and say in the answer which ones you did not open. On a large setup, hand one family each to sub-agents with the questions below; each returns findings with `path:line`.

File each thing that is wrong under the level it holds back:

| Level | It is about | Look for |
|---|---|---|
| 1 Framed | what the agent is told | a statement that is false or dated (a command, a path, a version: check it against the repository) · two files that contradict each other · lines the agent would find alone, which cost attention · what only a person knows and nobody wrote: the commands the CI really runs (`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" commands <repo>`), what must never be done |
| 2 Looped | how the setup learns | no way for a review remark to become a rule · rules with no date and no reason, which nobody will dare remove · a file nobody maintains |
| 3 Verified | what is enforced | each "must", "always", "never": does a test, a lint rule, a hook or a CI job fail when it is broken? · a rule that names a guard which does not check it · a hook or a check that can be skipped by whoever it constrains |
| 4 Delegated | what is handed over | a skill, agent or command whose precondition is told in prose instead of checked by code · an action with rights (publish, deploy, merge, delete) reachable with no plan and no human stop · a computation done in prose (a version, a date, a count) · the same logic in two scripts · a description that does not say when to use the piece · a piece nothing calls |

**P1**: it misleads the agent, or lets a mandatory step be skipped, today. **P2**: it weakens the setup and will end up costing. **P3**: housekeeping. A told rule is a P1 only when breaking it has a consequence on the product, production or security; a style convention with no guard is a P3 at most. Between two priorities, take the lower. A piece that is healthy is not a finding: it goes in "what holds".

### 4. Write the findings, and have them checked
In a temporary folder outside the repository (`mktemp -d`), one JSON file:

```json
{"findings": [
  {"level": 3, "priority": "P1", "title": "<one line: what is wrong>", "evidence": ["<path>:<line>"],
   "why": "<what goes wrong if nothing changes>", "fix": "<the smallest change that settles it>"}
]}
```

One finding is one problem, with one to six evidences: the places that decide, not every place it shows. An evidence is a path relative to the repository, with its line (`path:12`) or a short range (`path:12-14`). Run `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" review <repo>` once without the file: what it already measures is not written again, unless you add the cause or the proof it lacks.

Then `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" review <repo> --findings <file>`: it checks every evidence, adds what it measures itself, and prints the findings under their level with a handle each (`2.P1.a`). Fix the file until it passes.

### 5. Answer on one screen, then stop
In the user's language, in this order:
1. **What this setup is**: three to six lines. What it is for, its pieces and who calls what, what the agent reads at every session.
2. **What it does not do**: the gaps, as facts. The parts of the work nothing covers (from the ticket to production: ticket, code, tests, security, review, delivery, incidents), what it promises in prose that no code holds, what only works with a person watching.
3. **What holds**: two to four lines on the healthy part.
4. **What is wrong, level by level**: the command's table, then one block per level, in the order of the levels, and inside a level P1 first, then P2, then P3, each finding with its handle. A level that is "not there at all" takes one line: it is a fact, not a debt. Explain a term the first time it appears.
5. **What you can ask next**: the command's closing lines.

### 6. When the user names what to fix
"Fix the P1 of level 2", "fix 3.P2.a": `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" review <repo> --findings <file> --level 2 --priority P1` gives the list; if the findings file of this conversation is gone, redo steps 2 to 4 first. Then, one finding at a time: say the change in one sentence, make it, show the diff.
- Fix what was named, and only that: no cleanup next to it, no next level.
- A finding marked `[measured]` is fixed with the material of its check, in `${CLAUDE_PLUGIN_ROOT}/skills/harness-step/references/steps.md`.
- A deletion, and any change to something that acts with rights (a workflow, a hook, permissions), waits for a yes, finding by finding.
- If the user says they do not want a check, record it in their words: `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" ignore <check> --reason "<their words>" --repo <repo>`, with the check a `[measured: check …]` finding names. Never on your own.
- A repository that is not theirs to change (a framework they are evaluating): edit nothing, give each change as a diff in the answer.

When done, take the fixed findings out of the file, run the review again and show the level table before and after, with the findings that remain: their handles are numbered again, so the old ones no longer hold.

## Common pitfalls
- Opening on the level ladder, or asking how far the user wants to go: that is the guided path, and they did not ask for it.
- Expanding four levels of missing things on a repository that has nothing: one finding, "there is no instruction file", and one line per level.
- Reading two hundred skills one by one instead of starting from the inventory.
- Reporting a healthy piece to have something to say, or a P1 to look serious.
- Describing a framework by its README: say what its files make an agent do, and what no code holds.
- Fixing more than was named.
