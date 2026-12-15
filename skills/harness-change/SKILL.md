---
name: harness-change
description: Reviews a pull request or a branch that changes a skill, an agent, a rule, an instruction file, a hook or a workflow, and says whether the harness is better than before — reads only what the change touches, on both sides, understands what the artifact is for, where the change starts from and where it tries to go, then tells piece by piece what got better, what got worse, what was added out of its place (a rule written as a sentence that a program should hold), what was lost, and one overall line: progresses, regresses, mixed, no change of place. Writes nothing in the repository and never re-judges the rest of the skill. Use when the user says "I made a pull request on this skill", "review my PR on the agent", "is this change to the skill better?", "does this PR improve the harness?", "did I make it worse?" — also in French: « j'ai fait une pull request sur ce skill », « relis ma PR sur l'agent », « est-ce que c'est mieux qu'avant ? », « est-ce que cette PR améliore le harnais ? », « est-ce que j'ai fait une régression ? ». Do not use to review one whole skill or agent as it stands (harness-coach), to audit a whole setup (harness-audit), to review the code of a change (the ai-sdlc skill review), or to place the pieces and set up the files (harness-design).
---

# Harness change — is it better than before?

Someone changed a skill, an agent or a rule and asks one question: is the harness better with this change than without it. This skill answers that question and no other. It reads the lines the change touches, on the side it starts from and the side it ends on, and leaves the rest of the artifact alone: a whole artifact is harness-coach's to read.

Four rules that are not negotiable:
- **The verdict comes from `harness change review`, not from your opinion.** You cut the changed lines into pieces and answer the grid's questions; the command says, for each piece and for the whole, better or worse. If a result seems wrong, an answer is wrong: change it and say why.
- **Only what the change touches.** A weakness on a line the change leaves as it was is not part of the answer. If you saw one, offer harness-coach at the end, in one sentence.
- **Nothing is written.** No file in the repository, no comment on the pull request, no fix, no approval. The review file goes in a temporary folder outside the repository.
- **Say who wrote the change.** If this session wrote it, say so first: the author reads their own change kindly, and the review is worth less.

## Steps

### 1. Find the two sides
The command reads local commits only. The change is `--head` (the current branch by default) against `--base` (`origin/main` by default); it starts from where the two parted.
- The user names a pull request by its number: fetch it into a local ref (on GitHub, `git fetch origin pull/<n>/head:pr-<n>`), take its target branch as the base, and say which two commits you compare.
- The change is not committed: say that uncommitted work is not read, and ask whether to commit it or to compare two folders with `--before <dir> --after <dir>`.

Then `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" change scope <repo> --base <base> --head <head>`. It lists the harness artifacts the change touches, their changed lines numbered on each side and cut into units, and what is counted before and after. If it lists no harness artifact, say so and stop: the change is code, and a code review reads it.

### 2. Understand where it starts and where it goes
Three sentences, which go in the review file and open your answer:
- **purpose**: what the artifact is for. Read its description and its first lines, on the side before the change (after, for a new one).
- **start**: what it did or failed to do before the change, on the matter the change is about.
- **goal**: what the change tries to reach, and where you read it (`goal_source`): the pull request's title and description, the commit subjects the scope prints, a ticket. If nothing says it, ask the author in one question; do not make one up.

### 3. Cut the change into pieces and answer
`python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" place grid` gives the kinds of pieces and the closed questions. A piece is one thing of a single kind that the changed lines add, remove or move: a rule, a limit, a computation, an action, a judgement, a step, a fact. For each piece:
- `answers`: one set, which serves both sides. What the piece is does not change between before and after; where it is held does.
- `before` and `after`: where the piece is held on that side (`current`, one of the destinations of `place grid`) and the `path:line` that shows it (`evidence`). `before` is null for a piece the change adds, `after` for one it removes. A rule the text states and nothing checks is held by the text; a rule moved into a script is held by the script only if something runs that script and fails on the fault.
- A sentence that moved into code has its `after` evidence in the code: cite it. A new sentence that says "always" or "never", which a program could check, is held by the text: that is the case this review exists to name.

Every changed unit the scope lists as "for a review to cover" (those of a skill, an agent, a rule, an instruction file, a hook, a workflow, settings; not those of code) is covered by a piece, or set aside in `untouched` with its reason (a rewording, a typo, a moved paragraph), one unit per entry.

### 4. Run the review
Write the file in a temporary folder outside the repository:

```json
{"purpose": "Writes the release notes of a version",
 "start": "The skill asked the agent to give every entry its issue link; nothing looked",
 "goal": "Have the missing link stop the merge", "goal_source": "the pull request's title",
 "pieces": [{"piece": "Every entry of the release notes links its issue",
             "answers": {"nature": "rule", "incident": "yes", "checkable": "yes", "bypass_rule": "dev"},
             "before": {"current": "skill", "evidence": "skills/notes/SKILL.md:18"},
             "after": {"current": "ci_check", "evidence": ".github/workflows/notes.yml:12"}}],
 "untouched": [{"evidence": "skills/notes/SKILL.md:4", "why": "rewording of the title"}]}
```

Then `python3 "${CLAUDE_PLUGIN_ROOT}/cli/harness.py" change review <file> <repo> --base <base> --head <head>`.
- Exit code 2: invalid input; the message names the piece. An evidence must exist on its side and one per piece must sit on a changed line; a `current` that names a program needs a program cited.
- Exit code 3 with "not decided": a piece waits for an answer, or a changed unit is covered by nothing. Answer, cover it, or ask the author; do not set a unit aside to get a verdict.
- Exit code 3 with "regresses" or "mixed", and exit code 0: the review is decided.

Two answers are the author's and not facts: what it costs when a rule is not respected, and who must not be able to go around it. When another answer would change the result and nothing in the text settles it, ask before telling, in one message.

### 5. Tell the user
In the language of the conversation, in this order, in plain words (no grid id, no verdict code, no level):
1. **Where it starts and where it goes**: the three sentences, and the goal's source.
2. **The overall line**, as the command gives it: progresses, regresses, mixed, no change of place.
3. **What got worse**, first: each piece, the concept explained in one or two sentences with the author's own line, where it was held and where it is now. A rule added as a sentence that a program should hold is said as such, with where it would hold.
4. **What got better**, and what was added in its place: what the author must keep.
5. **What was set aside**, and why; **what you assumed**, one answer at a time, with what the other answer would move.
6. **What this review does not say**: whether the new text makes an agent behave better takes a run on a sample project, which the owner decides; whether the change reaches its goal is your reading, given apart; the counts of the scope (lines, description length, calls that resolve) are facts, not a verdict.

A regression is not a fault of the author: say what the harness no longer guarantees, not that the change is wrong.

### 6. Offer, then stop
Offer once, and do nothing without a yes: to put a misplaced piece right (harness-design); to read the whole artifact (harness-coach) if you saw something outside the change.

## Common pitfalls
- **Reviewing the whole skill.** The command refuses a piece with no evidence on a changed line; do not go around it by citing a nearby line.
- **Deciding the verdict yourself.** "It reads better" is not a result. Only what the command prints is the verdict; your reading comes after, named as yours.
- **Counting a move as progress without opening the code.** A sentence deleted "because the script does it" is better only if the script exists, is called, and fails on the fault.
- **Calling a deletion a cleanup.** A rule removed with nothing in its place counts as a regression, unless it no longer matters: then your answers say it is nothing to write, and it reads as dead weight removed.
- **Setting aside what is a rule.** A new bullet that says "never" is a piece, not a rewording.
- **Inventing the goal.** Without a goal the review can still say better or worse by place; it cannot say the change does what it meant to. Say which of the two you are saying.
