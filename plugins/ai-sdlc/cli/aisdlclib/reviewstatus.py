"""The review as a status of the commit: what a forge can require before merging.

`review render` says a review is well formed. This module says, on the forge, that one was accepted for a
given commit: a commit status named `review`, green when no finding is blocking. A team that requires that
status on its main branch no longer merges a pull request nobody reviewed.

What the status is bound to, so that it cannot be earned by accident:

- the commit: HEAD, clean, and the head of an open pull request (asked to the forge, not to a local ref);
- the diff: the review file carries `patch`, the identifier of the reviewed diff (`patch_id` of
  `base...HEAD`: a hash of the diff's text without blob names and hunk positions), which `review prepare`
  wrote in the manifest it hands the reviewer. A review of another diff, or of an earlier state of this one, is refused;
- the base: the one of the pull request, not one chosen to shrink the diff;
- its history on that commit: a red status is not turned green without `--supersede`, which the description
  then says.

Two ways to follow a new push without a full review: `--since <sha>`, a review of the commits added to a
commit whose status is green (never over a red one, never across a merge); `review carry <sha>`, at no
cost, when the patch did not change (a rebase, a merge of the base without conflict). The identifier
includes the three lines of context around each change: a base that moved a line that close gives another
one, and the commit is reviewed again. It does not include where a hunk sits: the same edit between the
same lines elsewhere in the same file has the same one.

A red status belongs to its commit: a reworded commit (same patch, new name) does not inherit it, and the
forge lists no commit a pull request no longer contains, so `carry` and a review file written earlier can
still post green there. A red status is settled by a reviewed commit, and the skill says not to carry over
one; this command does not hold it across a rewrite (a test pins that limit).

What it does not hold, and no text may claim: the status is posted with the token of whoever runs the
command, so it shows that this command accepted a review file for this diff, not who wrote the file, nor
that an independent agent did. A status posted by hand, or a workflow job named `review`, satisfies the
forge as well. The command that judges is the copy that runs: in a repository that develops this plugin,
a pull request that loosens it is judged by its own copy, and the description says `validator changed`."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from typing import Any

from . import context
from .context import Refused, _git, resolve_base, GIT_TIMEOUT

CONTEXT = "review"
MARK = "ai-sdlc review"
MAX_DESCRIPTION = 140                     # the forge refuses a longer one
FORGE = "github.com"                      # the only API this module writes to
SHORT = 7
PATCH_SHORT = 12
PAGE = 100                                # statuses read per commit: one page
MAX_DELTA = 50                            # commits a delta may add: each one's status is read
_DESCRIPTION = re.compile(rf"\A{MARK}: .*· base (?P<base>[0-9a-f]{{{SHORT}}}) · patch (?P<patch>[0-9a-f]{{{PATCH_SHORT}}})(?: ·|\Z)")
_SHA = re.compile(r"\A[0-9a-f]{40}\Z")


def _text(repo: str, *args: str, what: str) -> str:
    code, out = _git(repo, *args)
    if code != 0:
        raise Refused(f"cannot read {what} in {repo}")
    return out.decode("utf-8", "replace").strip()


def head(repo: str) -> str:
    return _text(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", what="the reviewed commit")


def fork_point(repo: str, base: str) -> str:
    """The commit the pull request starts from: where `base...HEAD` is diffed from."""
    resolve_base(repo, base)
    return _text(repo, "merge-base", f"{base}^{{commit}}", "HEAD", what=f"the common ancestor of {base} and HEAD")


_HUNK_HEAD = re.compile(rb"^@@ [^@]*@@.*$", re.M)
_INDEX_LINE = re.compile(rb"^index [0-9a-f]+\.\.[0-9a-f]+.*\n(?=--- )", re.M)     # of a file shown as text only
# The shape of the diff is set here, not by the configuration of whoever runs the command: the one who
# prepares and the one who posts must name the same diff the same way.
_DIFF_SHAPE = ("--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", "--src-prefix=a/", "--dst-prefix=b/",
               "--diff-algorithm=myers", "--no-indent-heuristic", "--inter-hunk-context=0", "--full-index")


def patch_id(repo: str, start: str, end: str = "HEAD") -> str:
    """The identifier of the diff from `start` to `end`: a hash of its text without what a rebase or a merge
    of the base moves and the change does not (the blob names of the `index` lines, the line numbers and the
    context shown after `@@`). The same after such a move, another one as soon as a changed line differs,
    were it by its indentation alone: `git patch-id` ignores whitespace, and a dedent changes what Python or
    YAML does. A file git shows no text of (a binary one, one marked `-diff`) keeps its `index` line: the
    blob names are all the diff says of its content. Computed here, so it does not depend on the version of
    git's patch-id. An empty diff has none."""
    code, diff = _git(repo, "diff", *_DIFF_SHAPE, start, end)
    if code != 0:
        raise Refused(f"cannot diff {start[:SHORT]} and {end[:SHORT]} in {repo}")
    if not diff.strip():
        raise Refused("the diff is empty: there is nothing to review")
    return hashlib.sha256(_HUNK_HEAD.sub(b"@@", _INDEX_LINE.sub(b"", diff))).hexdigest()[:40]


def prepare(table: dict[str, Any], repo: str, base: str, since: str | None = None) -> dict[str, Any]:
    """What a reviewer without a shell reads, written in a new folder outside the repository: the diff, the
    checklist of the team, and the manifest whose `patch` the review must carry back."""
    if _text(repo, "status", "--porcelain", what="the state of the working tree"):
        raise Refused("the working tree has uncommitted changes: the reviewer reads the files, and the diff numbers "
                      "its lines on the last commit. Commit them or set them aside")
    start, sha = fork_point(repo, base), head(repo)
    checklist = context.render_context_md(context.assemble(table, repo, "review", base))
    code, diff = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", start, "HEAD")
    if code != 0:
        raise Refused(f"cannot diff {base} and HEAD in {repo}")
    manifest = {"head": sha, "base": start, "patch": patch_id(repo, start)}
    delta = None
    if since is not None:
        first = _ancestor(repo, since, sha)
        code, delta = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", first, "HEAD")
        if code != 0:
            raise Refused(f"cannot diff {since} and HEAD in {repo}")
        manifest["since"] = first
    folder = tempfile.mkdtemp(prefix="ai-sdlc-review-")       # nothing is refused past this line
    files = {"diff": os.path.join(folder, "diff.patch"), "checklist": os.path.join(folder, "checklist.md"),
             "manifest": os.path.join(folder, "manifest.json")}
    if delta is not None:
        files["delta"] = os.path.join(folder, "delta.patch")
        with open(files["delta"], "wb") as fh:
            fh.write(delta)
    with open(files["diff"], "wb") as fh:
        fh.write(diff)
    with open(files["checklist"], "w", encoding="utf-8") as fh:
        fh.write(checklist)
    with open(files["manifest"], "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return {"folder": folder, "files": files, **manifest}


def render_prepare_md(made: dict[str, Any]) -> str:
    out = [f"Review prepared in {made['folder']}, for the reviewer to read:"]
    out += [f"- {name}: {path}" for name, path in made["files"].items()]
    out.append(f"The review it returns carries `\"patch\": \"{made['patch']}\"`, copied from the manifest: "
               "it is what binds the review to this diff.")
    if "since" in made:
        out.append(f"It also carries `\"since\": \"{made['since']}\"`: the commit whose additions it reviewed.")
    return "\n".join(out) + "\n"


def _ancestor(repo: str, since: str, sha: str) -> str:
    """The full name of the commit a delta starts from: an ancestor of HEAD, with no merge in between."""
    if not since or since.startswith("-"):
        raise Refused(f"invalid commit {since!r}")
    code, out = _git(repo, "rev-parse", "--verify", "--quiet", f"{since}^{{commit}}")
    first = out.decode("ascii", "replace").strip() if code == 0 else ""
    if not _SHA.match(first):
        raise Refused(f"commit {since[:40]} not found in {repo}")
    if first == sha:
        raise Refused(f"{since[:40]} is the reviewed commit itself: nothing was added to it")
    if _git(repo, "merge-base", "--is-ancestor", first, sha)[0] != 0:
        raise Refused(f"{first[:SHORT]} is not an ancestor of the reviewed commit (a rebase?): a full review, "
                      "or `review carry` if the patch did not change")
    code, merges = _git(repo, "rev-list", "--merges", f"{first}..{sha}")
    if code != 0 or merges.strip():
        raise Refused(f"a merge lies between {first[:SHORT]} and the reviewed commit: what was added is no longer "
                      "only the pull request's. A full review, or `review carry` if the patch did not change")
    return first


def _forge(repo: str) -> tuple[str, str]:
    host, slug = context.forge(repo)
    if host.lower() != FORGE:
        raise Refused(f"the status is only posted to {FORGE}: this repository's remote is {host}")
    return host, slug


def _get(host: str, path: str, what: str) -> Any:
    try:
        code, body = context._gh_get(host, path)
    except OSError as exc:
        raise Refused(f"gh is not installed: {what} cannot be read, so no status is posted") from exc
    if code != 0 or body is None:
        raise Refused(f"the forge did not give {what}: no status is posted")
    return body


def latest(host: str, slug: str, sha: str) -> dict[str, Any] | None:
    """The last `review` status of a commit, None if it has none: the forge's combined status keeps the latest
    of each context, so a pipeline that posts many statuses does not push it out of the page."""
    combined = _get(host, f"repos/{slug}/commits/{sha}/status?per_page={PAGE}", f"the statuses of {sha[:SHORT]}")
    listed = combined.get("statuses") if isinstance(combined, dict) else None     # the latest of each context
    if not isinstance(listed, list):
        raise Refused(f"the forge did not list the statuses of {sha[:SHORT]}: no status is posted")
    for status in listed:
        if isinstance(status, dict) and status.get("context") == CONTEXT:
            return status
    if len(listed) >= PAGE:      # the list was cut: a `review` status, maybe a red one, is not seen
        raise Refused(f"{sha[:SHORT]} carries statuses of {PAGE} contexts or more and `{CONTEXT}` is not among "
                      "those listed: its review status cannot be read in full, so none is posted")
    return None


def _written_here(status: dict[str, Any] | None) -> re.Match[str] | None:
    return _DESCRIPTION.match(str(status.get("description") or "")) if status else None


def _pull_request(host: str, slug: str, repo: str, sha: str, base: str, start: str) -> str:
    """The branch the open pull request of this commit merges into; Refused if the commit is the head of none,
    or if the base given is not the base of every open pull request it is the head of: the status sits on
    the commit, so it would show green on each of them."""
    listed = _get(host, f"repos/{slug}/commits/{sha}/pulls", f"the pull requests of {sha[:SHORT]}")
    heads = [p for p in listed if isinstance(p, dict) and p.get("state") == "open"
             and isinstance(p.get("head"), dict) and p["head"].get("sha") == sha] if isinstance(listed, list) else []
    if not heads:
        raise Refused(f"{sha[:SHORT]} is not the head of an open pull request on {slug}: push it, open the pull "
                      "request, then post the status")
    targets = []
    for pull in heads:
        into = pull.get("base") if isinstance(pull.get("base"), dict) else {}
        target, tip = into.get("ref"), into.get("sha")
        if not isinstance(target, str) or not context.BRANCH_NAME.fullmatch(target) or not isinstance(tip, str) or not _SHA.match(tip):
            raise Refused("the forge did not say which branch the pull request merges into")
        code, out = _git(repo, "merge-base", tip, "HEAD")
        if code != 0:
            raise Refused(f"{target} at {tip[:SHORT]}, where the pull request merges, is not fetched here: fetch it")
        if out.decode("ascii", "replace").strip() != start:
            raise Refused(f"the pull request merges into {target}, and --base {base} gives another diff: review "
                          f"against {target} as the forge has it ({tip[:SHORT]})"
                          + ("; this commit is the head of several open pull requests, and one status covers them all" if len(heads) > 1 else ""))
        targets.append(target)
    return targets[0]


def _own_code_changed(repo: str, start: str) -> bool:
    """Does the change touch the copy of this command that is judging it?"""
    here = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    root = os.path.realpath(repo)
    if os.path.commonpath([here, root]) != root:
        return False
    rel = os.path.relpath(here, root).replace(os.sep, "/") + "/"
    code, out = _git(repo, "diff", "-z", "--name-only", "--no-renames", start, "HEAD")
    return code == 0 and any(p.decode("utf-8", "replace").startswith(rel) for p in out.split(b"\0") if p)


def _describe(said: str, start: str, patch: str, notes: list[str], target: str = "") -> str:
    """What the status says. The base and the patch come first: a later delta or carry reads them back. Then
    the notes, whole: `validator changed` and `over a failure` are what a reader must not miss. The
    target branch comes last and is what the forge's 140 characters cut, down to nothing: it is a reminder
    of what the forge already shows."""
    text = " · ".join([f"{MARK}: {said}", f"base {start[:SHORT]}", f"patch {patch[:PATCH_SHORT]}", *notes])
    into = f" · into {target}" if target else ""
    return text[:MAX_DESCRIPTION] if len(text) + len(" · into x") > MAX_DESCRIPTION else (text + into)[:MAX_DESCRIPTION]


def _post(host: str, slug: str, sha: str, state: str, description: str) -> tuple[bool, str]:
    try:
        code, body = context._gh_post(host, f"repos/{slug}/statuses/{sha}",
                                      {"state": state, "context": CONTEXT, "description": description})
    except OSError:
        return False, "gh is not installed"
    if code != 0:
        message = body.get("message") if isinstance(body, dict) else None
        return False, f"the forge refused it ({message})" if message else "the forge did not accept it"
    return True, ""


def _preflight(repo: str, base: str) -> tuple[str, str, str, str, str, str]:
    host, slug = _forge(repo)
    if _text(repo, "status", "--porcelain", what="the state of the working tree"):
        raise Refused("the working tree has uncommitted changes: the status would name a commit that is not what "
                      "was reviewed")
    sha, start = head(repo), fork_point(repo, base)
    target = _pull_request(host, slug, repo, sha, base, start)
    return host, slug, sha, start, patch_id(repo, start), target


def post_review(repo: str, base: str, data: dict[str, Any], since: str | None = None, supersede: bool = False) -> dict[str, Any]:
    """Post the status of an accepted review on HEAD. Refused before anything is sent when the review is not
    bound to this commit and this diff; the returned `posted` is False when the forge did not take it."""
    host, slug, sha, start, patch, target = _preflight(repo, base)
    if data.get("patch") != patch:
        raise Refused(f"the review does not carry the patch it was written for (`\"patch\": \"{patch}\"`, from the "
                      "manifest of `review prepare`): it was written for another diff, or for an earlier state of "
                      "this one. Prepare the review again and have it reviewed")
    findings = data["findings"]
    if not findings and not any(isinstance(said, str) and said.strip() for said in data.get("not_verified") or []):
        raise Refused("a review with no finding says in `not_verified` what it could not check (the tests it did not "
                      "run, at least): an empty file is not a review")
    blocking = sum(1 for item in findings if item.get("severity") == "blocking")
    state = "failure" if blocking else "success"
    notes = []
    if (since is None) != (data.get("since") is None):
        raise Refused("`--since` and the `since` of the review go together: a review of what was added to a commit "
                      "says which (the manifest of `review prepare --since`), and is posted with `--since`")
    if since is not None:
        first = _ancestor(repo, since, sha)
        if data.get("since") != first:
            raise Refused(f"the review was written for what was added to {str(data.get('since'))[:SHORT]}, not to "
                          f"{first[:SHORT]}: prepare it again with `--since {first[:SHORT]}` and have it reviewed")
        between = _text(repo, "rev-list", f"{first}..{sha}", what="the commits added").split()
        if len(between) > MAX_DELTA:
            raise Refused(f"{len(between)} commits were added to {first[:SHORT]}: past {MAX_DELTA}, a full review")
        for commit in between[1:]:        # the head itself is read below
            passed = latest(host, slug, commit)
            if passed and passed.get("state") == "failure":
                raise Refused(f"{commit[:SHORT]}, between {first[:SHORT]} and the reviewed commit, carries a red "
                              f"`{CONTEXT}` status: a delta does not pass over it. A full review")
        before = latest(host, slug, first)
        written = _written_here(before)
        if not written or before.get("state") != "success":
            raise Refused(f"{first[:SHORT]} carries no green `{CONTEXT}` status of this command: what was added to a "
                          "commit is only reviewed alone when that commit was reviewed and nothing in it blocked. "
                          "A full review")
        if written["base"] != start[:SHORT]:
            raise Refused(f"{first[:SHORT]} was reviewed against another base: a full review")
        notes.append(f"delta since {first[:SHORT]}")
    previous = latest(host, slug, sha)
    if previous and previous.get("state") == "failure" and state == "success":
        if not supersede:
            raise Refused(f"{sha[:SHORT]} already carries a red `{CONTEXT}` status: a blocking finding is settled by a "
                          "new commit, reviewed. If the reviewer itself withdrew the finding, say so with --supersede")
        notes.append("over a failure")
    if _own_code_changed(repo, start):
        notes.append("validator changed")
    count = f"{len(findings)} finding{'' if len(findings) == 1 else 's'}, {blocking} blocking"
    description = _describe(count, start, patch, notes, target)
    posted, why = _post(host, slug, sha, state, description)
    return {"posted": posted, "reason": why, "state": state, "sha": sha, "description": description, "repository": slug}


def carry(repo: str, base: str, earlier: str) -> dict[str, Any]:
    """Post on HEAD the green status an earlier commit of the same pull request earned, when the patch is the
    same: a rebase, a merge of the base without conflict, a reworded commit. No review is needed, none is read."""
    host, slug, sha, start, patch, target = _preflight(repo, base)
    code, out = _git(repo, "rev-parse", "--verify", "--quiet", f"{earlier}^{{commit}}") if earlier and not earlier.startswith("-") else (1, b"")
    first = out.decode("ascii", "replace").strip() if code == 0 else ""
    if not _SHA.match(first) and _SHA.match(str(earlier).lower()):
        first = earlier.lower()      # a full name is enough: after a rebase a fresh clone no longer holds the commit,
                                     # and only the status the forge keeps for it is read
    if not _SHA.match(first):
        raise Refused(f"commit {earlier[:40]!r} not found in {repo}: give its full name if it is no longer fetched")
    if first == sha:
        raise Refused(f"{first[:SHORT]} is the commit to post on: nothing to carry")
    before = latest(host, slug, first)
    written = _written_here(before)
    if not written or before.get("state") != "success":
        raise Refused(f"{first[:SHORT]} carries no green `{CONTEXT}` status of this command: nothing to carry")
    if written["patch"] != patch[:PATCH_SHORT]:
        raise Refused(f"the patch changed since {first[:SHORT]}: what changed is reviewed (`review render --status`, "
                      "with `--since` if nothing was merged in between)")
    previous = latest(host, slug, sha)
    if previous and previous.get("state") == "failure":
        raise Refused(f"{sha[:SHORT]} already carries a red `{CONTEXT}` status: it is not carried over")
    notes = ["validator changed"] if _own_code_changed(repo, start) else []
    description = _describe(f"carried from {first[:SHORT]}", start, patch, notes, target)
    posted, why = _post(host, slug, sha, "success", description)
    return {"posted": posted, "reason": why, "state": "success", "sha": sha, "description": description, "repository": slug}


def render_posted_md(result: dict[str, Any]) -> str:
    if result["posted"]:
        return (f"Status `{CONTEXT}` posted on {result['sha'][:SHORT]} of {result['repository']}: {result['state']} "
                f"({result['description']}).\n")
    return f"Status `{CONTEXT}` NOT posted on {result['sha'][:SHORT]}: {result['reason']}.\n"
