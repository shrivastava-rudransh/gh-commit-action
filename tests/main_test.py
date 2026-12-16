"""Tests for gh_commit.__main__."""

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

import gh_commit.__main__ as entry
from gh_commit.errors import ActionError
from gh_commit.git import Addition, Changes
from gh_commit.github import Commit
from gh_commit.inputs import Inputs

if TYPE_CHECKING:
    from collections.abc import Callable

COMMIT = Commit(sha="c" * 40, url="https://github.com/owner/repo/commit/ccc")
HEAD = "h" * 40
INPUTS = Inputs(
    allow_empty=False,
    branch="main",
    commit_body="",
    commit_message="message",
    file_patterns=(".",),
    graphql_url="https://api.github.com/graphql",
    output_file=Path("output"),
    path=Path("/repo"),
    repository="owner/repo",
    token="token",
)
NO_CHANGES = Changes(additions=(), deletions=())
ONE_CHANGE = Changes(additions=(Addition(contents=b"a\n", path="a.txt"),), deletions=())
PAYLOAD = {"query": "mutation"}
RESPONSE = b"response"


class Action:
    """Fakes for every step main calls, recording what they receive."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Initialize the fakes."""
        self.calls: dict[str, tuple[Any, ...]] = {}
        self.failing: str | None = None
        self.results: dict[str, object] = {
            "build_payload": PAYLOAD,
            "git_changes": ONE_CHANGE,
            "git_head": HEAD,
            "parse_response": COMMIT,
            "post_graphql": RESPONSE,
            "read_inputs": INPUTS,
            "write_outputs": None,
        }
        for name in self.results:
            monkeypatch.setattr(entry, name, self.fake(name))

    def fake(self, name: str) -> Callable[..., object]:
        """Return a fake step that records its arguments."""

        def call(*args: object) -> object:
            self.calls[name] = args
            if name == self.failing:
                raise ActionError(f"{name} failed")
            return self.results[name]

        return call


@pytest.fixture
def action(monkeypatch: pytest.MonkeyPatch) -> Action:
    """Replace every step main calls with a fake."""
    return Action(monkeypatch)


def test_commit(action: Action, capsys: pytest.CaptureFixture[str]) -> None:
    """Commit the changes and write the outputs."""
    assert entry.main() == 0

    assert action.calls["git_changes"] == (INPUTS.path, INPUTS.file_patterns)
    assert action.calls["git_head"] == (INPUTS.path,)
    assert action.calls["build_payload"] == (INPUTS, ONE_CHANGE, HEAD)
    assert action.calls["post_graphql"] == (INPUTS.graphql_url, INPUTS.token, PAYLOAD)
    assert action.calls["parse_response"] == (RESPONSE,)
    assert action.calls["write_outputs"] == (INPUTS.output_file, COMMIT)
    assert capsys.readouterr().out == f"Created commit {COMMIT.url}\n"


def test_no_changes(action: Action, capsys: pytest.CaptureFixture[str]) -> None:
    """Exit without a commit when nothing changed."""
    action.results["git_changes"] = NO_CHANGES

    assert entry.main() == 0

    assert "post_graphql" not in action.calls
    assert "write_outputs" not in action.calls
    assert capsys.readouterr().out == "No changes to commit\n"


def test_no_changes_allow_empty(action: Action) -> None:
    """Commit without changes when allow-empty is true."""
    action.results["git_changes"] = NO_CHANGES
    action.results["read_inputs"] = replace(INPUTS, allow_empty=True)

    assert entry.main() == 0

    assert action.calls["build_payload"][1] == NO_CHANGES
    assert action.calls["write_outputs"] == (INPUTS.output_file, COMMIT)


@pytest.mark.parametrize(
    "step",
    [
        "read_inputs",
        "git_changes",
        "git_head",
        "build_payload",
        "post_graphql",
        "parse_response",
        "write_outputs",
    ],
)
def test_error(action: Action, capsys: pytest.CaptureFixture[str], step: str) -> None:
    """Report an error annotation and exit 1 when a step fails."""
    action.failing = step

    assert entry.main() == 1

    assert capsys.readouterr().out == f"::error::{step} failed\n"


def test_error_stops_later_steps(action: Action) -> None:
    """Skip the steps after a failing one."""
    action.failing = "post_graphql"

    entry.main()

    assert "parse_response" not in action.calls
    assert "write_outputs" not in action.calls


@pytest.mark.usefixtures("action")
def test_error_message_escaped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Escape a multi-line error so the annotation keeps every line."""

    def fail(*_args: object) -> None:
        raise ActionError("git failed: 100%\nfatal: bad")

    monkeypatch.setattr(entry, "git_changes", fail)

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
def test_escape(message: str, expected: str) -> None:
    """Encode the characters workflow commands reserve."""
    assert entry.escape(message) == expected


def test_log(capsys: pytest.CaptureFixture[str]) -> None:
    """Write the message as one line to standard output."""
    entry.log("hello")

    assert capsys.readouterr().out == "hello\n"
