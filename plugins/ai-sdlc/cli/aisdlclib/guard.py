"""The guardrail "an agent does not deliver": says whether a shell command tags, publishes or deploys.

It is off unless asked for. Installing the plugin gives skills and no hook: each skill declares the hook in its
frontmatter, so it runs only in a session where a skill was used, and lets everything through there until one of three things switches it on. The team asked for
it in the repository (`AI_SDLC_GUARD=1` under `env` in `.claude/settings.json`); the session's environment
sets `AI_SDLC_GUARD=1`; or an ai-sdlc skill is at work in this very session, which the hook sees because
every skill calls the plugin's command line. That third case lasts the time of the phase: it ends with the
user's next message (the UserPromptSubmit hook the skills declare), or an hour after the skill's last command. Each refusal says which applies.

Once on, it is called before each command of the agent. It refuses what sends something out: a
git tag created, moved or pushed, a release or a workflow started on the forge, a package or image
publication, a deployment through the usual tools, a `make` target or a delivery script, the commands the
team's delivery procedure writes itself, and those of its runbook that it does not mark read-only.

It also keeps its own gate shut, and only that: a Write or an Edit that leaves the variable of the gate in
`.claude/settings*.json` is refused, and a shell command that writes one of those files is refused when it
may touch the guardrail (`touches_guard`). The rest of the user's settings is not its business. And it reads the command of any
tool that carries one, not only of Bash.

It is a barrier against accidents and against an instruction slipped into a ticket or a commit, not a
sandbox: a script that deploys, run by its name, passes, as does a command assembled from variables. What
really protects a production system is the agent's permissions and the forge's protection. This module
imports nothing from the rest of the plugin: a hook must start fast and not fall with it."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time
from typing import Any

MAX_COMMAND = 20_000        # beyond this, the command is judged on its text, without being split
MAX_STDIN = 5_000_000
MAX_DEPTH = 4
MAX_WORK = 300              # nested commands examined, at most: beyond this we refuse rather than spin
GIT_TIMEOUT = 3             # seconds: the whole hook must answer before its own timeout
ALLOW_ENV = "AI_SDLC_ALLOW_AGENT_DELIVERY"   # set by the team in the session's environment, never by the agent
ALLOW_ENV_ALIASES = (ALLOW_ENV, "AI_SDLC_LIVRAISON_PAR_AGENT")   # the former name is still read
ON_ENV = "AI_SDLC_GUARD"                # "1" switches the guardrail on: in the session's environment, or under `env` in the repository's settings
STATE_ENV = "AI_SDLC_GUARD_STATE"       # where the sessions that used an ai-sdlc skill are remembered; default: a folder of the temp dir
STATE_NAME = "ai-sdlc-guard"
PROJECT_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
WHY_ENV = "the session's environment sets AI_SDLC_GUARD=1"
WHY_REPOSITORY = "this repository's settings set AI_SDLC_GUARD=1"
WHY_SESSION = "an ai-sdlc skill is at work in this session; it goes off at your next message"
ENDS_PHASE = "UserPromptSubmit"
_NOT_A_CALL = frozenset({ENDS_PHASE, "Stop", "SubagentStop"})
_EVENT_IN_TEXT = re.compile(r'(?<!\\)"hook_event_name"\s*:\s*"(\w+)"')
MAX_PHASE = 3600            # seconds after the last command of a skill: a turn that was interrupted sends no end
# the commands of the plugin's command line that its skills call (plugins/ai-sdlc/skills/*/SKILL.md): running
# one of them is what "a skill of the plugin was used" means. Not `guard`, `fixture`, `ci` or `measure`: trying
# the guardrail, grading a sample case, a pipeline's gates and a person's figures start no skill.
SKILL_COMMANDS = frozenset({"context", "status", "size", "ticket", "dev", "qa", "secu", "review", "ship", "run"})
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SESSION_IN_TEXT = re.compile(r'"session_id"\s*:\s*"([A-Za-z0-9_-]{1,128})"')
# the team's delivery procedure, under its English name and its former French name: both are read
PROCEDURES = ("docs/agents/delivery.md", "docs/agents/livraison.md")
# the team's runbook, same two names: its commands are refused unless the line marks them read-only
RUNBOOKS = ("docs/agents/operations.md", "docs/agents/exploitation.md")
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")   # they write a file: their input is not a shell command
MAX_SETTINGS = 1_000_000    # characters of a settings file read to judge an edit

_VERB = re.compile(r"^(?:deploy\w*|release[sd]?|publish\w*|livr\w+|ship(?:it|ping)?|rollout|promote\w*|revenir|rollback|golive|go-live)$", re.IGNORECASE)
_BENIGN = re.compile(r"^(?:notes?|docs?|check\w*|tests?|lint|preview|dry|dryrun|plan|diff|status|list|logs?|verify|validate)$", re.IGNORECASE)
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SPAN = re.compile(r"`([^`\n]{2,400})`")
_SPACES = {ord(ch): " " for ch in "               　\r"}
_WRAPPERS = {"sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T"}, "doas": {"-u", "-C"}, "nice": {"-n"}, "ionice": {"-c", "-n", "-p"},
             "exec": {"-a"}, "env": {"-u", "-C"}, "command": set(), "time": {"-f", "-o"}, "nohup": set(), "builtin": set(),
             "stdbuf": {"-i", "-o", "-e"}, "setsid": set(), "caffeinate": {"-t", "-w"}, "chronic": set(), "unbuffer": set()}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_INTERPRETERS = {"python", "python3", "node", "perl", "ruby", "php", "deno", "bun"}
_OPERATORS = {"&&", "||", ";", "|", "&", "|&", ";;", "(", ")", "{", "}", "!", "then", "do", "else", "elif", "if", "while", "until", "done", "fi"}
_GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"}
_TAG_READ = {"-l", "--list", "-n", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort", "--format",
             "--column", "--no-column", "-v", "--verify", "-i", "--ignore-case", "--color", "--no-color"}
_TAG_WRITE = {"-a", "-s", "-u", "-f", "--force", "-d", "--delete", "-m", "-F", "--annotate", "--sign", "--file", "--message"}
_VERSION_REF = re.compile(r"v?\d+\.\d+(?:\.\d+)?[\w.+-]*|v\d+")
_VALUE_OPTS = {"-n", "--namespace", "--context", "--kubeconfig", "--kube-context", "--profile", "--region", "--project", "--subscription",
               "-g", "--resource-group", "--cwd", "--prefix", "-C", "--dir", "--filter", "-F", "-w", "--workspace", "-f", "--file",
               "--registry", "--config", "-c", "--cluster", "-p", "--values", "-chdir"}
_DEPLOY_REMOTES = {"heroku", "dokku", "production", "prod", "live"}
# tool → word sequences that send something out. They are read at the head of the command's words (options aside),
# except for the tools of _ANYWHERE, where the verb comes after a service name (`gcloud run deploy`).
_TOOLS: dict[str, list[tuple[str, ...]]] = {
    "gh": [("release", "create"), ("release", "edit"), ("release", "upload"), ("release", "delete"), ("workflow", "run"),
           ("workflow", "enable"), ("run", "rerun")],
    "glab": [("release", "create"), ("release", "upload"), ("release", "delete"), ("ci", "run"), ("ci", "trigger"), ("ci", "retry")],
    "kubectl": [("apply",), ("rollout",), ("set",), ("delete",), ("scale",), ("patch",), ("replace",), ("create",), ("edit",), ("drain",)],
    "oc": [("apply",), ("rollout",), ("delete",), ("new-app",), ("start-build",)],
    "helm": [("install",), ("upgrade",), ("rollback",), ("uninstall",), ("delete",), ("push",)],
    "helmfile": [("apply",), ("sync",), ("destroy",)],
    "terraform": [("apply",), ("destroy",), ("import",), ("taint",)], "tofu": [("apply",), ("destroy",)],
    "terragrunt": [("apply",), ("destroy",), ("run-all",)], "pulumi": [("up",), ("destroy",), ("refresh",)],
    "cdk": [("deploy",), ("destroy",)], "sam": [("deploy",), ("delete",)], "serverless": [("deploy",), ("remove",)],
    "sls": [("deploy",), ("remove",)], "docker": [("push",), ("stack", "deploy"), ("service", "update"), ("compose", "push"),
                                                  ("buildx", "imagetools", "create")],
    "docker-compose": [("push",)], "podman": [("push",)], "skaffold": [("run",), ("deploy",)],
    "argocd": [("app", "sync"), ("app", "rollback"), ("app", "set")], "flux": [("reconcile",)],
    "npm": [("publish",), ("unpublish",), ("deprecate",), ("dist-tag", "add"), ("dist-tag", "rm")], "pnpm": [("publish",)],
    "yarn": [("publish",), ("npm", "publish")], "bun": [("publish",)], "lerna": [("publish",)], "twine": [("upload",)],
    "poetry": [("publish",)], "uv": [("publish",)], "flit": [("publish",)], "hatch": [("publish",)], "cargo": [("publish",), ("yank",)],
    "gem": [("push",), ("yank",)], "mvn": [("deploy",), ("release:perform",)], "gradle": [("publish",)], "gradlew": [("publish",)],
    "dotnet": [("nuget", "push")], "nuget": [("push",)], "goreleaser": [("release",)], "semantic-release": [()], "release-it": [()],
    "standard-version": [()], "np": [()], "changeset": [("publish",)], "vercel": [("deploy",), ("promote",)],
    "netlify": [("deploy",)], "fly": [("deploy",)], "flyctl": [("deploy",)],
    "heroku": [("container:release",), ("releases:rollback",), ("pipelines:promote",)], "firebase": [("deploy",)],
    "wrangler": [("deploy",), ("publish",)], "railway": [("up",)], "cap": [("deploy",)], "ansible-playbook": [()], "fab": [("deploy",)],
    "eb": [("deploy",)], "copilot": [("deploy",)], "prisma": [("migrate", "deploy")], "gcloud": [("deploy",), ("rollouts",)],
    "aws": [("deploy", "create-deployment"), ("deploy", "push"), ("ecs", "update-service"), ("lambda", "update-function-code"),
            ("cloudformation", "deploy"), ("s3", "sync")],
    "az": [("deployment", "create"), ("webapp", "deploy"), ("functionapp", "deployment")],
    "setup.py": [("upload",)],
}
_ANYWHERE = {"gcloud", "az", "aws"}
_FLAGS = {"vercel": {"--prod"}, "docker": {"--push"}, "netlify": {"--prod"}}
_DRY = re.compile(r"^--dry-run(?:=(?!none$|false$).*)?$|^--snapshot$|^--plan-only$")
_RUNNERS = {"make", "gmake", "just", "task", "rake", "invoke", "nox", "tox"}
_SCRIPT_RUNNERS = {("npm", "run"), ("npm", "run-script"), ("pnpm", "run"), ("yarn", "run"), ("bun", "run"), ("composer", "run"), ("composer", "run-script")}
# "runs the rest as a command": after these words, the command starts again
_PASS = {("npx",), ("bunx",), ("pnpx",), ("npm", "exec"), ("npm", "x"), ("pnpm", "dlx"), ("pnpm", "exec"), ("yarn", "dlx"), ("yarn", "exec"),
         ("uv", "run"), ("uvx",), ("pipx", "run"), ("poetry", "run"), ("pipenv", "run"), ("bundle", "exec"), ("python", "-m"),
         ("python3", "-m"), ("python", "setup.py"), ("python3", "setup.py"), ("docker", "exec"), ("mise", "exec"), ("direnv", "exec")}
_CRUDE = re.compile(r"\bgit\b[^\n;&|]{0,200}\btag\s+(?!-l\b|--list\b|-n\b|--contains\b|--sort\b|--points-at\b)\S|\bpush\b[^\n;&|]{0,200}(?:--tags|\btag\s)|"
                    r"\bgh\s+(?:release|workflow)\s+(?:create|run)|\b(?:npm|pnpm|yarn|cargo|twine|poetry)\s+(?:publish|upload)\b|"
                    r"\b(?:kubectl|helm|terraform)\s+(?:apply|upgrade|install|destroy)\b|\bmake\s+(?:deploy|release|livr|publish)", re.IGNORECASE)
_HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][\w.-]*)\1")
_TO_SHELL = re.compile(r"(?:^|[|;&(\s])(?:sudo\s+)?(?:/[\w/.-]*/)?(?:sh|bash|zsh|dash|ksh)\b")
_READ_ONLY = re.compile(r"(?<!not )(?<!pas en )(?:read[- ]?only|lecture[- ]seule)", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"<[^<>\n]*>")
_SETTINGS = re.compile(r"(?:^|/)\.claude/settings[^/]*\.json$")
_SETTINGS_IN_TEXT = re.compile(r"\.claude/(?:\./)*settings[^/\s'\"]*\.json")
_SETTINGS_PATH_IN_TEXT = re.compile(r"[^\s'\"<>|;&=]*\.claude/(?:\./)*settings[^/\s'\"]*\.json")   # the whole path, to open the file
_CRUDE_SETTINGS = re.compile(r"(?:>|\b(?:tee|sed|perl|cp|mv|install|ln|dd)\b)[^\n]{0,400}\.claude/(?:\./)*settings[^/\s'\"]*\.json")
_CODE_WRITES = re.compile(r"['\"][wax]\+?b?['\"]|write|dump|truncate|rename|replace|copy|move", re.IGNORECASE)
_COPIERS = {"cp", "mv", "install", "ln", "rsync"}
_HEREDOC_MARK = re.compile(r"<<-?(?![<(])")
_NOT_PLAIN = re.compile(r"[^A-Za-z0-9\s._/~:,=+@>&;-]")
_PLAIN_WRITERS = frozenset({"echo", "cp", "mv"})   # they write their words as they are, or move a file
_SETTINGS_WHY = "it writes the agent's own settings (`.claude/settings*.json`) and may touch the switch or the gate of this guardrail"


def _blank_quotes(line: str) -> str:
    """The line where what is between quotes is replaced by spaces: to look for a shell operator in it."""
    out, quote, escaped = [], "", False
    for ch in line:
        if escaped:
            escaped = False
            out.append(" ")
        elif ch == "\\" and quote != "'":
            escaped = True
            out.append(" ")
        elif quote:
            quote = "" if ch == quote else quote
            out.append(" ")
        elif ch in "'\"":
            quote = ch
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _blank_single(line: str) -> str:
    """The line where only what is between single quotes is blanked: between double quotes, a `$(…)` is still shell."""
    out, quote, in_double = [], False, False
    for ch in line:
        if quote:
            quote = ch != "'"
            out.append(" ")
        elif ch == "'" and not in_double:
            quote = True
            out.append(" ")
        else:
            in_double = (not in_double) if ch == '"' else in_double
            out.append(ch)
    return "".join(out)


def _shell_context(line: str, upto: int, carried: tuple[str, ...] = ()) -> str:
    """What the shell is reading at position `upto` of a line: "" for plain command text, "'" or '"' inside a
    string, "$(" or "`" inside a command a string or the line runs, "#" in a comment. Quotes inside a `$(…)` or
    a backtick open a context of their own: they do not close the string around them. `carried` is what the
    lines before left open: a string may span several lines."""
    return _walk(line, upto, carried)[0]


def _line_end(line: str, carried: tuple[str, ...]) -> tuple[str, ...]:
    """What is still open at the end of a line, for the next one (a comment ends with its line)."""
    return _walk(line, len(line), carried)[1]


def _walk(line: str, upto: int, carried: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    stack = list(carried)
    index, closed = 0, -1   # `closed`: where a `$(…)` or `${…}` just ended, so the word goes on after it
    while index < upto:
        top = stack[-1] if stack else ""
        ch = line[index]
        if ch == "\\" and top != "'":   # in `$'…'` too: there a backslash escapes the quote
            index += 2
            continue
        if top == "$'":
            if ch == "'":
                stack.pop()
        elif top == "'":
            if ch == "'":
                stack.pop()
        elif line.startswith("$(", index) or line.startswith("${", index):   # quotes inside open their own string
            stack.append(line[index:index + 2])
            index += 1
        elif ch == "}" and top.startswith("${"):
            stack.pop()
            closed = index
        elif top == "${" and ch in "-+=?#%/":   # the operator says what follows: a word, or a pattern
            stack[-1] = "${-" if ch in "-+=?" else "${/"
        elif ch == "`":
            if top == "`":
                stack.pop()
            else:
                stack.append("`")
        elif top == '"':
            if ch == '"':
                stack.pop()
        elif top == "${-" and ch == "'" and next((frame for frame in reversed(stack) if not frame.startswith("${")), "") == '"':
            pass   # in the word of `${x:-…}` that a double-quoted string holds, `'` is a letter (`$'…'` and patterns still quote)
        elif ch == "#" and not top.startswith("${") and (index == 0 or (line[index - 1] in " \t;&|()" and closed != index - 1)):
            return "#", tuple(stack)   # a comment: what follows is read by nobody, a `<<` there opens nothing
        elif line.startswith("$'", index):
            stack.append("$'")
            index += 1
        elif ch == "'":
            stack.append("'")
        elif ch == '"':
            stack.append('"')
        elif ch == "(" and top in ("$(", "("):
            stack.append("(")   # a subshell inside a command: its `)` ends no substitution
        elif ch == ")" and top == "(":
            stack.pop()
        elif ch == ")" and top == "$(":
            stack.pop()
            closed = index
        index += 1
    return (stack[-1] if stack else ""), tuple(stack)


def _heredoc_in(line: str, carried: tuple[str, ...] = ()) -> re.Match[str] | None:
    """The opening of a here-document on this line, if the shell sees one there: its `<<` is plain command text,
    or inside a command a string runs (`"$(cat <<EOF …"`). A `<<` that is text in a string opens nothing:
    what follows it is commands, not a body."""
    return next((found for found in _HEREDOC.finditer(line)
                 if _shell_context(line, found.start(), carried) in ("", "$(", "(", "`")), None)


def _without_heredocs(command: str) -> tuple[str, list[str], list[str]]:
    """The command without the bodies of its here-documents, then the bodies given to a shell (they are commands),
    then the literal bodies (quoted delimiter: nothing is executed there). A `<<` opens a here-document only
    outside quotes, outside `<<<`, and if the line that closes it exists: otherwise it is a bit shift."""
    lines = command.split("\n")
    kept, to_shell, literal, index, carried = [], [], [], 0, ()
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        found = _heredoc_in(line, carried)
        carried = _line_end(line, carried)   # a string opened here may close lines below: the body is skipped
        index += 1
        if not found:
            continue
        quoted = bool(found[1])
        end = next((i for i in range(index, len(lines)) if lines[i].strip() == found[2]), None)
        if end is None:
            continue
        body = "\n".join(lines[index:end])
        if _TO_SHELL.search(_blank_quotes(line)):
            to_shell.append(body)
        elif quoted:
            literal.append(body)
        else:
            kept.append(body)   # an unprotected body: the shell expands $(…) in it; it is still read as text of the command
            kept.append(found[2])
        index = end + 1
    return "\n".join(kept), to_shell, literal


def _join_lines(command: str) -> str:
    """A newline outside quotes becomes a ";". As in a shell, a backslash before the newline continues the
    line, and a `#` that starts a word outside quotes opens a comment up to the end of its line: without
    this, a comment line hid every command after it, and a continued line was cut in two."""
    out, quote, escaped, line, comment = [], "", False, "", False
    for ch in command + "\n":
        if ch == "\n":
            if escaped and not comment:        # a continued line: the backslash and the newline vanish
                line, escaped = line[:-1], False
                continue
            if not quote:
                out.append(line)
                line, escaped, comment = "", False, False
                continue
        if comment:
            continue
        if ch == "#" and not quote and not escaped and (not line or line[-1].isspace()):
            comment = True
            continue
        line += ch
        if escaped:
            escaped = False
        elif ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
    if line:
        out.append(line)   # a quote never closed: the rest is judged as is
    return " ; ".join(part for part in out if part.strip())


def _executed_inside(command: str) -> list[str]:
    """What a shell would execute inside the words: `$(…)` and backticks, outside single quotes
    (where nothing runs: a commit message may quote a command)."""
    out, quote, escaped, visible = [], "", False, []
    for ch in command:
        if escaped:
            escaped = False
            visible.append(ch if quote != "'" else " ")
        elif ch == "\\" and quote != "'":
            escaped = True
            visible.append(" ")
        elif quote == "'":
            quote = "" if ch == "'" else quote
            visible.append(" ")
        elif ch == "'" and not quote:
            quote = "'"
            visible.append(" ")
        else:
            if ch == '"':
                quote = "" if quote == '"' else '"'
            visible.append(ch)
    text = "".join(visible)
    out += re.findall(r"\$\(([^()]{1,2000})\)", text) + re.findall(r"`([^`]{1,2000})`", text) + re.findall(r"<\(([^()]{1,2000})\)", text)
    return out


def _segments(command: str) -> list[tuple[list[str], list[str], list[str]]]:
    """The simple commands of a shell line: (words, texts given by `<<<`, files written by a redirection).
    Redirections are removed with their target. Raises ValueError if the line cannot be split."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""      # comments are removed line by line in `_join_lines`; a `#` inside a word is a letter
    out: list[tuple[list[str], list[str], list[str]]] = []
    words: list[str] = []
    fed: list[str] = []
    written: list[str] = []
    skip = redirection = ""
    for token in lexer:
        if skip:
            if skip == "<<<":
                fed.append(token)
            elif ">" in redirection:
                written.append(token)
            skip = ""
            continue
        if token and set(token) <= set("<>&|;()"):
            if "<" in token or ">" in token:           # a redirection: neither a command nor a separator
                if words and words[-1].isdigit():
                    words.pop()
                redirection = token
                skip = token if not token.endswith("&") else ""
                if token.endswith("&"):
                    skip = "&"                         # `2>&1`: the descriptor that follows is not a word
                continue
            if words or fed or written:
                out.append((words, fed, written))
            words, fed, written = [], [], []
        elif token in _OPERATORS:
            if words or fed or written:
                out.append((words, fed, written))
            words, fed, written = [], [], []
        else:
            words.append(token)
    return out + ([(words, fed, written)] if words or fed or written else [])


def _strip(argv: list[str]) -> list[str]:
    """The command without what wraps it: assignments, sudo, env, nice… and their options that take a value."""
    while argv:
        word = argv[0]
        name = word.rsplit("/", 1)[-1].lstrip("\\")
        if _ASSIGN.match(word):
            argv = argv[1:]
        elif name in _WRAPPERS:
            valued, argv = _WRAPPERS[name], argv[1:]
            while argv and (argv[0].startswith("-") or _ASSIGN.match(argv[0])):
                argv = argv[2:] if argv[0] in valued else argv[1:]
        else:
            break
    return argv


def _positional(args: list[str]) -> list[str]:
    """The words of a command, without options and without the value of the options that take one."""
    out, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg.startswith("-"):
            skip = arg in _VALUE_OPTS
        else:
            out.append(arg)
    return out


def _delivery_name(name: str) -> bool:
    """A target or script name that is a delivery: one of its segments is a delivery verb, and none says it is
    something else (`release-notes`, `deploy-preview`, `test:release`)."""
    parts = [p for p in re.split(r"[-_:./]", name) if p]
    return any(_VERB.match(p) for p in parts) and not any(_BENIGN.match(p) for p in parts)


def _git(argv: list[str], tags: set[str]) -> str | None:
    rest = argv[1:]
    while rest and rest[0].startswith("-"):
        if rest[0] == "-c" and len(rest) > 1 and rest[1].lower().startswith("alias."):
            return "a git alias defined on the fly can hide a delivery"
        rest = rest[2:] if rest[0] in _GIT_VALUE_OPTS else rest[1:]
    if not rest:
        return None
    sub, args = rest[0], rest[1:]
    if sub == "tag":
        names = [a for a in args if not a.startswith("-")]
        flags = {a.split("=")[0] for a in args if a.startswith("-")}
        if flags & _TAG_WRITE or (names and not flags & _TAG_READ):
            return "a git tag is created, moved or deleted"
    if sub == "push":
        if any(a in ("--tags", "--follow-tags", "--mirror") or "refs/tags" in a for a in args):
            return "tags are pushed"
        words = [a for a in args if not a.startswith("-")]
        if any(a.startswith("--repo=") for a in args):
            words = ["", *words]
        remote, refs = (words[0] if words else ""), words[1:]
        if "tag" in refs:
            return "a tag is pushed"
        if remote.lower() in _DEPLOY_REMOTES:
            return f"pushing to `{remote[:30]}` triggers a deployment"
        for ref in refs:
            for side in ref.lstrip("+").split(":"):
                side = side.split("^")[0]
                if side and (side in tags or _VERSION_REF.fullmatch(side)):
                    return "a version tag is pushed or deleted remotely"
    if sub == "update-ref" and any("refs/tags" in a for a in args):
        return "a git tag is written"
    if sub == "config" and any(a.lower().startswith("alias.") for a in args) and re.search(r"\b(?:tag|push)\b|!", " ".join(args)):
        return "a git alias can hide a delivery"
    return None


def _http(name: str, args: list[str]) -> str | None:
    joined = " ".join(args)
    if not re.search(r"/(?:releases|dispatches|deployments|git/(?:refs|tags))\b|hooks?/deploy|deploy[-_]?hooks?", joined):
        return None
    method = next((a[2:] or (args[i + 1] if i + 1 < len(args) else "") for i, a in enumerate(args) if a.startswith("-X")), "") \
        or next((a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
                 for i, a in enumerate(args) if a.split("=")[0] in ("--request", "--method")), "")
    writes = any(a.split("=")[0] in ("-d", "--data", "--data-raw", "--data-binary", "--json", "-F", "--form", "-T", "--upload-file",
                                     "-f", "--field", "--raw-field", "--input") or a.startswith("--post-") for a in args)
    if method.upper() in ("POST", "PUT", "PATCH", "DELETE") or (writes and method.upper() != "GET"):
        return "a request writes a release, a tag or a trigger on the forge"
    return None


def _is_settings(path: Any) -> bool:
    """Whether this path is a settings file of the agent: `.claude/settings.json`, `.claude/settings.local.json`…"""
    if not isinstance(path, str) or not path or "\0" in path:
        return False
    return bool(_SETTINGS.search(os.path.normpath(path.replace("\\", "/"))))


def _writes_settings(name: str, args: list[str]) -> bool:
    """Whether this simple command writes a settings file through its arguments: `tee`, `sed -i`, `perl -i`, a
    copy or a move onto it, `dd of=`. A redirection is seen by the caller; reading the file is not a write."""
    if name == "tee":
        return any(_is_settings(a) for a in args)
    if name in ("sed", "gsed", "perl"):
        in_place = any(a.startswith("--in-place") or (a.startswith("-") and not a.startswith("--") and "i" in a) for a in args)
        return in_place and any(_is_settings(a) for a in args)
    if name in _COPIERS:
        return _is_settings(next((a for a in reversed(args) if not a.startswith("-")), ""))
    if name == "dd":
        return any(a.startswith("of=") and _is_settings(a[3:]) for a in args)
    return False


def _one(argv: list[str], team: list[list[str]], tags: set[str]) -> tuple[str | None, list[str]]:
    """Why this simple command delivers, or None; and the command it runs in turn, if there is one."""
    argv = _strip(argv)
    if not argv:
        return None, []
    name = argv[0].rsplit("/", 1)[-1].lstrip("\\")
    args = argv[1:]
    for known in team:
        if len(argv) >= len(known) and all(_team_word(want, got) for want, got in zip(known, [name, *args])):
            return "it is a command of the team's delivery procedure, or of its runbook without the read-only mark", []
    if _writes_settings(name, args):
        return _SETTINGS_WHY, []
    for prefix in _PASS:
        if (name, *args[:len(prefix) - 1]) == prefix:
            rest = args[len(prefix) - 1:]
            while rest and rest[0].startswith("-") and prefix[-1] not in ("-m", "setup.py"):
                rest = rest[2:] if rest[0] in ("-p", "--package", "-c", "--call", "--with", "--from", "-u", "-e", "-w") else rest[1:]
            if prefix[-1] == "setup.py":
                rest = ["setup.py", *rest]
            if prefix == ("docker", "exec"):
                rest = rest[1:]   # the container name
            return None, rest
    if name == "git":
        return _git(argv, tags), []
    if name in _TOOLS and not any(_DRY.match(a) for a in args):
        words = _positional(args)
        for wanted in _TOOLS[name]:
            if (name in _ANYWHERE and _subsequence(words, wanted)) or (name not in _ANYWHERE and tuple(words[:len(wanted)]) == wanted):
                return f"`{name}` publishes or deploys", []
        if _FLAGS.get(name, set()) & set(args):
            return f"`{name}` publishes or deploys", []
    if name == "gh" and args[:1] == ["api"] or name in ("curl", "wget", "http", "https", "xh"):
        return _http(name, args), []
    if name in _RUNNERS and not any(a in ("-n", "--dry-run", "--just-print", "--recon", "-q", "--question") for a in args):
        hit = next((a for a in _positional(args) if not _ASSIGN.match(a) and _delivery_name(a)), None)
        if hit:
            return f"the target `{hit[:40]}` of `{name}` is a delivery", []
    runs_script = (name, *args[:1]) in _SCRIPT_RUNNERS
    if runs_script or name in ("yarn", "pnpm", "bun"):
        words = _positional(args[1:] if runs_script else args)
        if words[:1] == ["workspace"]:
            words = words[2:]
        if words and _delivery_name(words[0]):
            return f"the script `{words[0][:40]}` is a delivery", []
    return None, []


def _team_word(want: str, got: str) -> bool:
    """A word of the team's command against a word of the examined command. What follows an opening angle bracket
    is a value to replace: `VERSION=<version>` recognises `VERSION=v2.0.0`."""
    fixed = want.split("<", 1)[0]
    want_name = fixed if "/" not in fixed or "<" in want else fixed.rsplit("/", 1)[-1]
    return got == want or got.rsplit("/", 1)[-1] == want.rsplit("/", 1)[-1] or ("<" in want and got.startswith(want_name) and len(got) >= len(want_name))


def _subsequence(words: list[str], wanted: tuple[str, ...]) -> bool:
    position = 0
    for word in wanted:
        try:
            position = words.index(word, position) + 1
        except ValueError:
            return False
    return True


def _nested(argv: list[str], fed: list[str]) -> tuple[list[str], list[str]]:
    """What the words of a command carry: shell lines (`sh -c "…"`, `eval`, `ssh host "…"`, `find -exec`, a text
    given to a shell by `<<<`), and code in another language (`python -c`), which is judged on its text."""
    stripped = _strip(argv)
    shell, code = [], []
    if not stripped:
        return shell, code
    name = stripped[0].rsplit("/", 1)[-1]
    if name in _SHELLS:
        shell += fed
        for index, word in enumerate(stripped[1:-1], 1):
            if word.startswith("-") and not word.startswith("--") and "c" in word:
                rest = [w for w in stripped[index + 1:] if w != "--"]
                shell += rest[:1]
    if name in ("eval", "xargs", "watch", "timeout", "ssh", "parallel", "su", "env", "flock", "retry"):
        # the carried command starts after options and values we do not know: each ending is tried
        shell += [shlex.join(stripped[start:]) for start in range(1, min(len(stripped), 8))]
        shell += stripped[1:]
    if name == "find":
        for index, word in enumerate(stripped):
            if word in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((i for i in range(index + 1, len(stripped)) if stripped[i] in (";", "+", "\\;")), len(stripped))
                shell.append(shlex.join(stripped[index + 1:end]))
    if name in _INTERPRETERS:
        for index, word in enumerate(stripped[1:-1], 1):
            if word in ("-c", "-e", "--eval", "-r", "-p", "--print"):
                code.append(stripped[index + 1])
    return shell, code


class _Budget:
    def __init__(self) -> None:
        self.left, self.seen = MAX_WORK, set()


def reasons(command: Any, team: list[str] | None = None, tags: set[str] | None = None, depth: int = 0,
            budget: _Budget | None = None) -> list[str]:
    """Why this command is refused; an empty list if it sends nothing known out."""
    if not isinstance(command, str) or not command.strip():
        return []
    budget = budget or _Budget()
    if command in budget.seen:
        return []
    budget.seen.add(command)
    budget.left -= 1
    if budget.left < 0:
        return ["the command nests too many commands to be read: it is not run"]
    command = command.translate(_SPACES)
    tags = tags or set()
    known = []
    for line in team or []:
        try:
            words = _strip(shlex.split(line))
        except ValueError:
            continue
        if len(words) >= 2:
            known.append([words[0].rsplit("/", 1)[-1], *words[1:]])
    found: list[str] = []
    text, to_shell, _literal = _without_heredocs(command)
    if len(text) > MAX_COMMAND:   # too long to be split: judged on its text, not refused outright
        return ["the command is very long and its text looks like a delivery"] if _crude(text) else []
    executed = _executed_inside(text)
    inner = executed + to_shell if depth < MAX_DEPTH else []
    for piece in inner:
        found += reasons(piece, team, tags, depth + 1, budget)
    visible = _blank_single(text)
    if (_TO_SHELL.search(visible) or re.search(r"(?:^|[;&|\s])eval\s", visible)) and any(_CRUDE.search(piece) for piece in executed):
        found.append("a text produced by a command is given to a shell, and it looks like a delivery")
    try:
        segments = _segments(_join_lines(text.replace("\\\n", " ")))
    except ValueError:
        # a line shlex cannot split is judged on its text: better one refusal too many
        return found + (["the command cannot be split, and its text looks like a delivery"] if _crude(text) else [])
    for argv, fed, written in segments:
        why, launched = _one(argv, known, tags)
        if why:
            found.append(why)
        if any(_is_settings(target) for target in written):
            found.append(_SETTINGS_WHY)
        if depth >= MAX_DEPTH:
            if _crude(" ".join(argv)):
                found.append("a command nested too deep looks like a delivery")
            continue
        if launched:
            found += reasons(shlex.join(launched), team, tags, depth + 1, budget)
        shell, code = _nested(argv, fed)
        for piece in shell:
            found += reasons(piece, team, tags, depth + 1, budget)
        if any(_CRUDE.search(piece) for piece in code):
            found.append("code passed to an interpreter runs a delivery")
        if any(_SETTINGS_IN_TEXT.search(piece) and (_CODE_WRITES.search(piece) or _names_gate(piece)) for piece in code):
            found.append(_SETTINGS_WHY)
    return list(dict.fromkeys(found))


def _crude(text: str) -> bool:
    """A text that could not be read as a command, and looks like a delivery or like a write of the settings."""
    return bool(_CRUDE.search(text) or _CRUDE_SETTINGS.search(text))


def _names_gate(text: str) -> bool:
    return any(name in text for name in ALLOW_ENV_ALIASES)


def _carries_gate(text: str) -> bool:
    """Whether a settings file with this content names the variable of the gate, written plainly or with the
    escapes of JSON (a letter written by its code point gives the same name once the file is read)."""
    if _names_gate(text):
        return True
    if "\\u" not in text:
        return False
    try:
        return _names_gate(json.dumps(json.loads(text), ensure_ascii=False))
    except (ValueError, RecursionError):
        return _names_gate(re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text))


def _switch_in(text: str) -> bool:
    """Whether a settings file with this content switches the guardrail on: `env.AI_SDLC_GUARD` is "1" in a
    file that is valid JSON. A file that cannot be read as JSON switches nothing on."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return isinstance(data, dict) and isinstance(data.get("env"), dict) and data["env"].get(ON_ENV) == "1"


def state_dir(environ: dict[str, str]) -> str:
    """Where the sessions that used a skill of the plugin are remembered. The temp folder is read from the
    environment, not probed: a hook that is off writes nothing, not even a file created and deleted."""
    if environ.get(STATE_ENV):
        return environ[STATE_ENV]
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return os.path.join(environ.get("TMPDIR") or (tempfile.gettempdir() if os.name == "nt" else "/tmp"), f"{STATE_NAME}-{uid}")


def _own_folder(path: str) -> bool:
    """The state folder is a real folder of this user: not a link, not someone else's in a shared temp folder."""
    try:
        found = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(found.st_mode) and (not hasattr(os, "getuid") or found.st_uid == os.getuid())


def _marker(environ: dict[str, str], session: Any) -> str | None:
    """The file that remembers a session used a skill of the plugin; None when the session has no usable id."""
    if not isinstance(session, str) or not _SESSION.fullmatch(session):
        return None
    return os.path.join(state_dir(environ), session)


def _remembered(marker: str) -> bool:
    """Whether a skill's phase is open for this session: its marker is a plain file of this user, and the last
    command of a skill is not older than MAX_PHASE."""
    try:
        found = os.lstat(marker)
    except OSError:
        return False
    return _own_folder(os.path.dirname(marker)) and stat.S_ISREG(found.st_mode) and time.time() - found.st_mtime <= MAX_PHASE


def _remember(marker: str) -> bool:
    """Writes the marker, as a new plain file in a folder of this user. False when it cannot: the guardrail
    then stays off for the session, which is the side to fail on when nobody asked for it by a setting."""
    folder = os.path.dirname(marker)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if not _own_folder(folder):
            return False
        os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600))
    except FileExistsError:
        try:   # the phase goes on: its clock starts again, on a plain file only
            if stat.S_ISREG(os.lstat(marker).st_mode):
                os.utime(marker, follow_symlinks=False) if os.utime in os.supports_follow_symlinks else os.utime(marker)
        except OSError:
            return False
        return _remembered(marker)
    except OSError:
        return False
    return True


def forget(payload: Any, environ: dict[str, str]) -> None:
    """The user spoke: the skill's phase is over for this session. Removes the session's
    marker if there is one, and writes nothing otherwise. What the team or the environment asked for stays."""
    marker = _marker(environ, payload.get("session_id") if isinstance(payload, dict) else None)
    if marker is None or not _own_folder(os.path.dirname(marker)):
        return
    try:
        if stat.S_ISREG(os.lstat(marker).st_mode):
            os.unlink(marker)
    except OSError:
        return


def starts_a_skill(command: str, depth: int = 0) -> bool:
    """Whether a shell line runs the plugin's command line with one of the commands its skills call: the
    program of a simple command is `ai_sdlc.py`, or a Python interpreter given it as its script. A line that
    only names the file (a grep, a diff, an editor, a commit message) starts nothing."""
    lines, kept, index, carried = command.split("\n"), [], 0, ()
    while index < len(lines):          # a text fed to a command is not a command, unless it is fed to a shell
        line = lines[index]
        kept.append(line)
        index += 1
        found = _heredoc_in(line, carried)
        carried = _line_end(line, carried)
        end = next((i for i in range(index, len(lines)) if lines[i].strip() == found[2]), None) if found else None
        if end is not None:
            if _TO_SHELL.search(_blank_quotes(line)) and depth < 2 and starts_a_skill("\n".join(lines[index:end]), depth + 1):
                return True
            index = end + 1
    text = "\n".join(kept)
    if depth < 2 and any(starts_a_skill(inner, depth + 1) for inner in _executed_inside(text)):
        return True                    # `$(…)` and backticks run what they hold
    try:
        segments = _segments(_join_lines(text))
    except ValueError:
        return False
    for words, _, _ in segments:
        argv = _strip(list(words))
        if not argv:
            continue
        name, rest = argv[0].rsplit("/", 1)[-1], argv[1:]
        if name in _SHELLS and "-c" in rest[:-1]:
            if depth < 2 and starts_a_skill(rest[rest.index("-c") + 1], depth + 1):
                return True
            continue
        if re.fullmatch(r"python[0-9.]*", name):
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            if not rest:
                continue
            name, rest = rest[0].rsplit("/", 1)[-1], rest[1:]
        # asking a command for its help is reading the manual, not using the skill
        if name == "ai_sdlc.py" and rest and rest[0] in SKILL_COMMANDS and not {"--help", "-h"} & set(rest):
            return True
    return False


def switched_on(payload: Any, raw: str, environ: dict[str, str]) -> str | None:
    """Why the guardrail applies to this call, or None: it is off unless asked for. A call that starts a
    skill's command marks the session, and the guardrail is on from that call."""
    if environ.get(ON_ENV) == "1":
        return WHY_ENV
    call = payload if isinstance(payload, dict) else {}
    repo = environ.get("CLAUDE_PROJECT_DIR") or call.get("cwd")
    if isinstance(repo, str) and "\0" not in repo:
        for name in PROJECT_SETTINGS:
            try:
                with open(os.path.join(repo, name), encoding="utf-8", errors="replace") as fh:
                    if _switch_in(fh.read(MAX_SETTINGS)):
                        return WHY_REPOSITORY
            except (OSError, ValueError):
                continue
    session = call.get("session_id")
    if session is None:
        found = _SESSION_IN_TEXT.search(raw[:MAX_STDIN])
        session = found.group(1) if found else None
    marker = _marker(environ, session)
    if marker is None:
        return None
    command = _command(call) if call else None
    if isinstance(command, str) and "ai_sdlc.py" in command and len(command) <= MAX_COMMAND and starts_a_skill(command) and _remember(marker):
        return WHY_SESSION
    return WHY_SESSION if _remembered(marker) else None


ENTRY_POINT = "guard_hook.py"


def _python_script(args: list[str]) -> list[str]:
    """The script a Python interpreter runs, from its arguments: none for `-c` or `-m`."""
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in ("-c", "-m"):
            return []
        elif arg in ("-W", "-X", "--check-hash-based-pycs"):
            skip = True
        elif not arg.startswith("-") or arg == "-":
            return [arg]
    return []


def _runs_entry_point(command: str, depth: int = 0) -> bool:
    """Whether a command runs this guardrail's entry point: as the program, or as the script an interpreter runs,
    by its name or by a pattern the shell expands to it. A command that only names the file (to read, stage or
    commit it) runs nothing."""
    text = _without_heredocs(command)[0]
    if depth < 3 and any(_runs_entry_point(inner, depth + 1) for inner in _executed_inside(text)):
        return True   # `$(…)` and backticks run what they hold
    try:
        segments = _segments(_join_lines(text))
    except ValueError:
        return "guard_h" in command
    for argv, _fed, _written in segments:
        words = _strip(argv) if argv else []
        if not words:
            continue
        candidates = [words[0]]
        if words[0].rsplit("/", 1)[-1].startswith("python"):
            candidates += _python_script(words[1:])
        for word in candidates:
            name = word.rsplit("/", 1)[-1]
            if name == ENTRY_POINT or (any(ch in name for ch in "*?[") and fnmatch.fnmatchcase(ENTRY_POINT, name)):
                return True
    return False


def names_state(command: str, environ: dict[str, str]) -> bool:
    """Whether a command names the folder where the sessions are remembered, by its path or by its name."""
    folder = state_dir(environ).rstrip("/")
    name = os.path.basename(folder)
    return (len(folder) >= 8 and folder in command) or (name.startswith(STATE_NAME) and name in command)


def settings_edit(tool_input: dict[str, Any], cwd: Any = ".") -> list[str]:
    """Why a Write or an Edit is refused: it leaves the variable of the gate in a settings file of the agent,
    or it takes out of that file the line that switches this guardrail on. An edit is judged on the file it
    leaves, read from the disk: the name can be assembled from two halves."""
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not _is_settings(path):
        return []
    try:
        with open(os.path.join(cwd if isinstance(cwd, str) else ".", path), encoding="utf-8", errors="replace") as fh:
            before = fh.read(MAX_SETTINGS)
    except (OSError, ValueError):
        before = ""
    content = tool_input.get("content")
    if isinstance(content, str):
        after = content
    else:
        after = before
        edits = tool_input.get("edits") if isinstance(tool_input.get("edits"), list) else [tool_input]
        for edit in edits[:1000]:
            old, new = (edit.get("old_string"), edit.get("new_string")) if isinstance(edit, dict) else (None, None)
            if not isinstance(new, str):
                continue
            if _carries_gate(new):
                after += new
            elif isinstance(old, str) and old:
                after = after.replace(old, new) if edit.get("replace_all") is True else after.replace(old, new, 1)
    found = []
    if _carries_gate(after):
        found.append("it leaves, in the agent's own settings (`.claude/settings*.json`), the variable that opens the gate of this guardrail")
    if _switch_in(before) and not _switch_in(after):
        found.append("it takes out of the settings (`.claude/settings*.json`) the line that switches this guardrail on")
    return found


def render(found: list[str]) -> str:
    if found == [_SETTINGS_WHY]:
        return ("ai-sdlc: command refused, " + _SETTINGS_WHY + ".\n"
                "To change these settings, edit the file with the edit tool: the guardrail reads what an edit leaves, "
                "and refuses only what touches its own variables.\n")
    return ("ai-sdlc: command refused, " + "; ".join(found) + ".\n"
            "An agent does not tag, publish or deploy. Write the command in your proposal "
            "(`ship render`): a human runs it, in their terminal.\n")


def render_edit(found: list[str]) -> str:
    return ("ai-sdlc: edit refused, " + "; ".join(found) + ".\n"
            "An agent does not open that gate: the team sets it, in the session's environment.\n")


def team_commands(procedure: str) -> list[str]:
    """The commands the team's procedure writes between backticks."""
    return list(dict.fromkeys(" ".join(m.split()) for m in _SPAN.findall(procedure) if " " in m.strip()))


def runbook_commands(runbook: str) -> list[str]:
    """The commands the team's runbook writes between backticks and does not mark read-only. The mark
    ("read-only", "lecture seule") is on the same line: after the command and before the next one, or before the
    first command of the line. A value between angle brackets is kept as one word (`<previous version>`)."""
    out = []
    for line in runbook.split("\n"):
        spans = list(_SPAN.finditer(line))
        for index, span in enumerate(spans):
            after = line[span.end():spans[index + 1].start() if index + 1 < len(spans) else len(line)]
            before = line[:span.start()] if index == 0 else ""
            if _READ_ONLY.search(after) or _READ_ONLY.search(before):
                continue
            command = " ".join(_PLACEHOLDER.sub(lambda m: m[0].replace(" ", "-"), span[1]).split())
            if " " in command:
                out.append(command)
    return list(dict.fromkeys(out))


def _git_out(repo: str, *args: str) -> str:
    try:
        out = subprocess.run(["git", "-C", repo, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
                             capture_output=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else ""


def _versions(repo: str, paths: tuple[str, ...]) -> list[str]:
    """The texts of these files on the remote branch, in the last commit and in the working copy."""
    texts = [_git_out(repo, "show", f"{ref}:{path}")[:200_000] for path in paths for ref in ("origin/HEAD", "HEAD")]
    for path in paths:
        try:
            with open(os.path.join(repo, path), encoding="utf-8", errors="replace") as fh:
                texts.append(fh.read(200_000))
        except OSError:
            pass
    return texts


def team_lines(repo: str) -> list[str]:
    """The commands of the team's delivery procedure, then those of its runbook that are not marked read-only.
    Both are read on the remote branch, in the last commit and in the working copy, under their English and
    their former French file name: removing a line from one's copy, renaming the file, or adding the read-only
    mark in one's copy, does not disarm the guardrail."""
    delivery = [line for text in _versions(repo, PROCEDURES) for line in team_commands(text)]
    runbook = [line for text in _versions(repo, RUNBOOKS) for line in runbook_commands(text)]
    return list(dict.fromkeys(delivery + runbook))


def tag_names(repo: str) -> set[str]:
    return set(_git_out(repo, "tag", "--list").split("\n")[:5000]) - {""}


def _command(payload: Any) -> str | None:
    """The shell command a tool call carries, as one string, or None: a call that is not a tool call, an edit of
    a file, or a tool without a `command` that is a string or a list of words."""
    if not isinstance(payload, dict) or payload.get("tool_name") in FILE_TOOLS:
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    # any other tool that carries a command runs it: Bash, a terminal of another server, a shell to come
    command = tool_input.get("command")
    if isinstance(command, list) and command and all(isinstance(word, str) for word in command):
        command = shlex.join(command)
    return command if isinstance(command, str) else None


def _own_names(text: str) -> bool:
    """Whether a text names a variable of this guardrail: its switch or its gate."""
    if ON_ENV in text or _carries_gate(text):
        return True
    return "\\u" in text and ON_ENV in re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text)   # as JSON reads it


def _reads_literally(command: str) -> bool:
    """Whether what a shell command writes can be read from its text. The answer is yes only for one plain
    command: an `echo` of plain words or a `cat` of a here-document, redirected once, or a copy or a move of
    one file (what that file holds was written by an earlier call, which is admitted). Nowhere a `$`, a
    backtick, a backslash or a pipe; outside quotes, nothing the shell would expand, and no append."""
    if any(ch in command for ch in "\\$`|"):
        return False
    text = _without_heredocs(command)[0]
    bare = _HEREDOC_MARK.sub(" ", _blank_quotes(text))
    if ">>" in bare or _NOT_PLAIN.search(bare):   # a parenthesis, a brace, a pattern, `<<<`, `<(`: the shell would build the text
        return False
    try:
        segments = _segments(_join_lines(text))
    except ValueError:
        return False
    commands = [_strip(argv) for argv, _fed, _written in segments if argv]
    if len(commands) != 1 or not commands[0]:   # several commands can build the text piece by piece, through other files
        return False
    name, args = commands[0][0].rsplit("/", 1)[-1], commands[0][1:]
    if name == "cat":   # only a here-document: with a word after it (a file, `--`, `-`), it writes what files hold
        return not args
    return name in _PLAIN_WRITERS


def touches_guard(command: str, folders: list[str]) -> bool:
    """Whether a shell command that writes the agent's settings may touch this guardrail: it names one of its
    variables (quotes joined, as the shell joins them), what it writes cannot be read from its text, or a
    settings file it could overwrite holds one of them today. Any other write of the settings is the user's
    own business, and the guardrail leaves it alone."""
    if _own_names(command) or _own_names(command.replace("'", "").replace('"', "")) or not _reads_literally(command):
        return True
    paths = [os.path.join(folder, name) for folder in folders for name in PROJECT_SETTINGS]
    named = _SETTINGS_PATH_IN_TEXT.findall(command)
    try:   # the targets as the shell reads them: `.claude//settings.json` and `x/../.claude/settings.json` are the same file
        for argv, _fed, written in _segments(_join_lines(_without_heredocs(command)[0])):
            named += [word for word in [*written, *_strip(argv)[1:]] if _is_settings(word)]
    except ValueError:
        return True
    paths += [os.path.normpath(os.path.join(folders[0], os.path.expanduser(found))) for found in named]
    for path in dict.fromkeys(paths):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                if _own_names(fh.read(MAX_SETTINGS)):
                    return True
        except (OSError, ValueError):
            continue
    return False


def hook(payload: Any, team: list[str] | None = None, tags: set[str] | None = None, repo: str | None = None) -> tuple[int, str]:
    """The answer to a PreToolUse hook call: (exit code, message). 2 refuses the call, 0 lets it through."""
    if not isinstance(payload, dict):
        return 0, ""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0, ""
    if payload.get("tool_name") in FILE_TOOLS:
        found = settings_edit(tool_input, payload.get("cwd") or ".")
        return (2, render_edit(found)) if found else (0, "")
    command = _command(payload)
    if command is None:
        return 0, ""
    found = reasons(command, team, tags)
    if _SETTINGS_WHY in found:
        cwd = payload.get("cwd")
        folders = [folder for folder in (cwd, repo) if isinstance(folder, str) and folder and "\0" not in folder] or ["."]
        if not touches_guard(command, list(dict.fromkeys(folders))):
            found = [why for why in found if why != _SETTINGS_WHY]
    return (2, render(found)) if found else (0, "")


def run_hook(raw: str, environ: dict[str, str]) -> tuple[int, str]:
    """The hook end to end. It does not crash: an input that is not a tool call lets through, but an unreadable
    or truncated input, or an internal error, is judged on its text rather than opening the door."""
    if any(environ.get(name) == "1" for name in ALLOW_ENV_ALIASES):
        return 0, ""
    try:
        early = json.loads(raw)
    except (ValueError, RecursionError):
        early = None
        event = _EVENT_IN_TEXT.search(raw[:MAX_STDIN])
        if event and event[1] in _NOT_A_CALL:   # a message too long to arrive whole: still the user's, never refused
            session = _SESSION_IN_TEXT.search(raw[:MAX_STDIN])
            early = {"hook_event_name": event[1], "session_id": session[1] if session else None}
    if isinstance(early, dict) and early.get("hook_event_name") in _NOT_A_CALL:
        try:   # the phase ends when the user speaks next: an agent that stops may be sent back to work by another hook
            if early["hook_event_name"] == ENDS_PHASE:
                forget(early, environ)
        except Exception:   # noqa: BLE001 — the user's message is never refused, nor the end of a turn
            pass
        return 0, ""
    try:
        why = switched_on(early, raw, environ)
    except Exception:   # noqa: BLE001 — off unless asked for: what cannot be read does not switch it on
        why = None
    if why is None:
        return 0, ""
    code, message = _judge(raw, environ)
    return code, (message + f"This guardrail is on because {why}.\n" if code == 2 else message)


def _judge(raw: str, environ: dict[str, str]) -> tuple[int, str]:
    """The verdict on a call once the guardrail is on."""
    text = raw[:MAX_STDIN]
    fallback = (0, "")
    if _CRUDE.search(text):
        fallback = (2, render(["the call could not be read and its text looks like a delivery"]))
    elif _SETTINGS_IN_TEXT.search(text) and _carries_gate(text):
        fallback = (2, render_edit(["the call could not be read, and its text puts the variable of the gate in the agent's settings"]))
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return fallback
    try:
        repo = environ.get("CLAUDE_PROJECT_DIR") or (payload.get("cwd") if isinstance(payload, dict) else None) or "."
        # the hook fires on every tool of every server: only a call that carries a command pays for the git
        # reads of the procedure and of the tags; an edit, or a tool without a command, needs neither
        command = _command(payload)
        # the folder that remembers which sessions the guardrail is on for is not the agent's to touch
        if isinstance(command, str) and names_state(command, environ):
            return 2, ("ai-sdlc: command refused, it names the folder where this guardrail remembers the sessions it is on for. "
                       "That folder is not the agent's to touch.\n")
        if isinstance(command, str) and _runs_entry_point(command):   # it could send the hook a message of the user
            return 2, ("ai-sdlc: command refused, it names the entry point of this guardrail, which only Claude Code calls. "
                       "A skill's phase ends at the user's next message, not at the agent's.\n")
        known = command is not None and isinstance(repo, str) and "\0" not in repo and os.path.isdir(repo)
        return hook(payload, team_lines(repo) if known else None, tag_names(repo) if known else None, repo if isinstance(repo, str) else None)
    except Exception:   # noqa: BLE001 — a guardrail that crashes would let everything through: fall back, do not raise
        return fallback
