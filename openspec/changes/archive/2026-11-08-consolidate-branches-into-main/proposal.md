## Why

当前仓库停留在 `chore/split-uncommitted-work` 分支上：`main` 落后该分支 23 个提交，而 `backup/uncommitted-2026-11-08` 与 `main` 指向同一提交，已无独立价值。继续在过期基线上开发会让后续变更难以定位，因此需要把 `main` 统一到已完成的最新状态，并清理冗余分支。

## What Changes

- 将 `main` 快进到 `chore/split-uncommitted-work` 的当前提交（23 个提交，历史线性，无合并提交）。
- 删除 `chore/split-uncommitted-work` 与 `backup/uncommitted-2026-11-08`，只保留 `main`。
- 保留 `stash@{0}` 作为额外恢复点，不执行 `git stash drop`。
- 不重写历史、不改变工作树内容、不推送（仓库当前没有配置远程）。
- 整合后验证 `main` 的树对象与旧分支 tip 一致，并确认工作区干净。

## Capabilities

### New Capabilities

无。本变更是纯版本控制与仓库整理操作，不改变系统可观测行为。

### Modified Capabilities

无。`.openspec.yaml` 已声明 `skip_specs: true`。

## Impact

- Git 引用与分支：`main` 前移 23 个提交；两个冗余分支被删除。
- 恢复点：`stash@{0}` 保留，删除分支前记录其 tip SHA。
- 不涉及后端、前端、API、数据库、依赖或运行时行为。
