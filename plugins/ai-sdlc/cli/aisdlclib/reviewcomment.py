"""The `review` status posted from a comment of the pull request, for whoever cannot write a status.

A session that reviews a change does not always hold a token that may write a commit status (a cloud session
does not). It then leaves the review as a comment of the pull request, and a workflow of the default branch
runs this command on that comment, with the default branch's copy of the plugin:

    /review-status                    the review file follows, in a ```json block
    /review-status supersede          the same, over a red status the reviewer withdrew
    /review-status carry <sha>        no review: the green status of <sha> is carried to the head

What this adds to `review render --status`, and holds before anything is posted:
- the comment is on a pull request, open, whose head branch is in this repository (not a fork);
- its author is the owner, a member or a collaborator of the repository, as the forge says in the event;
- the commit checked out is the head of that pull request now: the status goes only to that commit, and
  only if the review carries that commit's patch.
Everything `post_review` and `carry` refuse is refused here too: the comment only carries the file.

What it does not hold:
- who wrote the review. A collaborator's comment is taken; that an independent agent wrote it is not shown
  by anything here;
- that the author may write to the repository. In a repository owned by a person, owner and collaborator
  mean that; in an organisation, a member or a collaborator may hold read access only.
After a rebase or an amend, `carry` takes the earlier commit by its full name: the runner no longer fetches
it, and only the status the forge keeps for it is read."""
from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Any

from . import review, reviewstatus
from .context import Refused

COMMAND = "/review-status"
ALLOWED = ("OWNER", "MEMBER", "COLLABORATOR")
_FENCE = re.compile(r"^```json[ \t]*\r?\n(.*?)^```[ \t]*\r?$", re.S | re.M)
_FIRST = re.compile(r"\A/review-status(?:[ \t]+(supersede|carry[ \t]+([0-9a-fA-F]{7,40})))?[ \t]*\r?(?:\n|\Z)")


def read(event: Any) -> dict[str, Any] | None:
    """What a comment asks for: None when it is not addressed to this command, Refused when it is and cannot
    be taken, else {pull, mode: review|carry, supersede, earlier, review}."""
    comment = event.get("comment") if isinstance(event, dict) else None
    issue = event.get("issue") if isinstance(event, dict) else None
    body = comment.get("body") if isinstance(comment, dict) else None
    if not isinstance(body, str) or not body.startswith(COMMAND):
        return None
    if event.get("action") != "created":
        raise Refused("only a new comment posts a status: an edited comment is not read")
    if not isinstance(issue, dict) or not issue.get("pull_request") or not isinstance(issue.get("number"), int):
        raise Refused("the comment is not on a pull request")
    if comment.get("author_association") not in ALLOWED:
        raise Refused("the comment's author is not the owner, a member or a collaborator of the repository")
    first = _FIRST.match(body)
    if not first:
        raise Refused(f"the first line is `{COMMAND}`, `{COMMAND} supersede` or `{COMMAND} carry <sha>`")
    asked = {"pull": issue["number"], "mode": "review", "supersede": first.group(1) == "supersede",
             "earlier": first.group(2), "review": None}
    if first.group(2):
        return {**asked, "mode": "carry"}
    block = _FENCE.search(body)
    if not block:
        raise Refused("the review file follows the first line in a ```json block")
    try:
        data = json.loads(block.group(1))
    except json.JSONDecodeError as exc:
        raise Refused(f"the ```json block is not JSON ({exc.msg}, line {exc.lineno})") from exc
    if not isinstance(data, dict):
        raise Refused("the review file is a JSON object")
    return {**asked, "review": data}


def _is_head(repo: str, pull: int) -> None:
    host, slug = reviewstatus._forge(repo)
    found = reviewstatus._get(host, f"repos/{slug}/pulls/{pull}", f"pull request {pull}")
    head = found.get("head") if isinstance(found, dict) else None
    if not isinstance(head, dict) or found.get("state") != "open":
        raise Refused(f"pull request {pull} is not open")
    source = head.get("repo") if isinstance(head.get("repo"), dict) else {}
    if not isinstance(source.get("full_name"), str) or source["full_name"].lower() != slug.lower():
        raise Refused(f"pull request {pull} comes from a fork: no status is posted for it")
    if head.get("sha") != reviewstatus.head(repo):
        raise Refused(f"the commit checked out is not the head of pull request {pull} "
                      f"({str(head.get('sha'))[:reviewstatus.SHORT]}): the head moved while this ran")


def post(repo: str, base: str, event: Any) -> dict[str, Any] | None:
    """Post what the comment asks for; None when the comment is not for this command."""
    asked = read(event)
    if asked is None:
        return None
    _is_head(repo, asked["pull"])
    if asked["mode"] == "carry":
        return reviewstatus.carry(repo, base, asked["earlier"])
    folder = tempfile.mkdtemp(prefix="ai-sdlc-comment-")
    path = os.path.join(folder, "review.json")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(asked["review"], fh)
        data = review.checked(path, repo, base)
    finally:
        if os.path.exists(path):
            os.remove(path)
        os.rmdir(folder)
    since = data.get("since")
    if since is not None and not isinstance(since, str):
        raise Refused("`since` in the review file is the name of a commit, or is left out")
    return reviewstatus.post_review(repo, base, data, since, asked["supersede"])


def render_md(result: dict[str, Any] | None) -> str:
    if result is None:
        return f"Not a `{COMMAND}` comment: nothing to do.\n"
    return reviewstatus.render_posted_md(result)
