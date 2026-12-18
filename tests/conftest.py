"""Shared action fixtures."""

from pathlib import Path

import pytest

from commit.inputs import Inputs


@pytest.fixture
def head_sha() -> str:
    """Return the expected branch head."""
    return "h" * 40


@pytest.fixture
def inputs() -> Inputs:
    """Return validated inputs for the test repository."""
    return Inputs(
        allow_empty=False,
        branch="main",
        commit_body="",
        commit_message="message",
        file_patterns=(".",),
        graphql_url="https://api.github.com/graphql",
        output_file=Path("output"),
        path=Path("repo"),
        repository="owner/repo",
        token="token",  # noqa: S106
    )
