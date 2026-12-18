"""Tests for commit.github."""

import json
import threading
import time
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from commit import github
from commit.errors import ActionError
from commit.git import FileAddition, FileChanges
from commit.github import (
    MUTATION,
    Commit,
    build_payload,
    parse_response,
    send_graphql_request,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from commit.inputs import Inputs

PAYLOAD: dict[str, object] = {"query": "mutation", "variables": {}}
SUCCESS = {
    "data": {
        "createCommitOnBranch": {
            "commit": {"oid": "c" * 40, "url": "https://github.com/owner/repo/commit/c"}
        }
    }
}


@dataclass
class ReceivedRequest:
    """Request received by the fake GraphQL server."""

    body: bytes
    headers: dict[str, str]
    method: str


@dataclass
class ServerResponse:
    """Response the fake GraphQL server sends."""

    body: bytes = json.dumps(SUCCESS).encode()
    delay: float = 0
    received: list[ReceivedRequest] = field(default_factory=list)
    status: int = 200


@pytest.fixture
def server() -> Iterator[tuple[str, ServerResponse]]:
    """Run a local GraphQL server and yield its URL and reply settings."""
    reply = ServerResponse()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            reply.received.append(
                ReceivedRequest(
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

        def log_message(self, *_args) -> None:  # type: ignore[no-untyped-def]  # noqa: ANN002
            """Keep test output clean."""

    http_server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(daemon=True, target=http_server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{http_server.server_port}/graphql", reply
    http_server.shutdown()
    http_server.server_close()


def payload_input(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the mutation input of a payload."""
    return payload["variables"]["input"]  # type: ignore[no-any-return]


def test_build_payload_includes_branch_head_files_and_message(
    inputs: Inputs, head_sha: str
) -> None:
    """Build the mutation with the branch, head, changes and message."""
    changes = FileChanges(
        additions=(
            FileAddition(contents=b"hello\n", path="a.txt"),
            FileAddition(contents=b"\x00\xff binary", path="dir/bin"),
        ),
        deletions=("old.txt",),
    )

    payload = build_payload(inputs, changes, head_sha)

    assert payload == {
        "query": MUTATION,
        "variables": {
            "input": {
                "branch": {
                    "branchName": "main",
                    "repositoryNameWithOwner": "owner/repo",
                },
                "expectedHeadOid": head_sha,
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


def test_build_payload_commit_body(inputs: Inputs, head_sha: str) -> None:
    """Send the commit body when one is given."""
    with_body = replace(inputs, commit_body="body\n\nmore")

    payload = build_payload(with_body, FileChanges((), ()), head_sha)

    assert payload_input(payload)["message"] == {
        "body": "body\n\nmore",
        "headline": "message",
    }


def test_build_payload_no_changes(inputs: Inputs, head_sha: str) -> None:
    """Send empty file changes for an empty commit."""
    payload = build_payload(inputs, FileChanges((), ()), head_sha)

    assert payload_input(payload)["fileChanges"] == {"additions": [], "deletions": []}


def test_build_payload_is_json(inputs: Inputs, head_sha: str) -> None:
    """Build a payload that serializes to JSON."""
    changes = FileChanges(
        additions=(FileAddition(contents=b"\x00\xff binary", path="bin"),), deletions=()
    )

    json.dumps(build_payload(inputs, changes, head_sha))


def test_parse_response_returns_created_commit() -> None:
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
        pytest.param(b"\xff", "not JSON", id="invalid-encoding"),
        pytest.param(b'{"errors": {"message": "bad"}}', "invalid errors", id="errors-object"),
        pytest.param(b'{"errors": ["bad"]}', "request failed: bad", id="string-error"),
        pytest.param(b'{"errors": [{"message":null}]}', "request failed", id="null-message"),
        pytest.param(b"<html>", "not JSON", id="not-json"),
        pytest.param(b"[]", "not an object", id="list"),
        pytest.param(b"{}", "has no commit", id="no-data"),
        pytest.param(b'{"data": {"createCommitOnBranch": null}}', "has no commit", id="null"),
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


@pytest.mark.parametrize("field", ["oid", "url"])
@pytest.mark.parametrize("value", [None, "", "   ", 123])
def test_parse_response_rejects_invalid_commit_fields(field: str, value: object) -> None:
    """Reject missing values before they can reach workflow outputs."""
    commit = {"oid": "c" * 40, "url": "https://github.com/owner/repo/commit/c", field: value}
    body = json.dumps({"data": {"createCommitOnBranch": {"commit": commit}}}).encode()

    with pytest.raises(ActionError, match="invalid commit SHA or URL"):
        parse_response(body)


def test_send_graphql_request_posts_authenticated_json(server: tuple[str, ServerResponse]) -> None:
    """Post the payload as JSON with the token and return the response."""
    url, reply = server

    assert send_graphql_request(url, "secret", PAYLOAD) == reply.body

    (received,) = reply.received
    assert received.method == "POST"
    assert json.loads(received.body) == PAYLOAD
    assert received.headers["Authorization"] == "Bearer secret"
    assert received.headers["Content-Type"] == "application/json"
    assert received.headers["User-Agent"] == "gh-commit-action"


def test_send_graphql_request_http_error(server: tuple[str, ServerResponse]) -> None:
    """Raise with the status and body of an HTTP error."""
    url, reply = server
    reply.status = 401
    reply.body = b'{"message": "Bad credentials"}'

    with pytest.raises(ActionError, match=r"HTTP 401: .*Bad credentials"):
        send_graphql_request(url, "secret", PAYLOAD)


def test_http_error_limits_response_body(server: tuple[str, ServerResponse]) -> None:
    """Truncate HTTP error details at the configured limit."""
    url, reply = server
    reply.status = 500
    reply.body = b"x" * github.ERROR_BODY_LIMIT + b"tail"

    with pytest.raises(ActionError, match="HTTP 500") as exc:
        send_graphql_request(url, "secret", PAYLOAD)

    assert "tail" not in str(exc.value)


def test_send_graphql_request_unreachable() -> None:
    """Raise when the server cannot be reached."""
    closed = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    url = f"http://127.0.0.1:{closed.server_port}/graphql"
    closed.server_close()

    with pytest.raises(ActionError, match="GraphQL request failed: "):
        send_graphql_request(url, "secret", PAYLOAD)


def test_send_graphql_request_timeout(
    server: tuple[str, ServerResponse], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raise when the server does not answer in time."""
    url, reply = server
    reply.delay = 0.5
    monkeypatch.setattr(github, "REQUEST_TIMEOUT_SECONDS", 0.1)

    with pytest.raises(ActionError, match="timed out"):
        send_graphql_request(url, "secret", PAYLOAD)
