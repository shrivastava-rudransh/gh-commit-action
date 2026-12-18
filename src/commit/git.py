"""Git working tree access."""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING

from commit.errors import ActionError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

# https://git-scm.com/docs/git-diff-index#_raw_output_format
#   A   added
#   D   deleted
#   M   modified
#   T   file type changed
ADDITION_STATUSES = frozenset({"A", "M", "T"})
DELETED_STATUS = "D"


@dataclass(frozen=True)
class FileAddition:
    """File to add, with the contents git would commit."""

    contents: bytes
    path: str


@dataclass(frozen=True)
class FileChanges:
    """Changed paths relative to the repository root."""

    additions: tuple[FileAddition, ...]
    deletions: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        """Return whether there are no additions or deletions."""
        return not self.additions and not self.deletions


def check_merge_conflicts(path: Path, patterns: Sequence[str]) -> None:
    """Fail if a path matching the patterns has merge conflicts.

    Args:
        path (Path): The repository directory.
        patterns (Sequence[str]): The pathspecs to check.

    Raises:
        ActionError: If git fails or a path has merge conflicts.

    """
    output = decode_git_paths(run_git(path, "ls-files", "--unmerged", "-z", "--", *patterns))

    # "MODE BLOB STAGE\tPATH\0" per conflict stage, so a path repeats.
    conflicts = sorted({entry.split("\t", 1)[1] for entry in output.split("\0") if entry})
    if conflicts:
        message = f"Paths have merge conflicts: {', '.join(conflicts)}"
        raise ActionError(message)


def decode_git_paths(output: bytes) -> str:
    """Decode Git output containing filenames for the GraphQL request."""
    try:
        return output.decode()
    except UnicodeDecodeError as error:
        message = "Git filenames must be UTF-8 encoded"
        raise ActionError(message) from error


def get_git_changes(path: Path, patterns: Sequence[str]) -> FileChanges:
    """Return the working tree changes matching the patterns.

    Args:
        path (Path): The repository directory.
        patterns (Sequence[str]): The pathspecs limiting the changes.

    Returns:
        FileChanges: The changes relative to HEAD.

    Raises:
        ActionError: If git fails or a matching path has merge conflicts.

    """
    check_merge_conflicts(path, patterns)
    objects = run_git(path, "rev-parse", "--git-path", "objects").decode().strip()

    # Stage the work tree into a temporary index and object directory, so the
    # repository is left untouched, then diff that index against HEAD.
    with tempfile.TemporaryDirectory() as directory:
        temporary_path = Path(directory)
        objects_path = temporary_path / "objects"
        objects_path.mkdir()
        env = {
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str((path / objects).resolve()),
            "GIT_INDEX_FILE": str(temporary_path / "index"),
            "GIT_OBJECT_DIRECTORY": str(objects_path),
        }
        run_git(path, "read-tree", "HEAD", env=env)
        stage_changes(path, patterns, env)
        output = run_git(path, "diff-index", "--cached", "-z", "HEAD", "--", *patterns, env=env)
        return parse_diff(decode_git_paths(output), lambda blob: read_blob(path, blob, env=env))


def get_head_sha(path: Path) -> str:
    """Return the SHA of HEAD.

    Args:
        path (Path): The repository directory.

    Returns:
        str: The full commit SHA.

    Raises:
        ActionError: If git fails.

    """
    return run_git(path, "rev-parse", "HEAD").decode().strip()


def parse_diff(output: str, read: Callable[[str], bytes]) -> FileChanges:
    """Parse changes from git diff-index output.

    Args:
        output (str): The output of git diff-index -z.
        read (Callable[[str], bytes]): The reader of blob contents by object ID.

    Returns:
        FileChanges: The files to add and paths to delete.

    Raises:
        ActionError: If a change has an unexpected status.

    """
    additions: list[FileAddition] = []
    deletions: list[str] = []

    # ":SRC_MODE DST_MODE SRC_BLOB DST_BLOB STATUS\0PATH\0" per change, e.g.
    #  :100644 100644 7898192... b77b4eb... M\0a.txt\0
    # Blob IDs are 40 characters; they are shortened here.
    # Every field ends with \0, so the split leaves an empty string at the end.
    fields = output.split("\0")[:-1]
    for info, path in batched(fields, 2, strict=True):
        _, _, _, dst_blob, status = info.split(" ")
        if status == DELETED_STATUS:
            deletions.append(path)
        elif status in ADDITION_STATUSES:
            additions.append(FileAddition(contents=read(dst_blob), path=path))
        else:
            message = f"Unexpected git diff status {status} for {path}"
            raise ActionError(message)

    return FileChanges(additions=tuple(additions), deletions=tuple(deletions))


def read_blob(path: Path, blob: str, env: Mapping[str, str] | None = None) -> bytes:
    """Return the contents of a git blob.

    Args:
        path (Path): The repository directory.
        blob (str): The blob object ID.
        env (Mapping[str, str], optional): Environment variables to add.
            Defaults to none.

    Returns:
        bytes: The blob contents.

    Raises:
        ActionError: If git fails.

    """
    return run_git(path, "cat-file", "blob", blob, env=env)


def run_git(  # type: ignore[no-untyped-def]
    path: Path,
    *args,  # noqa: ANN002
    env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
) -> bytes:
    """Run git in a directory.

    Args:
        path (Path): The directory to run git in.
        *args: The git arguments.
        env (Mapping[str, str], optional): Environment variables to add.
            Defaults to none.
        stdin (bytes, optional): Data to send to Git on standard input.

    Returns:
        bytes: The standard output.

    Raises:
        ActionError: If git cannot start or exits with an error.

    """
    if (executable := shutil.which("git")) is None:
        message = "git is not installed"
        raise ActionError(message)

    try:
        result = subprocess.run(  # noqa: S603 - fixed git arguments, no shell
            [executable, "-c", f"safe.directory={path}", *args],
            capture_output=True,
            check=False,
            cwd=path,
            env={**os.environ, **env} if env else None,
            input=stdin,
        )
    except OSError as error:
        message = f"Cannot run git in {path}: {error}"
        raise ActionError(message) from error

    if result.returncode:
        stderr = result.stderr.decode(errors="replace").strip()
        message = f"git {args[0]} failed: {stderr}"
        raise ActionError(message)

    return result.stdout


def stage_changes(path: Path, patterns: Sequence[str], env: Mapping[str, str]) -> None:
    """Stage matching working tree changes in the temporary index.

    Args:
        path (Path): The repository directory.
        patterns (Sequence[str]): Git pathspecs to include or exclude.
        env (Mapping[str, str]): Temporary index and object directory settings.

    """
    if tuple(patterns) == (".",):
        run_git(path, "add", "--all", "--", ".", env=env)
        return

    # git add rejects unmatched patterns and explicitly named ignored files.
    paths = run_git(
        path,
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        *patterns,
        env=env,
    )

    if not paths:
        return

    sparse = run_git(path, "config", "--bool", "--default=false", "core.sparseCheckout")
    if sparse.strip() == b"true":
        paths = run_git(path, "sparse-checkout", "check-rules", "-z", stdin=paths)

    if paths:
        run_git(
            path,
            "--literal-pathspecs",
            "add",
            "--all",
            "--pathspec-from-file=-",
            "--pathspec-file-nul",
            env=env,
            stdin=paths,
        )
