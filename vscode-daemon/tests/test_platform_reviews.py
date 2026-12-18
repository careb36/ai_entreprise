"""The forge's thread state on the review comments a request got (issue #920).

The answers are recorded ``gh api graphql`` and ``glab api`` replies in
``tests/data`` (GitHub's ``reviewThreads`` and GitLab's discussions, with
neutral names); the CLI call is replaced, so no network and no login is used.
"""

from __future__ import annotations

import json
from pathlib import Path

import platform_reviews
import pytest

DATA = Path(__file__).resolve().parent / "data"
PR_URL = "https://github.com/ana/app/pull/12"
MR_URL = "https://gitlab.com/team/app/-/merge_requests/4"
SPEC = {"provider": "github", "url": PR_URL, "forge_policy": "publish"}


def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


REST = {
    "pulls/12/reviews": [
        {"id": 10, "state": "CHANGES_REQUESTED", "body": "Needs tests.",
         "user": {"login": "ana", "type": "User"}, "html_url": f"{PR_URL}#pullrequestreview-10"},
    ],
    "issues/12/comments": [
        {"id": 20, "body": "Coverage dropped 2%.", "user": {"login": "cov[bot]", "type": "Bot"},
         "html_url": f"{PR_URL}#issuecomment-20"},
    ],
    "pulls/12/comments": [
        {"id": 2, "path": "a.py", "line": None, "original_line": 1, "side": "LEFT",
         "body": "Why removed?", "user": {"login": "leo", "type": "User"}},
    ],
}


@pytest.fixture
def calls(monkeypatch):
    """The ``gh`` calls made, answered from the recordings."""
    made = []

    def api(cli, args, cwd):
        made.append((cli, args))
        if args[0] == "graphql":
            if "cursor=Y3Vyc29yOjE=" in args:
                return [_load("github_review_threads_page2.json")]
            return [_load("github_review_threads_page1.json")]
        for endpoint, answer in REST.items():
            if args[-1].endswith(endpoint):
                return answer
        raise platform_reviews.ReviewsError(409, f"gh api failed: {args}")

    monkeypatch.setattr(platform_reviews, "_api", api)
    return made


def test_github_threads_bring_their_state_and_never_a_new_anchor(calls, tmp_path):
    reply = platform_reviews.fetch(str(tmp_path), SPEC)

    assert reply["thread_state"] is True
    by_id = {c["external_id"]: c for c in reply["comments"]}
    open_ = by_id["github:review_comment:1"]
    assert (open_["path"], open_["line"], open_["resolved"], open_["outdated"], open_["author_type"]) == (
        "a.py", 3, False, False, "user")
    assert "anchor_commit" not in open_
    assert by_id["github:review_comment:5"]["resolved"] is False  # a reply shares its thread's state
    assert by_id["github:review_comment:2"]["resolved"] is True
    outdated = by_id["github:review_comment:3"]
    # The line it was written on, at the commit it was written on: never
    # whatever today's code has at that line.
    assert (outdated["line"], outdated["side"], outdated["outdated"], outdated["anchor_commit"]) == (
        14, "old", True, "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")
    assert by_id["github:review_comment:4"]["author_type"] == "bot"
    assert "github:review_comment:6" not in by_id  # a pending comment is nobody's yet
    assert by_id["github:issue_comment:20"]["author_type"] == "bot"
    assert by_id["github:review:10"]["author_type"] == "user"
    # A thread with more comments than one page says so.
    assert reply["truncated"] is True


def test_the_threads_are_read_page_by_page_with_the_persons_gh(calls, tmp_path):
    platform_reviews.fetch(str(tmp_path), SPEC)

    graphql = [args for cli, args in calls if args[0] == "graphql"]
    assert len(graphql) == 2 and all(cli == "gh" for cli, _ in calls)
    first, second = graphql
    assert ["-f", "owner=ana", "-f", "name=app", "-F", "number=12"] == first[5:11]
    assert not any(a.startswith("cursor=") for a in first)
    assert second[-2:] == ["-f", "cursor=Y3Vyc29yOjE="]
    assert not any(args[-1].endswith("pulls/12/comments") for _, args in calls)


def test_without_graphql_the_rest_comments_come_as_before(monkeypatch, tmp_path):
    def api(cli, args, cwd):
        if args[0] == "graphql":
            raise platform_reviews.ReviewsError(409, "gh api failed: GraphQL disabled")
        return next(a for e, a in REST.items() if args[-1].endswith(e))

    monkeypatch.setattr(platform_reviews, "_api", api)
    reply = platform_reviews.fetch(str(tmp_path), SPEC)

    assert reply["thread_state"] is False
    old = next(c for c in reply["comments"] if c["external_id"] == "github:review_comment:2")
    # Today's behaviour, unchanged: no state, the original line.
    assert old["line"] == 1 and "resolved" not in old and "outdated" not in old
    assert old["author_type"] == "user"


def test_a_missing_gh_is_still_an_error(monkeypatch, tmp_path):
    def api(cli, args, cwd):
        raise platform_reviews.ReviewsError(409, "gh is not installed on the workspace daemon's computer")

    monkeypatch.setattr(platform_reviews, "_api", api)
    with pytest.raises(platform_reviews.ReviewsError, match="not installed"):
        platform_reviews.fetch(str(tmp_path), SPEC)


def test_gitlab_says_resolved_and_nothing_it_does_not_know(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_reviews, "_api", lambda cli, args, cwd: _load("gitlab_discussions.json"))

    reply = platform_reviews.fetch(str(tmp_path), {"provider": "gitlab", "url": MR_URL, "forge_policy": "publish"})

    by_id = {c["external_id"]: c for c in reply["comments"]}
    assert by_id["gitlab:note:7"]["resolved"] is True
    assert by_id["gitlab:note:8"]["resolved"] is False
    assert "resolved" not in by_id["gitlab:note:9"]  # not resolvable: no state to say
    for comment in reply["comments"]:
        assert "outdated" not in comment and "author_type" not in comment


def test_a_cursor_that_does_not_advance_stops_the_read(monkeypatch, tmp_path):
    page = _load("github_review_threads_page1.json")
    reads = []

    def api(cli, args, cwd):
        if args[0] == "graphql":
            reads.append(args)
            return [page]
        return []

    monkeypatch.setattr(platform_reviews, "_api", api)
    reply = platform_reviews.fetch(str(tmp_path), SPEC)

    assert len(reads) == 2 and reply["truncated"] is True
