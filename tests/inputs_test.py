"""Tests for commit.inputs."""

from typing import TYPE_CHECKING

import pytest

from commit.errors import ActionError
from commit.git import run_git
from commit.inputs import (
    Inputs,
    get_input,
    get_variable,
    parse_boolean,
    parse_file_patterns,
    read_inputs,
    resolve_path,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """Return the environment the runner sets, with every input given."""
    run_git(tmp_path, "init", "--quiet")
    return {
        "GITHUB_GRAPHQL_URL": "https://api.github.com/graphql",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_WORKSPACE": str(tmp_path),
        "INPUT_ALLOW-EMPTY": "false",
        "INPUT_BRANCH": "main",
        "INPUT_COMMIT-BODY": "body",
        "INPUT_COMMIT-MESSAGE": "message",
        "INPUT_FILE-PATTERN": ".",
        "INPUT_PATH": ".",
        "INPUT_REPOSITORY": "owner/repo",
        "INPUT_TOKEN": "token",
    }


def test_read_inputs_parses_runner_environment(env: dict[str, str], tmp_path: Path) -> None:
    """Read every input and runner variable."""
    assert read_inputs(env) == Inputs(
        allow_empty=False,
        branch="main",
        commit_body="body",
        commit_message="message",
        file_patterns=(".",),
        graphql_url="https://api.github.com/graphql",
        output_file=tmp_path / "output",
        path=tmp_path.resolve(),
        repository="owner/repo",
        token="token",  # noqa: S106
    )


def test_optional_inputs_missing(env: dict[str, str]) -> None:
    """Default allow-empty to false and commit-body to empty."""
    del env["INPUT_ALLOW-EMPTY"], env["INPUT_COMMIT-BODY"]

    inputs = read_inputs(env)

    assert inputs.allow_empty is False
    assert inputs.commit_body == ""


@pytest.mark.parametrize("name", ["branch", "commit-message", "path", "repository", "token"])
@pytest.mark.parametrize("value", [None, "", "  "])
def test_required_input_missing(env: dict[str, str], name: str, value: str | None) -> None:
    """Raise when a required input is missing or blank."""
    key = f"INPUT_{name.upper()}"
    if value is None:
        del env[key]
    else:
        env[key] = value

    with pytest.raises(ActionError, match=f"Input '{name}' is required"):
        read_inputs(env)


@pytest.mark.parametrize("name", ["GITHUB_GRAPHQL_URL", "GITHUB_OUTPUT", "GITHUB_WORKSPACE"])
def test_runner_variable_missing(env: dict[str, str], name: str) -> None:
    """Raise when a variable the runner sets is missing."""
    del env[name]

    with pytest.raises(ActionError, match=f"{name} is not set"):
        read_inputs(env)


@pytest.mark.parametrize("separator", ["\n", "\r", "\r\n"])
def test_multiline_commit_message_is_rejected(env: dict[str, str], separator: str) -> None:
    """Raise when the commit message has more than one line."""
    env["INPUT_COMMIT-MESSAGE"] = f"headline{separator}body"

    with pytest.raises(ActionError, match="must be one line"):
        read_inputs(env)


def test_graphql_url_not_https(env: dict[str, str]) -> None:
    """Raise when the GraphQL URL is not https."""
    env["GITHUB_GRAPHQL_URL"] = "http://api.github.com/graphql"

    with pytest.raises(ActionError, match="must use https"):
        read_inputs(env)


@pytest.mark.parametrize("repository", ["owner/repo", "my-org/my.repo_1"])
def test_valid_repository(env: dict[str, str], repository: str) -> None:
    """Accept owner/name repositories."""
    env["INPUT_REPOSITORY"] = repository

    assert read_inputs(env).repository == repository


@pytest.mark.parametrize(
    "repository", ["repo", "owner/", "/repo", "owner/repo/extra", "own er/repo"]
)
def test_invalid_repository(env: dict[str, str], repository: str) -> None:
    """Raise when the repository is not owner/name."""
    env["INPUT_REPOSITORY"] = repository

    with pytest.raises(ActionError, match="must be 'owner/name'"):
        read_inputs(env)


def test_get_input_strips_surrounding_whitespace(env: dict[str, str]) -> None:
    """Read a hyphenated input and strip surrounding whitespace."""
    env["INPUT_COMMIT-MESSAGE"] = "  message \n"

    assert get_input(env, "commit-message") == "message"


def test_get_input_missing() -> None:
    """Return an empty string for a missing optional input."""
    assert get_input({}, "commit-body") == ""


def test_get_variable_reads_runner_environment() -> None:
    """Return a variable set by the runner."""
    assert get_variable({"GITHUB_OUTPUT": "/output"}, "GITHUB_OUTPUT") == "/output"


def test_get_variable_empty() -> None:
    """Raise when the variable is empty."""
    with pytest.raises(ActionError, match="GITHUB_OUTPUT is not set"):
        get_variable({"GITHUB_OUTPUT": ""}, "GITHUB_OUTPUT")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("true", True),
        ("True", True),
        ("TRUE", True),
        ("false", False),
        ("False", False),
    ],
)
def test_parse_boolean_is_case_insensitive(value: str, *, expected: bool) -> None:
    """Parse true and false in any case."""
    assert parse_boolean("allow-empty", value) is expected


@pytest.mark.parametrize("value", ["", "yes", "1", "on"])
def test_parse_boolean_invalid(value: str) -> None:
    """Raise on anything other than true or false."""
    with pytest.raises(ActionError, match="'allow-empty' must be true or false"):
        parse_boolean("allow-empty", value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(".", (".",), id="single"),
        pytest.param("app/*.go\ndocs/**", ("app/*.go", "docs/**"), id="several"),
        pytest.param(
            "\n  docs/**  \n\n:!docs/drafts/**\n",
            ("docs/**", ":!docs/drafts/**"),
            id="blank-lines-and-spaces",
        ),
    ],
)
def test_parse_file_patterns_skips_blank_lines(value: str, expected: tuple[str, ...]) -> None:
    """Split the input into one pathspec per non-empty line."""
    assert parse_file_patterns(value) == expected


@pytest.mark.parametrize("value", ["", "\n  \n"])
def test_parse_file_patterns_empty(value: str) -> None:
    """Raise when no pathspec is given."""
    with pytest.raises(ActionError, match="has no pathspecs"):
        parse_file_patterns(value)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param(".", "", id="workspace"),
        pytest.param("repo", "repo", id="subdirectory"),
        pytest.param("repo/../other", "other", id="normalized"),
    ],
)
def test_resolve_path_accepts_repository_roots_in_workspace(
    tmp_path: Path, path: str, expected: str
) -> None:
    """Accept a repository root anywhere inside the workspace."""
    run_git(tmp_path, "init", "--quiet", expected or ".")
    assert resolve_path(str(tmp_path), path) == (tmp_path / expected).resolve()


def test_reject_subdirectory(env: dict[str, str], tmp_path: Path) -> None:
    """Reject a path inside the checkout during input validation."""
    (tmp_path / "src").mkdir()
    env["INPUT_PATH"] = "src"

    with pytest.raises(ActionError, match="must point to the repository root"):
        read_inputs(env)


@pytest.mark.parametrize("path", ["..", "../other", "repo/../..", "/etc"])
def test_resolve_path_outside_workspace(tmp_path: Path, path: str) -> None:
    """Raise when the path points outside the workspace."""
    with pytest.raises(ActionError, match="must be inside the workspace"):
        resolve_path(str(tmp_path), path)
