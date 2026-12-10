## 1. Record preconditions

- [x] 1.1 Record the tip SHAs of `main`, `chore/split-uncommitted-work`, and `backup/uncommitted-2026-11-08` with `git rev-parse`; verify `main` is an ancestor of the work branch via `git merge-base --is-ancestor main chore/split-uncommitted-work` and `git rev-list --count main..chore/split-uncommitted-work` prints `23`.
- [x] 1.2 Verify there are no tracked modifications with `git status --porcelain --untracked-files=no` (no output) and that `git stash list` still contains `stash@{0}`. Untracked OpenSpec change directories are expected and do not block branch operations.

## 2. Fast-forward main

- [x] 2.1 Switch to `main` with `git switch main`; verify `git branch --show-current` prints `main`.
- [x] 2.2 Fast-forward with `git merge --ff-only chore/split-uncommitted-work`; verify `git rev-parse HEAD` equals the recorded work-branch SHA and `git rev-parse main^{tree}` equals the recorded work-branch tree.

## 3. Remove redundant branches

- [x] 3.1 Delete both branches with `git branch -d chore/split-uncommitted-work backup/uncommitted-2026-11-08`; verify `git branch` lists only `main` (the command must fail rather than force-delete an unmerged branch).

## 4. Final verification

- [x] 4.1 Verify `git status --porcelain --untracked-files=no` is empty (untracked OpenSpec change directories are expected), `git log --oneline -1` shows the recorded work-branch tip, `git stash list` still contains `stash@{0}`, and `git remote -v` remains empty.
- [x] 4.2 Verify the old branch tips are still reachable through `main` history with `git merge-base --is-ancestor <recorded-work-sha> main` and `git merge-base --is-ancestor <recorded-backup-sha> main`; both must exit 0.
