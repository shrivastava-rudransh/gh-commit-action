"""Action entry point."""

import os
import sys

from commit.errors import ActionError
from commit.git import get_git_changes, get_head_sha
from commit.github import build_payload, parse_response, send_graphql_request
from commit.inputs import read_inputs
from commit.outputs import write_outputs


def escape_workflow_message(message: str) -> str:
    """Escape a message for a workflow command.

    Args:
        message (str): The message to escape.

    Returns:
        str: The message with %, CR and LF encoded.

    """
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def log(message: str) -> None:
    """Write a line to the job log.

    Args:
        message (str): The line to write.

    """
    sys.stdout.write(f"{message}\n")


def main() -> int:
    """Run the action.

    Returns:
        int: The process exit code.

    """
    try:
        inputs = read_inputs(os.environ)
        changes = get_git_changes(inputs.path, inputs.file_patterns)
        if changes.is_empty and not inputs.allow_empty:
            log("No changes to commit")
            return 0

        payload = build_payload(inputs, changes, get_head_sha(inputs.path))
        commit = parse_response(send_graphql_request(inputs.graphql_url, inputs.token, payload))
        write_outputs(inputs.output_file, commit)
    except ActionError as error:
        log(f"::error::{escape_workflow_message(str(error))}")
        return 1

    log(f"Created commit {commit.url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
