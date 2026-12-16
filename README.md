A GitHub action to commit changes in a GitHub repository.


### Limitations

- The action can't preserve new symlinks or changes to executable bits.
- The action skips new ignored files even if you stage them with `git add -f`.
