## Context

See `proposal.md` for motivation. Current repository state:

- `main` = `b74616c`; `backup/uncommitted-2026-11-08` = `b74616c`; `chore/split-uncommitted-work` = `4b3c6f5`.
- `main` is a strict ancestor of `chore/split-uncommitted-work`: 23 commits behind, 0 ahead.
- Working tree is clean; no remote is configured; `stash@{0}` holds a 2026-11-08 backup of pre-split work.

## Goals / Non-Goals

**Goals:**

- Move `main` to the completed work tip without creating a merge commit or rewriting history.
- Leave exactly one local branch (`main`) after the operation.
- Verify the resulting tree is byte-identical to the old work-branch tip.
- Keep a recovery path for every deleted reference.

**Non-Goals:**

- Pushing to a remote or triggering CI.
- Dropping or rewriting the stash.
- Squashing or reordering the 23 commits.

## Decisions

### 1. Fast-forward instead of a merge commit

`main` has no unique commits, so `git merge --ff-only` moves the pointer without a merge commit. This preserves the existing linear history and keeps `git log` bisectable. A merge commit would add a node with no informational value; a rebase would rewrite 23 commit hashes for no benefit.

### 2. Delete branches only after tree verification

Record both tip SHAs before touching anything, switch to `main`, fast-forward, then compare `git rev-parse main^{tree}` with the recorded work-branch tree. Delete with `git branch -d` (not `-D`) so Git itself refuses if a branch is not fully merged. Deleting `backup/uncommitted-2026-11-08` is safe because it points at the same commit as the old `main`, which remains reachable through the fast-forwarded history.

### 3. Keep the stash untouched

`stash@{0}` is an independent recovery point. It is not required for the branch operation, and dropping it would remove the only named backup of the pre-split working tree. Leave it in place.

### 4. Rollback uses reflog and recorded SHAs

If verification fails, restore `main` to `b74616c` with `git reset --hard b74616c` and recreate both branches from the recorded SHAs. No commit is lost because both deleted branches point into `main`'s history.

## Risks / Trade-offs

- **Deleting the current branch fails** → switch to `main` before deleting `chore/split-uncommitted-work`.
- **`git branch -d` refuses** → that means the branch is not fully merged; stop and investigate instead of forcing with `-D`.
- **Wrong tree after fast-forward** → compare tree objects before deleting any branch; roll back with the recorded SHA.
- **Stash becomes stale** → it is intentionally retained; cleanup is a separate decision.
- **No remote** → no push or CI side effects; the operation is purely local.

## Migration Plan

1. Record `git rev-parse main chore/split-uncommitted-work backup/uncommitted-2026-11-08`.
2. `git switch main`.
3. `git merge --ff-only chore/split-uncommitted-work`.
4. Verify `git rev-parse main^{tree}` equals the recorded work-branch tree.
5. `git branch -d chore/split-uncommitted-work backup/uncommitted-2026-11-08`.
6. Verify `git branch` lists only `main`, `git status --porcelain` is empty, and `git stash list` still contains the backup.

Rollback: `git reset --hard <recorded-main-sha>` and recreate branches from the recorded SHAs.
