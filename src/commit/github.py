"""GitHub GraphQL API access."""

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING

from commit.errors import ActionError

if TYPE_CHECKING:
    from commit.git import FileChanges
    from commit.inputs import Inputs

type Payload = dict[str, object]

ERROR_BODY_LIMIT = 1000
MUTATION = """
mutation ($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) {
    commit {
      oid
      url
    }
  }
}
"""
REQUEST_TIMEOUT_SECONDS = 60
USER_AGENT = "gh-commit-action"


@dataclass(frozen=True)
class Commit:
    """Commit created through the API."""

    sha: str
    url: str


def build_payload(
    inputs: Inputs,
    changes: FileChanges,
    head_sha: str,
) -> Payload:
    """Build the createCommitOnBranch request body.

    Args:
        inputs (Inputs): The validated action inputs.
        changes (FileChanges): The paths to add and delete.
        head_sha (str): The expected SHA of the branch head.

    Returns:
        Payload: The GraphQL request body.

    """
    message = {"headline": inputs.commit_message}
    if inputs.commit_body:
        message["body"] = inputs.commit_body

    return {
        "query": MUTATION,
        "variables": {
            "input": {
                "branch": {
                    "branchName": inputs.branch,
                    "repositoryNameWithOwner": inputs.repository,
                },
                "expectedHeadOid": head_sha,
                "fileChanges": {
                    "additions": [
                        {
                            "contents": base64.b64encode(addition.contents).decode(),
                            "path": addition.path,
                        }
                        for addition in changes.additions
                    ],
                    "deletions": [{"path": path} for path in changes.deletions],
                },
                "message": message,
            },
        },
    }


def parse_response(body: bytes) -> Commit:
    """Parse the created commit from a GraphQL response.

    Args:
        body (bytes): The response body.

    Returns:
        Commit: The created commit.

    Raises:
        ActionError: If the response contains errors or no commit.

    """
    try:
        response = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        message = f"GraphQL response is not JSON: {body[:ERROR_BODY_LIMIT]!r}"
        raise ActionError(message) from error

    if not isinstance(response, dict):
        message = f"GraphQL response is not an object: {body[:ERROR_BODY_LIMIT]!r}"
        raise ActionError(message)

    errors = response.get("errors", [])
    if not isinstance(errors, list):
        message = "GraphQL response has an invalid errors field"
        raise ActionError(message)

    if errors:
        messages = [
            str(error.get("message") or error) if isinstance(error, dict) else str(error)
            for error in errors
        ]
        message = f"GraphQL request failed: {'; '.join(messages)}"
        raise ActionError(message)

    try:
        commit = response["data"]["createCommitOnBranch"]["commit"]
        sha, url = commit["oid"], commit["url"]
    except (KeyError, TypeError) as error:
        message = f"GraphQL response has no commit: {body[:ERROR_BODY_LIMIT]!r}"
        raise ActionError(message) from error

    if not all(isinstance(value, str) and value.strip() for value in (sha, url)):
        message = "GraphQL response has an invalid commit SHA or URL"
        raise ActionError(message)

    return Commit(sha=sha, url=url)


def send_graphql_request(url: str, token: str, payload: Payload) -> bytes:
    """Send a GraphQL request.

    Args:
        url (str): The GraphQL endpoint.
        token (str): The API token.
        payload (Payload): The request body.

    Returns:
        bytes: The response body.

    Raises:
        ActionError: If the request fails or times out.

    """
    request = urllib.request.Request(  # noqa: S310 - https is checked in read_inputs
        url,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(  # noqa: S310 - https is checked in read_inputs
            request, timeout=REQUEST_TIMEOUT_SECONDS
        ) as response:
            body: bytes = response.read()
    except urllib.error.HTTPError as error:
        message = (
            f"GraphQL request failed with HTTP {error.code}: {error.read(ERROR_BODY_LIMIT)!r}"
        )
        raise ActionError(message) from error
    except urllib.error.URLError as error:
        message = f"GraphQL request failed: {error.reason}"
        raise ActionError(message) from error
    except TimeoutError as error:
        message = "GraphQL request timed out"
        raise ActionError(message) from error

    return body
