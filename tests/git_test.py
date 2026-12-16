"""Tests for commit.git."""

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from commit.errors import ActionError
from commit.git import (
    Addition,
    Changes,
    check_unmerged,
    git_changes,
    git_head,
    parse_diff,
    read_blob,
    run_git,
)

if TYPE_CHECKING:
    from pathlib import Path

BLOB = "1" * 40
CONTENTS = b"contents\n"
EVERYTHING = (".",)
NO_BLOB = "0" * 40


def run(repo: Path, *args: str) -> str:
    """Run git in a test repository and return its output."""
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        check=True,
        cwd=repo,
        encoding="utf-8",
    ).stdout


def changed(
    repo: Path, patterns: tuple[str, ...] = EVERYTHING
) -> tuple[list[str], list[str]]:
    """Return the added and deleted paths that git_changes reports."""
    changes = git_changes(repo, patterns)
    return [addition.path for addition in changes.additions], list(changes.deletions)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create a repository with a.txt and dir/b.txt committed."""
    run(tmp_path, "init", "--quiet")
    run(tmp_path, "config", "maintenance.auto", "false")
    run(tmp_path, "config", "user.email", "test@example.com")
    run(tmp_path, "config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "b.txt").write_text("b\n")
    run(tmp_path, "add", ".")
    run(tmp_path, "commit", "--quiet", "--message", "initial")
    return tmp_path


@pytest.fixture
def conflict(repo: Path) -> Path:
    """Leave a.txt with merge conflicts in the repository."""
    run(repo, "checkout", "--quiet", "-b", "other")
    (repo / "a.txt").write_text("other\n")
    run(repo, "commit", "--quiet", "--all", "--message", "other")
    run(repo, "checkout", "--quiet", "-")
    (repo / "a.txt").write_text("main\n")
    run(repo, "commit", "--quiet", "--all", "--message", "main")
    subprocess.run(
        ["git", "merge", "other"], capture_output=True, check=False, cwd=repo
    )
    return repo


def test_check_unmerged_clean(repo: Path) -> None:
    """Pass when no path has merge conflicts."""
    check_unmerged(repo, EVERYTHING)


def test_check_unmerged_conflict(conflict: Path) -> None:
    """Raise and name each conflicted path once."""
    with pytest.raises(ActionError, match=r"merge conflicts: a\.txt$"):
        check_unmerged(conflict, EVERYTHING)


def test_check_unmerged_outside_pattern(conflict: Path) -> None:
    """Pass when the conflicted paths do not match the patterns."""
    check_unmerged(conflict, ("dir",))


def test_head(repo: Path) -> None:
    """Return the full SHA of HEAD without a trailing newline."""
    assert git_head(repo) == run(repo, "rev-parse", "HEAD").strip()


def test_head_follows_new_commit(repo: Path) -> None:
    """Return the SHA of the latest commit."""
    first = git_head(repo)
    run(repo, "commit", "--allow-empty", "--quiet", "--message", "second")

    assert git_head(repo) != first
    assert git_head(repo) == run(repo, "rev-parse", "HEAD").strip()


def test_head_without_commits(tmp_path: Path) -> None:
    """Raise when the repository has no commits."""
    run(tmp_path, "init", "--quiet")

    with pytest.raises(ActionError, match="git rev-parse failed"):
        git_head(tmp_path)


def test_head_not_a_repository(tmp_path: Path) -> None:
    """Raise when the directory is not a git repository."""
    with pytest.raises(ActionError, match="git rev-parse failed"):
        git_head(tmp_path)


def test_clean(repo: Path) -> None:
    """Report nothing for a clean working tree."""
    assert changed(repo) == ([], [])


def test_modified(repo: Path) -> None:
    """Report a modified file as an addition."""
    (repo / "a.txt").write_text("changed\n")

    assert changed(repo) == (["a.txt"], [])


def test_deleted(repo: Path) -> None:
    """Report a deleted file as a deletion."""
    (repo / "a.txt").unlink()

    assert changed(repo) == ([], ["a.txt"])


def test_type_change(repo: Path) -> None:
    """Report a file replaced by a symbolic link as an addition."""
    (repo / "a.txt").unlink()
    (repo / "a.txt").symlink_to("dir/b.txt")

    assert changed(repo) == (["a.txt"], [])


def test_untracked_in_new_directory(repo: Path) -> None:
    """Report each untracked file in a new directory."""
    (repo / "new").mkdir()
    (repo / "new" / "c.txt").write_text("c\n")

    assert changed(repo) == (["new/c.txt"], [])


def test_staged_new_file(repo: Path) -> None:
    """Report a staged new file as an addition."""
    (repo / "c.txt").write_text("c\n")
    run(repo, "add", "c.txt")

    assert changed(repo) == (["c.txt"], [])


def test_intent_to_add(repo: Path) -> None:
    """Report a file added with --intent-to-add as an addition."""
    (repo / "c.txt").write_text("c\n")
    run(repo, "add", "--intent-to-add", "c.txt")

    assert changed(repo) == (["c.txt"], [])


def test_staged_rename(repo: Path) -> None:
    """Report a staged rename as an addition and a deletion."""
    run(repo, "mv", "a.txt", "renamed.txt")

    assert changed(repo) == (["renamed.txt"], ["a.txt"])


def test_staged_rename_with_changes(repo: Path) -> None:
    """Report a changed staged rename as an addition and a deletion."""
    run(repo, "mv", "a.txt", "renamed.txt")
    (repo / "renamed.txt").write_text("changed\n")

    assert changed(repo) == (["renamed.txt"], ["a.txt"])


def test_unstaged_rename(repo: Path) -> None:
    """Report an unstaged rename as an addition and a deletion."""
    (repo / "a.txt").rename(repo / "renamed.txt")

    assert changed(repo) == (["renamed.txt"], ["a.txt"])


def test_added_then_deleted(repo: Path) -> None:
    """Report nothing for a staged new file that was then deleted."""
    (repo / "c.txt").write_text("c\n")
    run(repo, "add", "c.txt")
    (repo / "c.txt").unlink()

    assert changed(repo) == ([], [])


def test_modified_then_deleted(repo: Path) -> None:
    """Report a staged modification that was then deleted as a deletion."""
    (repo / "a.txt").write_text("changed\n")
    run(repo, "add", "a.txt")
    (repo / "a.txt").unlink()

    assert changed(repo) == ([], ["a.txt"])


def test_renamed_then_deleted(repo: Path) -> None:
    """Report a staged rename that was then deleted as a deletion."""
    run(repo, "mv", "a.txt", "renamed.txt")
    (repo / "renamed.txt").unlink()

    assert changed(repo) == ([], ["a.txt"])


def test_deleted_then_recreated(repo: Path) -> None:
    """Report a staged deletion that was then recreated as an addition."""
    run(repo, "rm", "--quiet", "a.txt")
    (repo / "a.txt").write_text("new\n")

    assert changed(repo) == (["a.txt"], [])


def test_rename_source_recreated(repo: Path) -> None:
    """Report a rename whose source was recreated as two additions."""
    run(repo, "mv", "a.txt", "renamed.txt")
    (repo / "a.txt").write_text("new\n")

    assert changed(repo) == (["a.txt", "renamed.txt"], [])


@pytest.mark.parametrize("key", ["diff.renames", "status.renames"])
def test_copies_configured(repo: Path, key: str) -> None:
    """Report a copy as an addition even when copy detection is configured."""
    run(repo, "config", key, "copies")
    (repo / "c.txt").write_text("a\n")
    (repo / "a.txt").write_text("a\nchanged\n")
    run(repo, "add", ".")

    assert changed(repo) == (["a.txt", "c.txt"], [])


def test_path_with_space(repo: Path) -> None:
    """Report a path with a space unquoted."""
    (repo / "with space.txt").write_text("s\n")

    assert changed(repo) == (["with space.txt"], [])


def test_ignored_file(repo: Path) -> None:
    """Leave out an ignored file, even when a pattern names it."""
    (repo / ".git" / "info" / "exclude").write_text("ignored.txt\n")
    (repo / "ignored.txt").write_text("i\n")

    assert changed(repo) == ([], [])
    assert changed(repo, ("ignored.txt",)) == ([], [])


@pytest.mark.parametrize("patterns", [("a.txt", "missing/*"), (".", ":!nested")])
def test_skip_unrelated_repository(repo: Path, patterns: tuple[str, ...]) -> None:
    """Skip an empty nested repository that would make git add --all fail."""
    run(repo, "init", "--quiet", "nested")
    (repo / "a.txt").write_text("changed\n")

    assert changed(repo, patterns) == (["a.txt"], [])


def test_pattern_additions_and_deletions(repo: Path) -> None:
    """Stage matching deletions and treat expanded filenames literally."""
    (repo / "dir/b.txt").unlink()
    name = "dir/[new]\nfile.txt"
    (repo / name).write_text("new\n")
    (repo / "dir/skip.txt").touch()

    assert changed(repo, ("dir/*.txt", ":!dir/skip.txt")) == ([name], ["dir/b.txt"])


def test_pattern_limits_changes(repo: Path) -> None:
    """Report only changes matching the pattern."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "dir" / "b.txt").write_text("changed\n")

    assert changed(repo, ("dir",)) == (["dir/b.txt"], [])


def test_exclude_pattern(repo: Path) -> None:
    """Leave out changes matching an exclude pattern."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "dir" / "b.txt").write_text("changed\n")

    assert changed(repo, (".", ":!dir")) == (["a.txt"], [])


def test_pattern_matching_nothing(repo: Path) -> None:
    """Report nothing when no path matches the pattern."""
    (repo / "a.txt").write_text("changed\n")

    assert changed(repo, ("missing/*",)) == ([], [])


def test_staged_change_outside_pattern(repo: Path) -> None:
    """Leave out a change staged by the user that the patterns do not match."""
    (repo / "a.txt").write_text("changed\n")
    run(repo, "add", "a.txt")

    assert changed(repo, ("dir",)) == ([], [])


def test_index_untouched(repo: Path) -> None:
    """Leave the repository index as it was."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "c.txt").write_text("c\n")
    before = run(repo, "status", "--porcelain=v1")

    git_changes(repo, EVERYTHING)

    assert run(repo, "status", "--porcelain=v1") == before


def test_merge_conflict(conflict: Path) -> None:
    """Raise when a matching path has merge conflicts."""
    with pytest.raises(ActionError, match=r"merge conflicts: a\.txt$"):
        git_changes(conflict, EVERYTHING)


def test_merge_conflict_outside_pattern(conflict: Path) -> None:
    """Ignore merge conflicts in paths the patterns do not match."""
    assert changed(conflict, ("dir",)) == ([], [])


def test_changes_not_a_repository(tmp_path: Path) -> None:
    """Raise when the directory is not a git repository."""
    with pytest.raises(ActionError, match="git ls-files failed"):
        git_changes(tmp_path, EVERYTHING)


def test_objects_untouched(repo: Path) -> None:
    """Leave the repository object database as it was."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "c.txt").write_text("c\n")
    objects = repo / ".git" / "objects"
    before = sorted(objects.rglob("*"))

    git_changes(repo, EVERYTHING)

    assert sorted(objects.rglob("*")) == before


def test_addition_contents(repo: Path) -> None:
    """Return the contents of an added file."""
    (repo / "a.txt").write_text("changed\n")

    (addition,) = git_changes(repo, EVERYTHING).additions

    assert addition.contents == b"changed\n"


def test_addition_contents_unchanged_blob(repo: Path) -> None:
    """Return the contents of a rename, whose blob is already committed."""
    run(repo, "mv", "a.txt", "renamed.txt")

    (addition,) = git_changes(repo, EVERYTHING).additions

    assert addition.contents == b"a\n"


def test_addition_contents_apply_git_attributes(repo: Path) -> None:
    """Return the contents git would commit, not the work tree bytes."""
    (repo / ".gitattributes").write_text("*.txt text eol=crlf\n")
    (repo / "a.txt").write_bytes(b"x\r\ny\r\n")

    (addition,) = git_changes(repo, ("a.txt",)).additions

    assert addition.contents == b"x\ny\n"


def test_read_blob(repo: Path) -> None:
    """Return the contents of a committed blob."""
    blob = run(repo, "rev-parse", "HEAD:a.txt").strip()

    assert read_blob(repo, blob) == b"a\n"


def test_read_blob_unknown(repo: Path) -> None:
    """Raise when the blob does not exist."""
    with pytest.raises(ActionError, match="git cat-file failed"):
        read_blob(repo, BLOB)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param(Changes(additions=(), deletions=()), True, id="nothing"),
        pytest.param(
            Changes(
                additions=(Addition(contents=CONTENTS, path="a.txt"),), deletions=()
            ),
            False,
            id="addition",
        ),
        pytest.param(Changes(additions=(), deletions=("a.txt",)), False, id="deletion"),
    ],
)
def test_is_empty(changes: Changes, *, expected: bool) -> None:
    """Report whether there are any changes."""
    assert changes.is_empty is expected


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        pytest.param("", Changes(additions=(), deletions=()), id="nothing"),
        pytest.param(
            f":000000 100644 {NO_BLOB} {BLOB} A\0c.txt\0",
            Changes(
                additions=(Addition(contents=CONTENTS, path="c.txt"),), deletions=()
            ),
            id="added",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0a.txt\0",
            Changes(
                additions=(Addition(contents=CONTENTS, path="a.txt"),), deletions=()
            ),
            id="modified",
        ),
        pytest.param(
            f":100644 120000 {BLOB} {BLOB} T\0a.txt\0",
            Changes(
                additions=(Addition(contents=CONTENTS, path="a.txt"),), deletions=()
            ),
            id="type-change",
        ),
        pytest.param(
            f":100644 000000 {BLOB} {NO_BLOB} D\0a.txt\0",
            Changes(additions=(), deletions=("a.txt",)),
            id="deleted",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0with space.txt\0",
            Changes(
                additions=(Addition(contents=CONTENTS, path="with space.txt"),),
                deletions=(),
            ),
            id="space",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0a.txt\0"
            f":100644 000000 {BLOB} {NO_BLOB} D\0dir/b.txt\0",
            Changes(
                additions=(Addition(contents=CONTENTS, path="a.txt"),),
                deletions=("dir/b.txt",),
            ),
            id="several",
        ),
    ],
)
def test_parse_diff(output: str, expected: Changes) -> None:
    """Map each diff entry to an addition or a deletion."""
    assert parse_diff(output, {BLOB: CONTENTS}.__getitem__) == expected


@pytest.mark.parametrize("status", ["C75", "R100", "U", "X"])
def test_parse_diff_unexpected_status(status: str) -> None:
    """Raise on a status that cannot be committed."""
    with pytest.raises(
        ActionError, match=rf"Unexpected git diff status {status} for a\.txt"
    ):
        parse_diff(f":100644 100644 {BLOB} {BLOB} {status}\0a.txt\0", bytes.fromhex)


def test_run_git(repo: Path) -> None:
    """Return the standard output as bytes."""
    assert run_git(repo, "ls-files") == b"a.txt\ndir/b.txt\n"


def test_run_git_env(repo: Path) -> None:
    """Pass extra environment variables to git."""
    env = {"GIT_INDEX_FILE": str(repo / ".git" / "missing-index")}

    assert run_git(repo, "ls-files", env=env) == b""


@pytest.mark.parametrize("name", ["missing", "a.txt"])
def test_run_git_invalid_directory(repo: Path, name: str) -> None:
    """Report a missing directory or a regular file as an action error."""
    path = repo / name
    with pytest.raises(ActionError, match="Cannot run git in") as exc:
        run_git(path, "ls-files")

    assert str(path) in str(exc.value)


def test_run_git_failure(repo: Path) -> None:
    """Raise with git's error message when git fails."""
    with pytest.raises(ActionError, match=r"git rev-parse failed: fatal: .*missing"):
        run_git(repo, "rev-parse", "missing")


def test_run_git_not_installed(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Raise when git is not installed."""
    monkeypatch.setattr(shutil, "which", lambda _name: None)

    with pytest.raises(ActionError, match="git is not installed"):
        run_git(repo, "ls-files")


def test_sparse_checkout(repo: Path) -> None:
    """Skip paths outside the checkout while preserving real deletions."""
    run(repo, "sparse-checkout", "set", "--cone")
    assert not (repo / "dir/b.txt").exists()
    (repo / "a.txt").unlink()
    (repo / "new.txt").touch()

    assert changed(repo, ("*.txt", "dir/*")) == (["new.txt"], ["a.txt"])
    assert changed(repo, ("dir/*",)) == ([], [])
