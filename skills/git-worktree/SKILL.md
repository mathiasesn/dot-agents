---
name: git-worktree
description: Create, list, remove, repair, and prune git worktrees. Use when the user wants to add or delete a worktree, mentions "worktree", or wants several branches checked out at once in separate directories.
---

# Git worktree

## Placement
- **Worktrees the user asks for** go inside the main checkout, at the branch's path: `git worktree add [-b <new-branch>] <main checkout>/<branch> [<branch>|<base>]`, e.g. `my-app/feat/123-catalog-access`. The main checkout is `$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")`.
- **Worktrees that built-in features create** stay where those features put them. EnterWorktree and the Agent tool's `isolation: "worktree"` use `.claude/worktrees/`, so leave those alone.

## Switching
To move this session into a worktree, use the EnterWorktree / ExitWorktree tools. A bare `cd` doesn't stick, because subagent shells reset their working directory between calls.

## Removing
Run `git worktree remove <path>`. If it refuses because of uncommitted or untracked changes:
1. Show the user `git -C <path> status -s`.
2. Use `--force` only after they confirm, because it deletes that work.

## Gotchas
- Git stores worktree paths as **absolute** paths. If a worktree or the main repo is moved by hand, run `git worktree repair`. Prefer `git worktree move <old> <new>`.
- If a worktree directory was deleted by hand, run `git worktree prune`.
- A branch can be checked out in only one worktree at a time.
- The rtk hook rewrites `git worktree list --porcelain` into its compact format. Use `rtk proxy git worktree list --porcelain` when you need the porcelain output.
