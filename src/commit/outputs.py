"""Action outputs."""

from typing import TYPE_CHECKING

from commit.errors import ActionError

if TYPE_CHECKING:
    from pathlib import Path

    from commit.github import Commit


def write_outputs(output_file: Path, commit: Commit) -> None:
    """Write the commit outputs.

    Args:
        output_file (Path): The GitHub output file.
        commit (Commit): The created commit.

    Raises:
        ActionError: If the output file cannot be written.

    """
    try:
        with output_file.open("a", encoding="utf-8") as file:
            file.write(f"commit-sha={commit.sha}\ncommit-url={commit.url}\n")
    except OSError as error:
        message = f"Cannot write outputs to {output_file}: {error}"
        raise ActionError(message) from error
