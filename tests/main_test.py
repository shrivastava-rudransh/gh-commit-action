"""Tests for commit.__main__."""

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

import commit.__main__ as entry
from commit.errors import ActionError
from commit.git import FileAddition, FileChanges
from commit.github import Commit

if TYPE_CHECKING:
    from collections.abc import Callable

    from commit.inputs import Inputs

COMMIT = Commit(sha="c" * 40, url="https://github.com/owner/repo/commit/ccc")
NO_CHANGES = FileChanges(additions=(), deletions=())
ONE_CHANGE = FileChanges(additions=(FileAddition(contents=b"a\n", path="a.txt"),), deletions=())
PAYLOAD = {"query": "mutation"}
RESPONSE = b"response"


class MockAction:
    """Fakes for every step main calls, recording what they receive."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, inputs: Inputs, head_sha: str) -> None:
        """Initialize the fakes."""
        self.calls: dict[str, tuple[Any, ...]] = {}
        self.failing: str | None = None
        self.results: dict[str, object] = {
            "build_payload": PAYLOAD,
            "get_git_changes": ONE_CHANGE,
            "get_head_sha": head_sha,
            "parse_response": COMMIT,
            "send_graphql_request": RESPONSE,
            "read_inputs": inputs,
            "write_outputs": None,
        }
        for name in self.results:
            monkeypatch.setattr(entry, name, self.fake(name))

    def fake(self, name: str) -> Callable[..., object]:
        """Return a fake step that records its arguments."""

        def call(*args) -> object:  # type: ignore[no-untyped-def]  # noqa: ANN002
            self.calls[name] = args
            if name == self.failing:
                message = f"{name} failed"
                raise ActionError(message)
            return self.results[name]

        return call


@pytest.fixture
def action(monkeypatch: pytest.MonkeyPatch, inputs: Inputs, head_sha: str) -> MockAction:
    """Replace every step main calls with a fake."""
    return MockAction(monkeypatch, inputs, head_sha)


def test_commit_changes_and_write_outputs(
    inputs: Inputs, head_sha: str, action: MockAction, capsys: pytest.CaptureFixture[str]
) -> None:
    """Commit the changes and write the outputs."""
    assert entry.main() == 0

    assert action.calls["get_git_changes"] == (inputs.path, inputs.file_patterns)
    assert action.calls["get_head_sha"] == (inputs.path,)
    assert action.calls["build_payload"] == (inputs, ONE_CHANGE, head_sha)
    assert action.calls["send_graphql_request"] == (inputs.graphql_url, inputs.token, PAYLOAD)
    assert action.calls["parse_response"] == (RESPONSE,)
    assert action.calls["write_outputs"] == (inputs.output_file, COMMIT)
    assert capsys.readouterr().out == f"Created commit {COMMIT.url}\n"


def test_no_changes_skips_commit_and_outputs(
    action: MockAction, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit without a commit when nothing changed."""
    action.results["get_git_changes"] = NO_CHANGES

    assert entry.main() == 0

    assert "send_graphql_request" not in action.calls
    assert "write_outputs" not in action.calls
    assert capsys.readouterr().out == "No changes to commit\n"


def test_allow_empty_creates_commit_without_changes(inputs: Inputs, action: MockAction) -> None:
    """Commit without changes when allow-empty is true."""
    action.results["get_git_changes"] = NO_CHANGES
    action.results["read_inputs"] = replace(inputs, allow_empty=True)

    assert entry.main() == 0

    assert action.calls["build_payload"][1] == NO_CHANGES
    assert action.calls["write_outputs"] == (inputs.output_file, COMMIT)


@pytest.mark.parametrize(
    "step",
    [
        "read_inputs",
        "get_git_changes",
        "get_head_sha",
        "build_payload",
        "send_graphql_request",
        "parse_response",
        "write_outputs",
    ],
)
def test_failed_step_reports_error_annotation(
    action: MockAction, capsys: pytest.CaptureFixture[str], step: str
) -> None:
    """Report an error annotation and exit 1 when a step fails."""
    action.failing = step

    assert entry.main() == 1

    assert capsys.readouterr().out == f"::error::{step} failed\n"


def test_error_stops_later_steps(action: MockAction) -> None:
    """Skip the steps after a failing one."""
    action.failing = "send_graphql_request"

    entry.main()

    assert "parse_response" not in action.calls
    assert "write_outputs" not in action.calls


@pytest.mark.usefixtures("action")
def test_error_message_escaped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Escape a multi-line error so the annotation keeps every line."""

    def fail(*_args) -> None:  # type: ignore[no-untyped-def]  # noqa: ANN002
        message = "git failed: 100%\nfatal: bad"
        raise ActionError(message)

    monkeypatch.setattr(entry, "get_git_changes", fail)

    assert entry.main() == 1

    assert capsys.readouterr().out == "::error::git failed: 100%25%0Afatal: bad\n"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        pytest.param("plain", "plain", id="plain"),
        pytest.param("100%", "100%25", id="percent"),
        pytest.param("a\nb", "a%0Ab", id="newline"),
        pytest.param("a\r\nb", "a%0D%0Ab", id="carriage-return"),
        pytest.param("%0A", "%250A", id="already-encoded"),
    ],
)
def test_escape_workflow_message(message: str, expected: str) -> None:
    """Encode the characters workflow commands reserve."""
    assert entry.escape_workflow_message(message) == expected


def test_log_writes_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    """Write the message as one line to standard output."""
    entry.log("hello")

    assert capsys.readouterr().out == "hello\n"
