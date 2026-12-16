A GitHub action to commit changes in a GitHub repository.

### Limitations

- Set `path` to the repository root. It defaults to `$GITHUB_WORKSPACE`.
- The action doesn't support committing changes to submodules or nested Git repositories.
- The action can't preserve new symlinks or changes to executable bits.
- The action skips new ignored files even if you stage them with `git add -f`.
