# GitHub Commit Action

A GitHub Action that commits changes to a repository using the GitHub GraphQL API. Commits are automatically signed and verified by GitHub without requiring local Git configuration or signing keys.

## Usage

```yaml
jobs:
  generate:
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false

      - run: make generate

      - uses: shrivastava-rudransh/gh-commit-action@3013a429b4cd850a9e237c638be8c2ab156232e4
        with:
          branch: ${{ github.ref_name }}
          commit-message: Update generated files
```

## Inputs and outputs

See [action.yaml](action.yaml) for the available inputs, outputs and default values.

## Permissions

The action requires `contents: write` permission on the target repository.

## Limitations

- Set `path` to the repository root. It defaults to `$GITHUB_WORKSPACE`.
- The action doesn't support committing changes to submodules or nested Git repositories.
- The action can't preserve new symlinks or changes to executable bits.
- The action skips new ignored files even if you stage them with `git add -f`.
- The action doesn't support Git LFS. It may commit downloaded files in place of their LFS pointers.
