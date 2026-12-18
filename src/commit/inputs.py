"""Action inputs."""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from commit.errors import ActionError
from commit.git import run_git

if TYPE_CHECKING:
    from collections.abc import Mapping

BOOLEANS = {"false": False, "true": True}
# GitHub owner and repository names: letters, digits, "-", "." and "_".
REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")


@dataclass(frozen=True)
class Inputs:
    """Validated action inputs and runner settings."""

    allow_empty: bool
    branch: str
    commit_body: str
    commit_message: str
    file_patterns: tuple[str, ...]
    graphql_url: str
    output_file: Path
    path: Path
    repository: str
    token: str


def get_input(env: Mapping[str, str], name: str, *, required: bool = False) -> str:
    """Return an action input.

    Args:
        env (Mapping[str, str]): The process environment.
        name (str): The input name, as in action.yaml.
        required (bool, optional): Whether the input must not be empty.
            Defaults to False.

    Returns:
        str: The input value without surrounding whitespace.

    Raises:
        ActionError: If the input is required and empty.

    """
    # The runner sets INPUT_<NAME>, uppercased, with hyphens kept.
    value = env.get(f"INPUT_{name.upper()}", "").strip()
    if required and not value:
        message = f"Input '{name}' is required"
        raise ActionError(message)

    return value


def get_variable(env: Mapping[str, str], name: str) -> str:
    """Return a variable set by the runner.

    Args:
        env (Mapping[str, str]): The process environment.
        name (str): The variable name.

    Returns:
        str: The variable value.

    Raises:
        ActionError: If the variable is not set.

    """
    if not (value := env.get(name, "")):
        message = f"{name} is not set; run this action in GitHub Actions"
        raise ActionError(message)

    return value


def parse_boolean(name: str, value: str) -> bool:
    """Parse a boolean input.

    Args:
        name (str): The input name.
        value (str): The input value, "true" or "false" in any case.

    Returns:
        bool: The parsed value.

    Raises:
        ActionError: If the value is neither "true" nor "false".

    """
    if (parsed := BOOLEANS.get(value.lower())) is None:
        message = f"Input '{name}' must be true or false, got '{value}'"
        raise ActionError(message)

    return parsed


def parse_file_patterns(value: str) -> tuple[str, ...]:
    """Parse the file-pattern input into pathspecs.

    Args:
        value (str): The file-pattern input, one pathspec per line.

    Returns:
        tuple[str, ...]: The non-empty pathspecs in input order.

    Raises:
        ActionError: If no pathspec is given.

    """
    patterns = tuple(pattern for line in value.splitlines() if (pattern := line.strip()))
    if not patterns:
        message = "Input 'file-pattern' has no pathspecs"
        raise ActionError(message)

    return patterns


def read_inputs(env: Mapping[str, str]) -> Inputs:
    """Read and validate the action inputs.

    Args:
        env (Mapping[str, str]): The process environment.

    Returns:
        Inputs: The validated inputs.

    Raises:
        ActionError: If an input is missing or invalid.

    """
    commit_message = get_input(env, "commit-message", required=True)
    if "\n" in commit_message or "\r" in commit_message:
        message = "Input 'commit-message' must be one line; use 'commit-body' for more"
        raise ActionError(message)

    graphql_url = get_variable(env, "GITHUB_GRAPHQL_URL")
    if not graphql_url.startswith("https://"):
        message = f"GITHUB_GRAPHQL_URL must use https, got '{graphql_url}'"
        raise ActionError(message)

    repository = get_input(env, "repository", required=True)
    if not REPOSITORY_PATTERN.fullmatch(repository):
        message = f"Input 'repository' must be 'owner/name', got '{repository}'"
        raise ActionError(message)

    return Inputs(
        allow_empty=parse_boolean("allow-empty", get_input(env, "allow-empty") or "false"),
        branch=get_input(env, "branch", required=True),
        commit_body=get_input(env, "commit-body"),
        commit_message=commit_message,
        file_patterns=parse_file_patterns(get_input(env, "file-pattern")),
        graphql_url=graphql_url,
        output_file=Path(get_variable(env, "GITHUB_OUTPUT")),
        path=resolve_path(
            get_variable(env, "GITHUB_WORKSPACE"),
            get_input(env, "path", required=True),
        ),
        repository=repository,
        token=get_input(env, "token", required=True),
    )


def resolve_path(workspace: str, path: str) -> Path:
    """Resolve the path input inside the workspace.

    Args:
        workspace (str): The workspace directory.
        path (str): The path input, relative to the workspace.

    Returns:
        Path: The absolute repository directory.

    Raises:
        ActionError: If the path is outside the workspace or isn't a repository root.

    """
    root = Path(workspace).resolve()
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        message = f"Input 'path' must be inside the workspace, got '{path}'"
        raise ActionError(message)

    toplevel = run_git(resolved, "rev-parse", "--show-toplevel").removesuffix(b"\n")
    if resolved != Path(os.fsdecode(toplevel)):
        message = f"Input 'path' must point to the repository root, got '{path}'"
        raise ActionError(message)

    return resolved
