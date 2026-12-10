## Why

经过多轮高密度迭代后，仓库累积了 5 个停在 95% 未归档的 OpenSpec 变更、十余条已合流或孤立的历史分支与 4 个多余 git worktree、根目录残留的运行时文件（`dump.rdb`、`.DS_Store`、过期规划文档），以及部分滞后于代码事实的工程文档（如 `backend/CLAUDE.md` 仍记录 21 个 ToolSpec，实际已有 28 个）。在阶段一展示精修之后集中清零这些技术隐性债，能保证仓库以干净的单主干、全绿门禁和准确文档状态交付。

## What Changes

- **历史 OpenSpec 变更收尾与归档**：逐一核对并补齐 5 个停在 `in-progress` 状态的遗留变更最后收尾项并执行 `openspec archive`：
  - `2026-11-10-ocr-text-layer-extraction`（补跑默认不传 `include_text` 的 OCR 零调用回归）。
  - `simplify-agent-studio-code`（补跑现有 E2E 回归确认无退化）。
  - `agent-interview-evidence`（在本地栈运行 `just smoke` 验证模型无关全链路）。
  - `add-provider-profiles` 与 `add-generation-e2e-tests`（验证当前可用配置并清理测试残留；对因账号充值暂缓的 fal live 项记录明确的条件跳过边界并完成收口）。
- **Git 分支与 Worktree 收拢**：逐一审计所有本地历史分支与 4 个额外 worktree，确认无遗漏未合流提交后安全移除冗余 worktree 与已合并分支，回到干净单主干。
- **根目录与忽略规则治理**：清理根目录 `dump.rdb` 与多处 `.DS_Store`，归档或移除已被 OpenSpec 取代的过期 `NEXT_PHASE_SPEC.md`，补强 `.gitignore` 防止 Redis 快照与系统元数据再次污染工作区。
- **工程文档与路由/国际化小债修复**：
  - 同步 `backend/CLAUDE.md`（ToolSpec 数量 21 → 28）、`ARCHITECTURE.md` 关键差异与最新目录结构。
  - 为 `backend/app/agent/mode_router.py` 补齐口语化复合指令与边界场景回归测试，修复暴露的路由误判。
  - 校验前后端 `zh-CN` / `en` i18n 字典完整性与零孤立键。
- **最终全量绿灯基线**：在干净主干上执行完整 `just verify`、`just smoke` 与关键 Playwright E2E，固化最新通过基线数据。
- **契约边界**：纯工程治理、测试回归、文档同步与仓库卫生收口，**不改变**现有 `LayerDocument`、28 个 `ToolSpec` 与对外 REST/SSE/MCP 行为契约（本变更在 `.openspec.yaml` 标记 `skip_specs: true`）。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

无。本变更仅覆盖历史变更归档、Git/文件卫生清理、文档与测试基线校准，不引入或修改规格级对外行为。

## Impact

- 仓库与 Git：本地历史分支与 `../AgentPictureFixer-worktrees/*`、`.gitignore`、根目录清理。
- OpenSpec：`openspec/changes/` 下 5 个遗留变更完成验证与归档。
- 后端：`backend/CLAUDE.md`、`backend/app/agent/mode_router.py` 边界回归单测（`backend/tests/`）。
- 前端：`frontend/src/i18n/` 字典一致性校验与测试。
- 质量门禁：`just verify`、`just smoke`、`just test-frontend-e2e`。
