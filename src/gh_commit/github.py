"""GitHub GraphQL API access."""

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gh_commit.errors import ActionError

if TYPE_CHECKING:
    from gh_commit.git import Changes
    from gh_commit.inputs import Inputs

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
    changes: Changes,
    head_sha: str,
) -> Payload:
    """Build the createCommitOnBranch request body.

    Args:
        inputs (Inputs): The validated action inputs.
        changes (Changes): The paths to add and delete.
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
    except json.JSONDecodeError as error:
        raise ActionError(
            f"GraphQL response is not JSON: {body[:ERROR_BODY_LIMIT]!r}"
        ) from error

    if not isinstance(response, dict):
        raise ActionError(
            f"GraphQL response is not an object: {body[:ERROR_BODY_LIMIT]!r}"
        )

    if errors := response.get("errors"):
        messages = (error.get("message", str(error)) for error in errors)
        raise ActionError(f"GraphQL request failed: {'; '.join(messages)}")

    try:
        commit = response["data"]["createCommitOnBranch"]["commit"]
        sha, url = commit["oid"], commit["url"]
    except (KeyError, TypeError) as error:
        raise ActionError(
            f"GraphQL response has no commit: {body[:ERROR_BODY_LIMIT]!r}"
        ) from error

    return Commit(sha=sha, url=url)


def post_graphql(url: str, token: str, payload: Payload) -> bytes:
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
        raise ActionError(
            f"GraphQL request failed with HTTP {error.code}: "
            f"{error.read()[:ERROR_BODY_LIMIT]!r}"
        ) from error
    except urllib.error.URLError as error:
        raise ActionError(f"GraphQL request failed: {error.reason}") from error
    except TimeoutError as error:
        raise ActionError("GraphQL request timed out") from error

    return body
