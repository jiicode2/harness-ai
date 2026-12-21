#!/usr/bin/env python3
"""The PreToolUse hook that each skill of the ai-sdlc plugin declares in its frontmatter, and its UserPromptSubmit
hook, which ends a skill's phase; the plugin itself installs no hook, so this runs only where a skill was used. It is off unless
asked for: it lets every call through until the repository's settings or the session's environment set
AI_SDLC_GUARD=1, or an ai-sdlc skill is at work in the session. When nothing can switch it on, it leaves
before loading the guardrail's module (`idle`). Once on, it refuses a shell command that tags, publishes or deploys, whatever the tool that carries
it, and a write that puts the variable of the guardrail's gate in `.claude/settings*.json`.

Reads the tool call as JSON on standard input. Exits 2 with the reason on standard error to refuse, 0 to let
it through. Imports only the guardrail module: it starts fast, and an error elsewhere in the plugin does not
bring it down. If it falls anyway, it judges the call on its text instead of opening the door."""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_LAST_RESORT = re.compile(r"git\s[^\n;&|]{0,200}tag\s+v?\d|push[^\n;&|]{0,200}--tags|gh\s+release\s+create|\b(?:npm|cargo|pnpm|yarn)\s+publish|"
                          r"\b(?:kubectl|terraform)\s+apply|\bhelm\s+(?:install|upgrade)|\bmake\s+(?:deploy|release|livr)")
MAX_PHASE = 3600   # as in the guardrail: seconds a skill's phase lasts after its last command
_ALLOW = ("AI_SDLC_ALLOW_AGENT_DELIVERY", "AI_SDLC_LIVRAISON_PAR_AGENT")   # the former name is still read


def state_dir(environ: dict[str, str]) -> str | None:
    """Where the guardrail remembers its sessions, as `guard.state_dir` names it; None where this file cannot
    tell without the module (Windows asks the system for its temp folder)."""
    if environ.get("AI_SDLC_GUARD_STATE"):
        return environ["AI_SDLC_GUARD_STATE"]
    if os.name == "nt" or not hasattr(os, "getuid"):
        return None
    return os.path.join(environ.get("TMPDIR") or "/tmp", f"ai-sdlc-guard-{os.getuid()}")


def idle(raw: str, environ: dict[str, str]) -> bool:
    """Whether nothing can switch the guardrail on for this call, seen without loading its module: nobody asked
    in the environment or in the repository's settings, no session is remembered, and the call does not run the
    plugin's command line. In doubt the answer is no, and the module decides."""
    if environ.get("AI_SDLC_GUARD") == "1" or "ai_sdlc.py" in raw:
        return False
    folder = state_dir(environ)
    if folder is None:
        return False
    try:
        entries = os.scandir(folder)
    except FileNotFoundError:
        entries = None   # no session was ever remembered
    except OSError:
        return False
    if entries is not None:
        now = time.time()
        with entries:   # a phase that went out (a turn interrupted long ago) is nobody's any more
            for entry in entries:
                try:
                    if now - entry.stat(follow_symlinks=False).st_mtime <= MAX_PHASE:
                        return False
                except OSError:   # an entry that goes while it is read (another session's phase ends): the module decides
                    return False
    try:
        import json
        call = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    repo = environ.get("CLAUDE_PROJECT_DIR") or (call.get("cwd") if isinstance(call, dict) else None)
    if not isinstance(repo, str) or "\0" in repo:
        return True   # no repository to read: as the module itself concludes
    for name in (".claude/settings.json", ".claude/settings.local.json"):
        try:
            with open(os.path.join(repo, name), encoding="utf-8", errors="replace") as fh:
                text = fh.read(1_000_000)
                if "AI_SDLC_GUARD" in text or "\\u" in text:   # JSON can write the name with escapes: the module reads it
                    return False
        except (OSError, ValueError):
            continue
    return True


def main() -> int:
    raw = ""
    try:
        raw = sys.stdin.buffer.read(5_000_001).decode("utf-8", "replace")
        if idle(raw, dict(os.environ)):
            return 0
        from aisdlclib import guard
        code, message = guard.run_hook(raw, dict(os.environ))
    except Exception:   # noqa: BLE001 — never a trace: a hook that crashes lets through
        if '"tool_name"' not in raw:   # not a tool call (a message of the user): exit 2 there would refuse it
            return 0
        opens_gate = ".claude/settings" in raw and any(name in raw for name in _ALLOW)   # the gate written into the agent's settings
        # without its module the hook only knows the environment: asked for there, it judges the text; otherwise it is off
        if os.environ.get("AI_SDLC_GUARD") != "1" or any(os.environ.get(name) == "1" for name in _ALLOW) \
                or not (_LAST_RESORT.search(raw) or opens_gate):
            return 0
        code, message = 2, ("ai-sdlc: the guardrail could not read this call, and its text looks like a delivery or like a write of "
                            "the guardrail's own gate. Call refused.\n")
    sys.stderr.write(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
