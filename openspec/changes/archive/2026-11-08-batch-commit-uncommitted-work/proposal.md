## Why

当前工作区有 71 个已跟踪文件改动和数十个未跟踪文件，合计约 10,729 行新增，混合了主题、i18n、错误码、SSO、上传、路由、Worker 工具、导出、Crop/Sampler、规划器和 OpenSpec 归档等十几个独立变更。一次性提交会丢失评审粒度、无法二分定位回归，也违背仓库既有的“一个变更一个 `feat` / `docs` 提交”历史约定。

## What Changes

- 在 `main` 之外创建专用集成分支，先做安全备份，再按功能域拆成约 14 个可独立评审、可验证的提交。
- 对跨功能文件使用 `git add -p` 精确暂存，只把当前提交对应的 hunk 放入暂存区。
- 每个提交前运行对应门禁（后端 ruff / pyright / pytest，前端 biome / typecheck / test），提交消息遵循 Conventional Commits 与模块前缀。
- 生成物（`backend/openapi.json`、`frontend/src/api/generated/*`）跟随其契约变更提交；无法按 hunk 拆分时，在提交说明中标注耦合。
- 本地工具产物（`.codegraph/`、`dump.rdb`）加入 `.gitignore`，不进入版本库。
- OpenSpec 归档、主规范同步与三个新提案分别作为 `docs(openspec)` 提交。
- 不改变任何运行时行为；本变更只重组 Git 历史。

## Capabilities

### New Capabilities

无。本变更是纯工程流程与版本控制操作，不改变系统可观测行为。

### Modified Capabilities

无。`.openspec.yaml` 已声明 `skip_specs: true`。

## Impact

- Git 历史与分支：新增集成分支；`main` 保持不动，直到评审完成。
- 不涉及后端、前端、API、数据库或依赖的运行时变化。
- 提交顺序与文件归属见 `design.md` 与 `tasks.md`。
