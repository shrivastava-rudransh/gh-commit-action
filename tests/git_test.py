"""Tests for commit.git."""

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from commit.errors import ActionError
from commit.git import (
    FileAddition,
    FileChanges,
    check_merge_conflicts,
    decode_git_paths,
    get_git_changes,
    get_head_sha,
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


def run_git_command(repo: Path, *args) -> str:  # type: ignore[no-untyped-def]  # noqa: ANN002
    """Run git in a test repository and return its output."""
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        capture_output=True,
        check=True,
        cwd=repo,
        encoding="utf-8",
    ).stdout


def get_changed_paths(
    repo: Path, patterns: tuple[str, ...] = EVERYTHING
) -> tuple[list[str], list[str]]:
    """Return the added and deleted paths that get_git_changes reports."""
    changes = get_git_changes(repo, patterns)
    return [addition.path for addition in changes.additions], list(changes.deletions)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create a repository with a.txt and dir/b.txt committed."""
    run_git_command(tmp_path, "init", "--quiet")
    run_git_command(tmp_path, "config", "maintenance.auto", "false")
    run_git_command(tmp_path, "config", "user.email", "test@example.com")
    run_git_command(tmp_path, "config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "b.txt").write_text("b\n")
    run_git_command(tmp_path, "add", ".")
    run_git_command(tmp_path, "commit", "--quiet", "--message", "initial")
    return tmp_path


@pytest.fixture
def conflict(repo: Path) -> Path:
    """Leave a.txt with merge conflicts in the repository."""
    run_git_command(repo, "checkout", "--quiet", "-b", "other")
    (repo / "a.txt").write_text("other\n")
    run_git_command(repo, "commit", "--quiet", "--all", "--message", "other")
    run_git_command(repo, "checkout", "--quiet", "-")
    (repo / "a.txt").write_text("main\n")
    run_git_command(repo, "commit", "--quiet", "--all", "--message", "main")
    subprocess.run(
        ["git", "merge", "other"],  # noqa: S607
        capture_output=True,
        check=False,
        cwd=repo,
    )
    return repo


def test_check_merge_conflicts_clean(repo: Path) -> None:
    """Pass when no path has merge conflicts."""
    check_merge_conflicts(repo, EVERYTHING)


def test_merge_conflict_lists_each_path_once(conflict: Path) -> None:
    """Raise and name each conflicted path once."""
    with pytest.raises(ActionError, match=r"merge conflicts: a\.txt$"):
        check_merge_conflicts(conflict, EVERYTHING)


def test_check_merge_conflicts_outside_pattern(conflict: Path) -> None:
    """Pass when the conflicted paths do not match the patterns."""
    check_merge_conflicts(conflict, ("dir",))


def test_non_utf8_filename_reports_action_error() -> None:
    """Report invalid filename bytes as an action failure."""
    with pytest.raises(ActionError, match="filenames must be UTF-8"):
        decode_git_paths(b"invalid-\xff.txt\0")


def test_run_git_trusts_only_requested_repository(repo: Path) -> None:
    """Scope the Git ownership exception to the current invocation."""
    assert run_git(repo, "config", "--get", "safe.directory").decode().strip() == str(repo)


def test_get_head_sha(repo: Path) -> None:
    """Return the full SHA of HEAD without a trailing newline."""
    assert get_head_sha(repo) == run_git_command(repo, "rev-parse", "HEAD").strip()


def test_get_head_sha_follows_new_commit(repo: Path) -> None:
    """Return the SHA of the latest commit."""
    first = get_head_sha(repo)
    run_git_command(repo, "commit", "--allow-empty", "--quiet", "--message", "second")

    assert get_head_sha(repo) != first
    assert get_head_sha(repo) == run_git_command(repo, "rev-parse", "HEAD").strip()


def test_get_head_sha_rejects_empty_repository(tmp_path: Path) -> None:
    """Raise when the repository has no commits."""
    run_git_command(tmp_path, "init", "--quiet")

    with pytest.raises(ActionError, match="git rev-parse failed"):
        get_head_sha(tmp_path)


def test_get_head_sha_rejects_non_repository(tmp_path: Path) -> None:
    """Raise when the directory is not a git repository."""
    with pytest.raises(ActionError, match="git rev-parse failed"):
        get_head_sha(tmp_path)


def test_clean_working_tree(repo: Path) -> None:
    """Report nothing for a clean working tree."""
    assert get_changed_paths(repo) == ([], [])


def test_modified_file_is_added(repo: Path) -> None:
    """Report a modified file as an addition."""
    (repo / "a.txt").write_text("changed\n")

    assert get_changed_paths(repo) == (["a.txt"], [])


def test_deleted_file_is_removed(repo: Path) -> None:
    """Report a deleted file as a deletion."""
    (repo / "a.txt").unlink()

    assert get_changed_paths(repo) == ([], ["a.txt"])


def test_type_change_is_an_addition(repo: Path) -> None:
    """Report a file replaced by a symbolic link as an addition."""
    (repo / "a.txt").unlink()
    (repo / "a.txt").symlink_to("dir/b.txt")

    assert get_changed_paths(repo) == (["a.txt"], [])


def test_untracked_file_in_new_directory_is_added(repo: Path) -> None:
    """Report each untracked file in a new directory."""
    (repo / "new").mkdir()
    (repo / "new" / "c.txt").write_text("c\n")

    assert get_changed_paths(repo) == (["new/c.txt"], [])


def test_staged_new_file_is_added(repo: Path) -> None:
    """Report a staged new file as an addition."""
    (repo / "c.txt").write_text("c\n")
    run_git_command(repo, "add", "c.txt")

    assert get_changed_paths(repo) == (["c.txt"], [])


def test_intent_to_add_includes_file_contents(repo: Path) -> None:
    """Report a file added with --intent-to-add as an addition."""
    (repo / "c.txt").write_text("c\n")
    run_git_command(repo, "add", "--intent-to-add", "c.txt")

    assert get_changed_paths(repo) == (["c.txt"], [])


def test_staged_rename_adds_destination_and_deletes_source(repo: Path) -> None:
    """Report a staged rename as an addition and a deletion."""
    run_git_command(repo, "mv", "a.txt", "renamed.txt")

    assert get_changed_paths(repo) == (["renamed.txt"], ["a.txt"])


def test_staged_rename_includes_unstaged_changes(repo: Path) -> None:
    """Report a changed staged rename as an addition and a deletion."""
    run_git_command(repo, "mv", "a.txt", "renamed.txt")
    (repo / "renamed.txt").write_text("changed\n")

    assert get_changed_paths(repo) == (["renamed.txt"], ["a.txt"])


def test_unstaged_rename_adds_destination_and_deletes_source(repo: Path) -> None:
    """Report an unstaged rename as an addition and a deletion."""
    (repo / "a.txt").rename(repo / "renamed.txt")

    assert get_changed_paths(repo) == (["renamed.txt"], ["a.txt"])


def test_deleted_new_file_is_omitted(repo: Path) -> None:
    """Report nothing for a staged new file that was then deleted."""
    (repo / "c.txt").write_text("c\n")
    run_git_command(repo, "add", "c.txt")
    (repo / "c.txt").unlink()

    assert get_changed_paths(repo) == ([], [])


def test_deleted_modified_file_is_a_deletion(repo: Path) -> None:
    """Report a staged modification that was then deleted as a deletion."""
    (repo / "a.txt").write_text("changed\n")
    run_git_command(repo, "add", "a.txt")
    (repo / "a.txt").unlink()

    assert get_changed_paths(repo) == ([], ["a.txt"])


def test_deleted_rename_only_removes_source(repo: Path) -> None:
    """Report a staged rename that was then deleted as a deletion."""
    run_git_command(repo, "mv", "a.txt", "renamed.txt")
    (repo / "renamed.txt").unlink()

    assert get_changed_paths(repo) == ([], ["a.txt"])


def test_recreated_file_is_an_addition(repo: Path) -> None:
    """Report a staged deletion that was then recreated as an addition."""
    run_git_command(repo, "rm", "--quiet", "a.txt")
    (repo / "a.txt").write_text("new\n")

    assert get_changed_paths(repo) == (["a.txt"], [])


def test_recreated_rename_source_produces_two_additions(repo: Path) -> None:
    """Report a rename whose source was recreated as two additions."""
    run_git_command(repo, "mv", "a.txt", "renamed.txt")
    (repo / "a.txt").write_text("new\n")

    assert get_changed_paths(repo) == (["a.txt", "renamed.txt"], [])


@pytest.mark.parametrize("key", ["diff.renames", "status.renames"])
def test_copy_detection_keeps_both_additions(repo: Path, key: str) -> None:
    """Report a copy as an addition even when copy detection is configured."""
    run_git_command(repo, "config", key, "copies")
    (repo / "c.txt").write_text("a\n")
    (repo / "a.txt").write_text("a\nchanged\n")
    run_git_command(repo, "add", ".")

    assert get_changed_paths(repo) == (["a.txt", "c.txt"], [])


def test_path_with_space_is_unquoted(repo: Path) -> None:
    """Report a path with a space unquoted."""
    (repo / "with space.txt").write_text("s\n")

    assert get_changed_paths(repo) == (["with space.txt"], [])


def test_ignored_file_is_excluded_even_when_selected(repo: Path) -> None:
    """Leave out an ignored file, even when a pattern names it."""
    (repo / ".git" / "info" / "exclude").write_text("ignored.txt\n")
    (repo / "ignored.txt").write_text("i\n")

    assert get_changed_paths(repo) == ([], [])
    assert get_changed_paths(repo, ("ignored.txt",)) == ([], [])


@pytest.mark.parametrize("patterns", [("a.txt", "missing/*"), (".", ":!nested")])
def test_skip_unrelated_repository(repo: Path, patterns: tuple[str, ...]) -> None:
    """Skip an empty nested repository that would make git add --all fail."""
    run_git_command(repo, "init", "--quiet", "nested")
    (repo / "a.txt").write_text("changed\n")

    assert get_changed_paths(repo, patterns) == (["a.txt"], [])


def test_pattern_additions_and_deletions(repo: Path) -> None:
    """Stage matching deletions and treat expanded filenames literally."""
    (repo / "dir/b.txt").unlink()
    name = "dir/[new]\nfile.txt"
    (repo / name).write_text("new\n")
    (repo / "dir/skip.txt").touch()

    assert get_changed_paths(repo, ("dir/*.txt", ":!dir/skip.txt")) == ([name], ["dir/b.txt"])


def test_pattern_limits_changes(repo: Path) -> None:
    """Report only changes matching the pattern."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "dir" / "b.txt").write_text("changed\n")

    assert get_changed_paths(repo, ("dir",)) == (["dir/b.txt"], [])


def test_exclude_pattern(repo: Path) -> None:
    """Leave out changes matching an exclude pattern."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "dir" / "b.txt").write_text("changed\n")

    assert get_changed_paths(repo, (".", ":!dir")) == (["a.txt"], [])


def test_pattern_matching_nothing(repo: Path) -> None:
    """Report nothing when no path matches the pattern."""
    (repo / "a.txt").write_text("changed\n")

    assert get_changed_paths(repo, ("missing/*",)) == ([], [])


def test_staged_change_outside_pattern(repo: Path) -> None:
    """Leave out a change staged by the user that the patterns do not match."""
    (repo / "a.txt").write_text("changed\n")
    run_git_command(repo, "add", "a.txt")

    assert get_changed_paths(repo, ("dir",)) == ([], [])


def test_index_untouched(repo: Path) -> None:
    """Leave the repository index as it was."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "c.txt").write_text("c\n")
    before = run_git_command(repo, "status", "--porcelain=v1")

    get_git_changes(repo, EVERYTHING)

    assert run_git_command(repo, "status", "--porcelain=v1") == before


def test_matching_merge_conflict_raises_error(conflict: Path) -> None:
    """Raise when a matching path has merge conflicts."""
    with pytest.raises(ActionError, match=r"merge conflicts: a\.txt$"):
        get_git_changes(conflict, EVERYTHING)


def test_merge_conflict_outside_pattern(conflict: Path) -> None:
    """Ignore merge conflicts in paths the patterns do not match."""
    assert get_changed_paths(conflict, ("dir",)) == ([], [])


def test_changes_not_a_repository(tmp_path: Path) -> None:
    """Raise when the directory is not a git repository."""
    with pytest.raises(ActionError, match="git ls-files failed"):
        get_git_changes(tmp_path, EVERYTHING)


def test_objects_untouched(repo: Path) -> None:
    """Leave the repository object database as it was."""
    (repo / "a.txt").write_text("changed\n")
    (repo / "c.txt").write_text("c\n")
    objects = repo / ".git" / "objects"
    before = sorted(objects.rglob("*"))

    get_git_changes(repo, EVERYTHING)

    assert sorted(objects.rglob("*")) == before


def test_addition_contents(repo: Path) -> None:
    """Return the contents of an added file."""
    (repo / "a.txt").write_text("changed\n")

    (addition,) = get_git_changes(repo, EVERYTHING).additions

    assert addition.contents == b"changed\n"


def test_addition_contents_unchanged_blob(repo: Path) -> None:
    """Return the contents of a rename, whose blob is already committed."""
    run_git_command(repo, "mv", "a.txt", "renamed.txt")

    (addition,) = get_git_changes(repo, EVERYTHING).additions

    assert addition.contents == b"a\n"


def test_addition_contents_apply_git_attributes(repo: Path) -> None:
    """Return the contents git would commit, not the work tree bytes."""
    (repo / ".gitattributes").write_text("*.txt text eol=crlf\n")
    (repo / "a.txt").write_bytes(b"x\r\ny\r\n")

    (addition,) = get_git_changes(repo, ("a.txt",)).additions

    assert addition.contents == b"x\ny\n"


def test_read_blob_returns_committed_contents(repo: Path) -> None:
    """Return the contents of a committed blob."""
    blob = run_git_command(repo, "rev-parse", "HEAD:a.txt").strip()

    assert read_blob(repo, blob) == b"a\n"


def test_read_blob_unknown(repo: Path) -> None:
    """Raise when the blob does not exist."""
    with pytest.raises(ActionError, match="git cat-file failed"):
        read_blob(repo, BLOB)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param(FileChanges(additions=(), deletions=()), True, id="nothing"),
        pytest.param(
            FileChanges(additions=(FileAddition(contents=CONTENTS, path="a.txt"),), deletions=()),
            False,
            id="addition",
        ),
        pytest.param(FileChanges(additions=(), deletions=("a.txt",)), False, id="deletion"),
    ],
)
def test_is_empty_checks_additions_and_deletions(changes: FileChanges, *, expected: bool) -> None:
    """Report whether there are any changes."""
    assert changes.is_empty is expected


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        pytest.param("", FileChanges(additions=(), deletions=()), id="nothing"),
        pytest.param(
            f":000000 100644 {NO_BLOB} {BLOB} A\0c.txt\0",
            FileChanges(additions=(FileAddition(contents=CONTENTS, path="c.txt"),), deletions=()),
            id="added",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0a.txt\0",
            FileChanges(additions=(FileAddition(contents=CONTENTS, path="a.txt"),), deletions=()),
            id="modified",
        ),
        pytest.param(
            f":100644 120000 {BLOB} {BLOB} T\0a.txt\0",
            FileChanges(additions=(FileAddition(contents=CONTENTS, path="a.txt"),), deletions=()),
            id="type-change",
        ),
        pytest.param(
            f":100644 000000 {BLOB} {NO_BLOB} D\0a.txt\0",
            FileChanges(additions=(), deletions=("a.txt",)),
            id="deleted",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0with space.txt\0",
            FileChanges(
                additions=(FileAddition(contents=CONTENTS, path="with space.txt"),),
                deletions=(),
            ),
            id="space",
        ),
        pytest.param(
            f":100644 100644 {BLOB} {BLOB} M\0a.txt\0"
            f":100644 000000 {BLOB} {NO_BLOB} D\0dir/b.txt\0",
            FileChanges(
                additions=(FileAddition(contents=CONTENTS, path="a.txt"),),
                deletions=("dir/b.txt",),
            ),
            id="several",
        ),
    ],
)
def test_parse_diff_maps_statuses_to_file_changes(output: str, expected: FileChanges) -> None:
    """Map each diff entry to an addition or a deletion."""
    assert parse_diff(output, {BLOB: CONTENTS}.__getitem__) == expected


@pytest.mark.parametrize("status", ["C75", "R100", "U", "X"])
def test_parse_diff_unexpected_status(status: str) -> None:
    """Raise on a status that cannot be committed."""
    with pytest.raises(ActionError, match=rf"Unexpected git diff status {status} for a\.txt"):
        parse_diff(f":100644 100644 {BLOB} {BLOB} {status}\0a.txt\0", bytes.fromhex)


def test_run_git_returns_stdout_as_bytes(repo: Path) -> None:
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


def test_sparse_checkout_preserves_paths_outside_checkout(repo: Path) -> None:
    """Skip paths outside the checkout while preserving real deletions."""
    run_git_command(repo, "sparse-checkout", "set", "--cone")
    assert not (repo / "dir/b.txt").exists()
    (repo / "a.txt").unlink()
    (repo / "new.txt").touch()

    assert get_changed_paths(repo, ("*.txt", "dir/*")) == (["new.txt"], ["a.txt"])
    assert get_changed_paths(repo, ("dir/*",)) == ([], [])
