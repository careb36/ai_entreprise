"""The review comments a pull request or merge request got on its platform.

After a run's branch is published (``git_workspace.publish``), people review
it where it lives: on GitHub or GitLab. This module reads what they wrote
there, with the person's own ``gh`` or ``glab`` login on this machine, and
answers with one shape for both platforms, so the backend can bring the
comments back to the run they are about:

- ``line``: a comment on a line of a file (``path``, ``line``, ``side``);
- ``review``: a submitted review's text and its state (``APPROVED``,
  ``CHANGES_REQUESTED``, ``COMMENTED``);
- ``general``: a comment on the request as a whole.

Each item carries a stable ``external_id`` and the ``url`` of the comment,
so reading twice never duplicates anything. Nothing is written to the
platform.

What the forge says about a comment's thread travels with it, as the forge
answered it (PROTOCOL.md §5.18, issue #920): ``resolved`` (the thread was
resolved there), ``outdated`` (the code it was written on has changed since;
``line`` is then the line it was written on, at ``anchor_commit``, never a
line of today's code) and ``author_type`` (``bot`` or ``user``). A key the
forge did not answer is left out, never guessed. On GitHub the line comments
are read as review threads with ``gh api graphql``, since the REST comments
carry no resolution; if that read fails, the REST comments are read as before,
without the thread's state (``thread_state: false``). GitLab's discussions
carry ``resolved`` but neither an outdated flag nor the author's kind.
After DeepSeek Harness's ``packages/experimental/forge-github`` (``threads.ts``,
MIT): the design only, no code taken.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import forge_gate

CLI_TIMEOUT_SECONDS = 60
MAX_ITEMS = 500
MAX_BODY_CHARS = 4000
THREADS_PER_PAGE = 50
COMMENTS_PER_THREAD = 100
_COMMIT = re.compile(r"^[0-9a-f]{7,64}$")

# The review threads of one pull request, a page at a time (GitHub GraphQL).
THREADS_QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: %d, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { isResolved isOutdated path diffSide line originalLine
        comments(first: %d) { pageInfo { hasNextPage }
          nodes { databaseId body url createdAt state author { __typename login } originalCommit { oid } } } } } } } }""" % (
    THREADS_PER_PAGE,
    COMMENTS_PER_THREAD,
)

_GITHUB = re.compile(r"^/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)/?$")
_GITLAB = re.compile(r"^/(?P<project>.+?)/-/merge_requests/(?P<iid>\d+)/?$")


class ReviewsError(Exception):
    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def _pages(text: str) -> list[Any]:
    """The items of a ``--paginate`` answer: JSON arrays written one after another."""
    decoder = json.JSONDecoder()
    items: list[Any] = []
    index, text = 0, text.strip()
    while index < len(text):
        page, index = decoder.raw_decode(text, index)
        items.extend(page if isinstance(page, list) else [page])
        while index < len(text) and text[index].isspace():
            index += 1
    return items


def _api(cli: str, args: list[str], cwd: Path) -> list[Any]:
    if shutil.which(cli) is None:
        raise ReviewsError(409, f"{cli} is not installed on the workspace daemon's computer")
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1", "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell.
            [cli, "api", *args], cwd=str(cwd), env=env, capture_output=True, text=True,
            timeout=CLI_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ReviewsError(504, f"{cli} api did not answer: {e}") from e
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise ReviewsError(409, f"{cli} api failed: {detail[-1] if detail else result.returncode}")
    try:
        return _pages(result.stdout)
    except ValueError as e:
        raise ReviewsError(502, f"{cli} api answered something that is not JSON: {e}") from e


def _text(value: Any) -> str:
    return str(value or "").strip()[:MAX_BODY_CHARS]


def _author_type(account: Any, key: str) -> dict[str, str]:
    """``{"author_type": "bot" | "user"}`` from the forge's own account kind, or ``{}``."""
    kind = (account or {}).get(key) if isinstance(account, dict) else None
    if not isinstance(kind, str) or not kind:
        return {}
    return {"author_type": "bot" if kind == "Bot" else "user"}


def _thread_items(thread: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """One GitHub review thread's comments in the common shape, and whether some were left out."""
    comments = (thread.get("comments") or {})
    nodes = [n for n in comments.get("nodes") or [] if isinstance(n, dict)]
    outdated, resolved = thread.get("isOutdated"), thread.get("isResolved")
    # An outdated thread keeps the line it was written on, at the commit it was
    # written on; GitHub's ``line`` is then empty and today's code there differs.
    root_commit = ((nodes[0].get("originalCommit") or {}).get("oid") if nodes else None) or ""
    line = thread.get("originalLine") if outdated is True else thread.get("line")
    items = []
    for c in nodes:
        if c.get("state") == "PENDING":
            continue
        item = {
            "external_id": f"github:review_comment:{c.get('databaseId')}",
            "kind": "line",
            "path": thread.get("path"),
            "line": line if isinstance(line, int) and line > 0 else None,
            "side": "old" if thread.get("diffSide") == "LEFT" else "new",
            "body": _text(c.get("body")),
            "author": _text((c.get("author") or {}).get("login")),
            "url": c.get("url"),
            "state": None,
            "created_at": c.get("createdAt"),
            **_author_type(c.get("author"), "__typename"),
        }
        if isinstance(resolved, bool):
            item["resolved"] = resolved
        if isinstance(outdated, bool):
            item["outdated"] = outdated
            if outdated and _COMMIT.match(root_commit.lower()):
                item["anchor_commit"] = root_commit.lower()
        items.append(item)
    return items, bool((comments.get("pageInfo") or {}).get("hasNextPage"))


def _github_threads(host: str, owner: str, repo: str, number: str, cwd: Path) -> tuple[list[dict[str, Any]], bool]:
    """The line comments of a pull request, read as review threads with their state."""
    items: list[dict[str, Any]] = []
    cursor, seen, truncated = None, set(), False
    while True:
        args = ["graphql", "--hostname", host, "-f", f"query={THREADS_QUERY}",
                "-f", f"owner={owner}", "-f", f"name={repo}", "-F", f"number={number}"]
        if cursor:
            args += ["-f", f"cursor={cursor}"]
        pages = _api("gh", args, cwd)
        data = (pages[0] if pages and isinstance(pages[0], dict) else {}).get("data") or {}
        pull = ((data.get("repository") or {}).get("pullRequest")) or {}
        threads = pull.get("reviewThreads")
        if not isinstance(threads, dict):
            raise ReviewsError(502, "gh api graphql answered without the pull request's review threads")
        for thread in threads.get("nodes") or []:
            if isinstance(thread, dict):
                more, cut = _thread_items(thread)
                items.extend(more)
                truncated = truncated or cut
        info = threads.get("pageInfo") or {}
        cursor = info.get("endCursor")
        if not info.get("hasNextPage") or not cursor or cursor in seen or len(items) >= MAX_ITEMS:
            return items, truncated or bool(info.get("hasNextPage"))
        seen.add(cursor)


def _github_rest_lines(base: list[str], prefix: str, number: str, cwd: Path) -> list[dict[str, Any]]:
    """The line comments as REST lists them: no thread state (an older read, kept as a fallback)."""
    items: list[dict[str, Any]] = []
    for c in _api("gh", [*base, f"{prefix}/pulls/{number}/comments"], cwd):
        line = c.get("line") or c.get("original_line")
        items.append({
            "external_id": f"github:review_comment:{c.get('id')}",
            "kind": "line",
            "path": c.get("path"),
            "line": line if isinstance(line, int) and line > 0 else None,
            "side": "old" if c.get("side") == "LEFT" else "new",
            "body": _text(c.get("body")),
            "author": _text((c.get("user") or {}).get("login")),
            "url": c.get("html_url"),
            "state": None,
            "created_at": c.get("created_at"),
            **_author_type(c.get("user"), "type"),
        })
    return items


def _github(host: str, owner: str, repo: str, number: str, cwd: Path) -> tuple[list[dict[str, Any]], bool, bool]:
    """Every comment on the pull request, whether some were left out, and whether threads were read."""
    base = ["--hostname", host, "--paginate"]
    prefix = f"repos/{owner}/{repo}"
    try:
        items, truncated = _github_threads(host, owner, repo, number, cwd)
        threads = True
    except ReviewsError as e:
        if e.status not in (409, 502):
            raise
        items, truncated, threads = _github_rest_lines(base, prefix, number, cwd), False, False
    for r in _api("gh", [*base, f"{prefix}/pulls/{number}/reviews"], cwd):
        state = r.get("state")
        if state == "PENDING" or (not _text(r.get("body")) and state not in ("APPROVED", "CHANGES_REQUESTED")):
            continue
        items.append({
            "external_id": f"github:review:{r.get('id')}",
            "kind": "review",
            "path": None, "line": None, "side": "new",
            "body": _text(r.get("body")),
            "author": _text((r.get("user") or {}).get("login")),
            "url": r.get("html_url"),
            "state": state,
            "created_at": r.get("submitted_at"),
            **_author_type(r.get("user"), "type"),
        })
    for c in _api("gh", [*base, f"{prefix}/issues/{number}/comments"], cwd):
        items.append({
            "external_id": f"github:issue_comment:{c.get('id')}",
            "kind": "general",
            "path": None, "line": None, "side": "new",
            "body": _text(c.get("body")),
            "author": _text((c.get("user") or {}).get("login")),
            "url": c.get("html_url"),
            "state": None,
            "created_at": c.get("created_at"),
            **_author_type(c.get("user"), "type"),
        })
    return items, truncated, threads


def _gitlab(host: str, project: str, iid: str, url: str, cwd: Path) -> list[dict[str, Any]]:
    endpoint = f"projects/{quote(project, safe='')}/merge_requests/{iid}/discussions"
    items: list[dict[str, Any]] = []
    for discussion in _api("glab", ["--hostname", host, "--paginate", endpoint], cwd):
        for note in (discussion or {}).get("notes") or []:
            if note.get("system"):
                continue
            position = note.get("position") or {}
            new_line, old_line = position.get("new_line"), position.get("old_line")
            on_line = bool(position) and (new_line or old_line)
            items.append({
                "external_id": f"gitlab:note:{note.get('id')}",
                "kind": "line" if on_line else "general",
                "path": (position.get("new_path") or position.get("old_path")) if on_line else None,
                "line": (new_line or old_line) if on_line else None,
                "side": "new" if new_line else "old",
                "body": _text(note.get("body")),
                "author": _text((note.get("author") or {}).get("username")),
                "url": f"{url.split('#')[0]}#note_{note.get('id')}",
                "state": None,
                "created_at": note.get("created_at"),
                # GitLab answers whether a resolvable note's discussion is
                # resolved; it has no outdated flag and no account kind here.
                **({"resolved": note["resolved"]}
                   if note.get("resolvable") and isinstance(note.get("resolved"), bool) else {}),
            })
    return items


def fetch(workspace_root: str, spec: dict[str, Any]) -> dict[str, Any]:
    """The comments on the request at ``spec['url']``, read with the person's CLI login."""
    policy = forge_gate.of(spec)
    if not forge_gate.allows_publish(policy):
        # Reading a request's comments is contact with the forge (issue #727).
        raise ReviewsError(409, forge_gate.refusal_message(policy, "read a request's comments"),
                           forge_gate.FORGE_DISABLED)
    url = str(spec.get("url") or "")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ReviewsError(422, f"not a pull request or merge request page: {url!r}")
    folder = Path(workspace_root).expanduser() if workspace_root else Path.home()
    cwd = folder if folder.is_dir() else Path.home()
    host = parts.hostname
    if (github := _GITHUB.match(parts.path)) and spec.get("provider") == "github":
        items, cut, threads = _github(host, github["owner"], github["repo"], github["number"], cwd)
    elif (gitlab := _GITLAB.match(parts.path)) and spec.get("provider") == "gitlab":
        items, cut, threads = _gitlab(host, gitlab["project"], gitlab["iid"], url, cwd), False, True
    else:
        raise ReviewsError(422, f"not a GitHub pull request or GitLab merge request: {url!r}")
    items = [i for i in items if i["body"] or i["state"]]
    return {"ok": True, "url": url, "comments": items[:MAX_ITEMS],
            "truncated": cut or len(items) > MAX_ITEMS, "thread_state": threads}


def fit(body: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    """*body* with as many comments as fit in one NATS message of *max_bytes*.

    A reply over the server's payload limit is never delivered, and the
    backend would only see a daemon that did not answer; the comments left
    out are marked as ``truncated``, like those past ``MAX_ITEMS``.
    """
    def size(b: dict[str, Any]) -> int:
        return len(json.dumps(b).encode())

    if max_bytes <= 0 or size(body) <= max_bytes:
        return body
    comments = list(body.get("comments") or [])
    low, high = 0, len(comments)
    while low < high:
        middle = (low + high + 1) // 2
        if size({**body, "comments": comments[:middle], "truncated": True}) <= max_bytes:
            low = middle
        else:
            high = middle - 1
    return {**body, "comments": comments[:low], "truncated": True}


async def handle_reviews(nc, msg, reply, request_body) -> None:
    """``workspace.git.reviews`` → the request's comments, or ``{"error": {status, message}}``."""
    import asyncio

    data = request_body(msg)
    try:
        body = await asyncio.to_thread(fetch, str(data.get("workspace_root") or ""), data)
    except ReviewsError as e:
        body = {"error": {"status": e.status, "message": e.message, **({"code": e.code} if e.code else {})}}
    else:
        body = fit(body, int(getattr(nc, "max_payload", 0) or 0))
    await reply(nc, msg, body)
