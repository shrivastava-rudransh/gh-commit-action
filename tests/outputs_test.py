"""Tests for gh_commit.outputs."""

from typing import TYPE_CHECKING

import pytest

from gh_commit.errors import ActionError
from gh_commit.github import Commit
from gh_commit.outputs import write_outputs

if TYPE_CHECKING:
    from pathlib import Path

COMMIT = Commit(sha="c" * 40, url="https://github.com/owner/repo/commit/ccc")


def test_write_outputs(tmp_path: Path) -> None:
    """Write commit-sha and commit-url as name=value lines."""
    output = tmp_path / "output"

    write_outputs(output, COMMIT)

    assert output.read_text() == f"commit-sha={COMMIT.sha}\ncommit-url={COMMIT.url}\n"


def test_write_outputs_appends(tmp_path: Path) -> None:
    """Keep outputs written earlier in the job."""
    output = tmp_path / "output"
    output.write_text("other=value\n")

    write_outputs(output, COMMIT)

    assert output.read_text().startswith("other=value\ncommit-sha=")


def test_write_outputs_unwritable(tmp_path: Path) -> None:
    """Raise when the output file cannot be written."""
    with pytest.raises(ActionError, match="Cannot write outputs"):
        write_outputs(tmp_path / "missing" / "output", COMMIT)
