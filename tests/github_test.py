"""Tests for gh_commit.github."""

import json
import threading
import time
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from gh_commit import github
from gh_commit.errors import ActionError
from gh_commit.git import Addition, Changes
from gh_commit.github import (
    MUTATION,
    Commit,
    build_payload,
    parse_response,
    post_graphql,
)
from gh_commit.inputs import Inputs

if TYPE_CHECKING:
    from collections.abc import Iterator

HEAD = "h" * 40
INPUTS = Inputs(
    allow_empty=False,
    branch="main",
    commit_body="",
    commit_message="message",
    file_patterns=(".",),
    graphql_url="https://api.github.com/graphql",
    output_file=Path("output"),
    path=Path("repo"),
    repository="owner/repo",
    token="token",
)
PAYLOAD: dict[str, object] = {"query": "mutation", "variables": {}}
SUCCESS = {
    "data": {
        "createCommitOnBranch": {
            "commit": {"oid": "c" * 40, "url": "https://github.com/owner/repo/commit/c"}
        }
    }
}


@dataclass
class Received:
    """Request received by the fake GraphQL server."""

    body: bytes
    headers: dict[str, str]
    method: str


@dataclass
class Reply:
    """Response the fake GraphQL server sends."""

    body: bytes = json.dumps(SUCCESS).encode()
    delay: float = 0
    received: list[Received] = field(default_factory=list)
    status: int = 200


@pytest.fixture
def server() -> Iterator[tuple[str, Reply]]:
    """Run a local GraphQL server and yield its URL and reply settings."""
    reply = Reply()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            reply.received.append(
                Received(
                    body=self.rfile.read(length),
                    headers=dict(self.headers),
                    method=self.command,
                )
            )
            time.sleep(reply.delay)
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(reply.body)

        def log_message(self, *_args: object) -> None:
            """Keep test output clean."""

    http_server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http_server.server_port}/graphql", reply
    http_server.shutdown()
    http_server.server_close()


def payload_input(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the mutation input of a payload."""
    return payload["variables"]["input"]  # type: ignore[no-any-return]


def test_build_payload() -> None:
    """Build the mutation with the branch, head, changes and message."""
    changes = Changes(
        additions=(
            Addition(contents=b"hello\n", path="a.txt"),
            Addition(contents=b"\x00\xff binary", path="dir/bin"),
        ),
        deletions=("old.txt",),
    )

    payload = build_payload(INPUTS, changes, HEAD)

    assert payload == {
        "query": MUTATION,
        "variables": {
            "input": {
                "branch": {
                    "branchName": "main",
                    "repositoryNameWithOwner": "owner/repo",
                },
                "expectedHeadOid": HEAD,
                "fileChanges": {
                    "additions": [
                        {"contents": "aGVsbG8K", "path": "a.txt"},
                        {"contents": "AP8gYmluYXJ5", "path": "dir/bin"},
                    ],
                    "deletions": [{"path": "old.txt"}],
                },
                "message": {"headline": "message"},
            },
        },
    }


def test_build_payload_commit_body() -> None:
    """Send the commit body when one is given."""
    inputs = replace(INPUTS, commit_body="body\n\nmore")

    payload = build_payload(inputs, Changes((), ()), HEAD)

    assert payload_input(payload)["message"] == {
        "body": "body\n\nmore",
        "headline": "message",
    }


def test_build_payload_no_changes() -> None:
    """Send empty file changes for an empty commit."""
    payload = build_payload(INPUTS, Changes((), ()), HEAD)

    assert payload_input(payload)["fileChanges"] == {"additions": [], "deletions": []}


def test_build_payload_is_json() -> None:
    """Build a payload that serializes to JSON."""
    changes = Changes(
        additions=(Addition(contents=b"\x00\xff binary", path="bin"),), deletions=()
    )

    json.dumps(build_payload(INPUTS, changes, HEAD))


def test_parse_response() -> None:
    """Return the created commit."""
    assert parse_response(json.dumps(SUCCESS).encode()) == Commit(
        sha="c" * 40, url="https://github.com/owner/repo/commit/c"
    )


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        pytest.param(
            [{"type": "STALE_DATA", "message": "Expected branch to point to x"}],
            "GraphQL request failed: Expected branch to point to x$",
            id="one",
        ),
        pytest.param(
            [{"message": "first"}, {"message": "second"}],
            "GraphQL request failed: first; second$",
            id="several",
        ),
        pytest.param(
            [{"type": "NOT_FOUND"}],
            "GraphQL request failed: .*NOT_FOUND",
            id="no-message",
        ),
    ],
)
def test_parse_response_errors(errors: list[dict[str, str]], expected: str) -> None:
    """Raise with the error messages from the response."""
    body = json.dumps({"data": {"createCommitOnBranch": None}, "errors": errors})

    with pytest.raises(ActionError, match=expected):
        parse_response(body.encode())


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(b"<html>", "not JSON", id="not-json"),
        pytest.param(b"[]", "not an object", id="list"),
        pytest.param(b"{}", "has no commit", id="no-data"),
        pytest.param(
            b'{"data": {"createCommitOnBranch": null}}', "has no commit", id="null"
        ),
        pytest.param(
            b'{"data": {"createCommitOnBranch": {"commit": {"oid": "c"}}}}',
            "has no commit",
            id="no-url",
        ),
    ],
)
def test_parse_response_invalid(body: bytes, expected: str) -> None:
    """Raise when the response has no commit."""
    with pytest.raises(ActionError, match=expected):
        parse_response(body)


def test_post_graphql(server: tuple[str, Reply]) -> None:
    """Post the payload as JSON with the token and return the response."""
    url, reply = server

    assert post_graphql(url, "secret", PAYLOAD) == reply.body

    (received,) = reply.received
    assert received.method == "POST"
    assert json.loads(received.body) == PAYLOAD
    assert received.headers["Authorization"] == "Bearer secret"
    assert received.headers["Content-Type"] == "application/json"
    assert received.headers["User-Agent"] == "gh-commit-action"


def test_post_graphql_http_error(server: tuple[str, Reply]) -> None:
    """Raise with the status and body of an HTTP error."""
    url, reply = server
    reply.status = 401
    reply.body = b'{"message": "Bad credentials"}'

    with pytest.raises(ActionError, match=r"HTTP 401: .*Bad credentials"):
        post_graphql(url, "secret", PAYLOAD)


def test_post_graphql_unreachable() -> None:
    """Raise when the server cannot be reached."""
    closed = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    url = f"http://127.0.0.1:{closed.server_port}/graphql"
    closed.server_close()

    with pytest.raises(ActionError, match="GraphQL request failed: "):
        post_graphql(url, "secret", PAYLOAD)


def test_post_graphql_timeout(
    server: tuple[str, Reply], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raise when the server does not answer in time."""
    url, reply = server
    reply.delay = 0.5
    monkeypatch.setattr(github, "REQUEST_TIMEOUT_SECONDS", 0.1)

    with pytest.raises(ActionError, match="timed out"):
        post_graphql(url, "secret", PAYLOAD)
