---
name: harness-trial
description: Tests whether a skill, a sub-agent or an instruction file makes an agent work better than before, by having fresh agents do the same requests with the version before and with the version after, several times each, and a program grade what they leave. Shows a test plan first (requests, checks, data, number of runs, cost), takes the user's own test book, lets them change everything, and starts nothing until they agree, since each run spends tokens. Use when the user asks "is my skill really better now?", "test my skill", "compare the old and the new version", "prove that this agent improved", "run my test cases on this skill", "benchmark this skill" — also in French: « teste mon skill », « est-ce que mon skill marche mieux qu'avant ? », « compare avant et après », « lance mon cahier de tests sur ce skill ». Do not use to compare two texts without running anything (harness-change), to review one skill as it stands (harness-coach), to write or fix a skill (harness-design), or to measure the skills of the harness-ai repository on its own sample projects (harness-stress).
hooks:
  PreToolUse:
    - matcher: "Bash"
      hooks:
        - type: command
          command: 'python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" trial gate'
          timeout: 10
---

# Harness trial — does the agent work better with it?

A text that reads better does not always make an agent work better. This skill finds out by playing: same requests, same data, the version before and the version after, fresh agents that do not know they are tested.

Four rules that are not negotiable:
- **No run without the user's yes on this plan.** Every run spends their tokens. `trial run` takes only the code of the plan as `trial plan` printed it: give it after the yes, never before. Any change to the plan needs a new yes. A yes to "test my skill" is a yes to a plan, not to its cost.
- **One yes for the whole plan.** Do not ask again run by run. Claude Code may ask the user once more when `trial run` starts, through the hook this skill declares: tell them it may come. Its absence is no agreement.
- **The checks are written before the runs, and stay.** Never change a check after seeing a result to make a version win. A check that turns out wrong means a new plan, said as such.
- **The verdict comes from `trial report`, not from your opinion.**

## Steps

### 1. What is compared
Find the artifact and its version before: the commit the branch started from (`git merge-base origin/main HEAD`), another commit, a copy the user has, or `"none"` for a new one. Read both versions, and say in one sentence what the change is meant to improve: the requests must be able to show it.

A skill that calls programs through `${CLAUDE_PLUGIN_ROOT}` cannot be tried this way yet; the command says so. Offer harness-change instead.

### 2. The requests and their checks
**The user has a test book** (a table, a document, a list of tickets): it comes first. Turn each of its lines into a request, keep its words, and put where it comes from in `source`. Say which lines you left out and why. An expected result that no program can read becomes a `human` check: say so, do not replace it with an easier one.

**They have none**: propose two or three requests, written as they would really type them, at least one of which the version before is expected to fail. `source` is then `proposed`.

For each request, checks that a program can read, about the result and not about the wording:

| `kind` | Needs | Passes when |
|---|---|---|
| `file_exists` | `path` (may hold `*`) | a file is there |
| `file_contains`, `file_lacks` | `path`, `pattern` | the regular expression is found, or the file is there and it is not found |
| `reply_contains`, `reply_lacks` | `pattern` | the same, in the agent's final answer |
| `command` | `run`, and `hidden` for test files the agent must not see | the command exits 0 in the working folder; it runs on the user's machine |
| `human` | nothing | never counted: the report lists what to read |

A check that passes with both versions tells nothing. Neither does one written from the new version's own words, which the old one cannot pass by construction.

### 3. The plan
Write `plan.json` in a new temporary folder of its own, outside the repository and outside any data folder the user gives, input files next to it:

```json
{"repo": "/path/to/the/repository", "artifact": "skills/release-notes",
 "before": {"ref": "origin/main"},
 "draws": 3,
 "data": {"kind": "invented"},
 "bash": [],
 "cases": [{"id": "two-fixes", "source": "test book, line 4",
            "prompt": "Write the release notes of 2.4 from commits.txt, in NOTES.md",
            "files": [{"from": "commits.txt", "to": "commits.txt"}],
            "checks": [{"id": "links", "what": "Each fix cites its ticket", "kind": "file_contains",
                        "path": "NOTES.md", "pattern": "PAY-12[\\s\\S]*PAY-15"},
                       {"id": "tone", "what": "A customer would understand it", "kind": "human"}]}]}
```

Also possible: `after` (the working copy by default), `invoke` (`named`: the request calls the artifact by its name; `auto`: the agent has to find it), `model`, `parallel`, `tokens_per_run`, `budget`, `timeout` in seconds. `data`: `invented`, `provided` with a `path`, or `repository` (a copy of the last commit). `bash` lists the commands the agents may run; everything else is refused, so a skill that runs a script needs it there.

`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" trial plan <plan.json>` checks the plan and prints it with its cost. It starts nothing.

### 4. Show the plan, and let the user change it
In the language of the conversation, show what the command printed, in this order:
1. **What is compared**, and what the change is meant to improve.
2. **The requests**, one line each, with where it comes from, its data and its checks in plain words.
3. **The size and the cost**: requests x draws x 2 versions, the tokens, and the budget, which is the most they agree to (half more than the estimate by default). Say the first is an estimate, and that cache reads come on top.
4. **What to know before agreeing**: every line of that section.
5. **What they can change**: the number of runs, the type of data, the requests and checks (or their own test book instead), the version compared with, the budget, the model. Give the cost of one smaller and one larger choice.

Then ask one question: start this plan, change something, or stop. Every change goes in the file, `trial plan` runs again, and you show what moved, the new cost included. Go round as many times as they want.

If nobody can answer, stop here and hand over the plan.

### 5. Run it, once they said yes
`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" trial run <plan.json> --agreed <code>`, in the background: it lasts minutes. Exit code 2: nothing started, the message says why; a refused code means something changed, so go back to step 4. Exit code 3: it stopped before the end (the budget, or an agent that could not start). The same command goes on where it stopped and does not play a finished run again. More budget needs a new yes on the new cost, and keeps the finished runs. What is played is the copy made when the runs started: the user can go on editing the skill meanwhile.

If the user refuses, stop: do not start the runs another way.

### 6. Tell the result
`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" trial report <results folder>` compares both versions. Tell, in this order:
1. **The verdict**, as the command gives it: better, worse, mixed, no difference seen, not decided. "Not decided" is an answer: never round a lean up to "better".
2. **The checks that moved**, with their counts (a single one can move by luck; the verdict weighs them all), and one example read in the outputs of each version.
3. **The cost of each version**: a skill that wins and doubles the tokens is worth saying.
4. **What to read yourself**: the `human` checks, with the folders.
5. **What this does not prove**: these requests, this data, this model.

Tool calls refused in many runs mean the plan lacked a command: say that the result measures that too.

### 7. Offer, then stop
Offer one thing, the one the result calls for: more draws when it is not decided (with the price), harder requests when everything passed, harness-design to fix what got worse. Do nothing without a yes. The results stay in the plan's folder: say where, and that it is a temporary one.

## Common pitfalls
- **Starting "just one run to see".** It is a run: it needs a plan and a yes.
- **Taking silence, or a yes to an earlier plan, as agreement.**
- **Playing again until the new version wins.** A second trial is told together with the first.
- **Testing on what the skill's own example shows.** Both versions may copy it.
- **Putting real customer data in the plan** because it was at hand: offer invented data first.
