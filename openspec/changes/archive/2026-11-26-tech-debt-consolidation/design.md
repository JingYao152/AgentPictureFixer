## Context

See `proposal.md` for motivation. 在阶段一（`portfolio-showcase-polish`）完成并合流后，本变更集中治理仓库长期迭代遗留的 5 类技术隐性债：历史 OpenSpec 未归档变更、本地多分支/多余 worktree 堆积、根目录脏文件与 `.gitignore` 漏洞、过时工程文档与 `mode_router.py`/i18n 边界小债，以及最终主干的端到端全绿验收基线。

## Goals / Non-Goals

**Goals:**
- 将 5 个停在 95% 的遗留 OpenSpec 变更逐一补齐验证并归档，使 `openspec list` 仅保留当前真正进行中的工作。
- 安全审计并清理所有已合流的本地分支和 4 个多余 git worktree，保证不丢失任何未合流有效代码。
- 清除仓库根目录运行时脏文件（`dump.rdb`、`.DS_Store`）和过期规划草稿，并加固 `.gitignore`。
- 对齐 `backend/CLAUDE.md`、`ARCHITECTURE.md`、Agent 路由边界测试与 i18n 字典校验，在干净主干上产出一次可复现的全量 `just verify` + `just smoke` 绿灯记录。

**Non-Goals:**
- 不修改任何对外 REST/SSE/MCP 协议、`LayerDocument` schema 或 28 个 `ToolSpec` 行为契约。
- 不强行充值开通暂缓的外部付费 fal.ai 账号；对依赖外部付费凭据的 live 验收项，按既有决策以明确的条件跳过证据收口。
- 不进行大规模架构重写（如推翻现有 `mode_router.py`）；仅补齐边界回归用例并修复验证暴露的具体误判。

## Decisions

### 1. 历史分支与 Worktree 的安全清理门禁
- **Decision**: 在删除任何分支或 worktree 之前，逐条执行 `git log main..<branch> --oneline` 与 `git status --short` 审计。只有确认该分支无独有未合流业务提交、且对应 worktree 工作区无未提交修改后，才执行 `git worktree remove` 与 `git branch -d`（必要时对已被 squash/cherry-pick 合流的分支先记录提交哈希再 `-D`）。
- **Rationale**: 防止误删历史分支中偶发遗漏的修复提交。

### 2. 5 个 95% 历史 OpenSpec 变更的差异化收口策略
- **Decision**:
  - **可离线/本地全量闭合的 3 个变更**（`2026-11-10-ocr-text-layer-extraction`、`simplify-agent-studio-code`、`agent-interview-evidence`）：在本地栈补跑缺失的那 1 条回归/smoke 任务，勾选任务后执行 `openspec archive`。
  - **含外部付费云凭据 live 项的 2 个变更**（`add-provider-profiles`、`add-generation-e2e-tests`）：先执行当前环境已配置的本地/可用验证及测试残留清理；对明确因 fal 最低充值策略而暂缓的 `performance` live 项，在对应 `tasks.md` 中如实记录阻塞条件与已覆盖的 mock/单测证据，再按 OpenSpec 流程明确归档（或确认保持可复现的 live 入口），避免无限期挂在 active 列表中失真。
- **Rationale**: 诚实区分「本地可验证缺陷」与「外部付费凭据前提」，既不伪造通过记录，也不让已完成 95% 的历史单永久污染 active 视图。

### 3. 根目录脏文件与过期文档处理
- **Decision**:
  - `.gitignore` 补充 `dump.rdb`、`*.rdb`、`.DS_Store`（确认递归忽略）；从工作区删除本地残留的 `dump.rdb` 和所有 `.DS_Store`。
  - 检查 `NEXT_PHASE_SPEC.md` 内容，若已被现有 OpenSpec 覆盖则归档到 `docs/archive/` 或直接删除，避免根目录文档与 `ARCHITECTURE.md` / `openspec/specs/` 冲突。
- **Rationale**: 根目录保持清爽（`README.md`、`ARCHITECTURE.md`、`CONSTITUTION.md`、`Justfile`、`docker-compose.yml`、前后端与 `docs/`/`openspec/`）。

### 4. `mode_router.py` 与 i18n 增量加固
- **Decision**: 不改动三模式路由架构，针对中文口语化复合指令（如「先提亮一点再帮我把背景换成海边」「把文字放大一点看看效果」「帮我把上面那行字改成新品上市」）补充单元测试矩阵，仅修复测试暴露的路由/关键词优先级问题；同时核对 `zh-CN.json` 与 `en.json` 键集合完全一致且无未使用孤立键。
- **Rationale**: 以最小 diff 消除高概率面试现场演示踩坑点，契合懒人高 ROI 原则。

## Risks / Trade-offs

- [某个旧 worktree 中藏有未提交或未合流的小改动] → 清理前强制跑完整分支差异和脏状态审计表，发现未合流改动先向用户确认或 cherry-pick，绝不盲删。
- [`just smoke` 需要本地 PostgreSQL / Redis / API / Worker 栈启动] → 任务中显式包含启动本地栈或复用 `docker compose up -d` 的前置步骤及退出清理检查。
- [归档带未勾选项的 live 变更时 `openspec archive` 可能提示未完成任务] → 提前通过 `openspec validate --strict` 与归档前核对记录条件跳过说明，确保归档状态透明可追溯。
