## 1. 历史 OpenSpec 变更收尾与归档

- [x] 1.1 核对并补跑 `openspec/changes/2026-11-10-ocr-text-layer-extraction` 第 5.3 项（默认不传 `include_text` 的拆层不调用 OCR、provider 调用计数为 0），勾选后完成归档；验证：`cd backend && uv run pytest -k "decompose and ocr" && cd .. && openspec archive "2026-11-10-ocr-text-layer-extraction"`
- [x] 1.2 核对并补跑 `openspec/changes/simplify-agent-studio-code` 第 5.3 项（端到端套件回归无退化），勾选后完成归档；验证：`just test-e2e && openspec archive "simplify-agent-studio-code"`
- [x] 1.3 在本地栈上补跑 `openspec/changes/agent-interview-evidence` 第 5.3 项（`just smoke` 无真实模型凭据全链路验证），勾选后完成归档；验证：`just smoke && openspec archive "agent-interview-evidence"`
- [x] 1.4 审计 `openspec/changes/add-provider-profiles` 与 `openspec/changes/add-generation-e2e-tests` 剩余任务：执行当前已配置凭据与测试残留清理，对因 fal 最低充值策略暂缓的 live 项在对应 `tasks.md` 写明条件跳过依据与已覆盖单测证据后完成收口归档；验证：`openspec list --json`

## 2. Git 分支、Worktree 与根目录卫生治理

- [x] 2.1 逐一审计本地所有非 `main` 分支与 4 个多余 worktree 的 `git log main..<branch>` 和工作区状态，确认无遗漏未合流提交后清理冗余 worktree 与已合并分支；验证：`git worktree list && git branch -v`
- [x] 2.2 更新 `.gitignore` 忽略 `dump.rdb`、`*.rdb` 与递归 `.DS_Store`，移除根目录残留的 `dump.rdb` 和仓库内所有 `.DS_Store`，并处理已被 OpenSpec 取代的过期 `NEXT_PHASE_SPEC.md`；验证：`git status --short && test ! -e dump.rdb`

## 3. 文档对齐与路由/i18n 边界小债修复

- [x] 3.1 同步 `backend/CLAUDE.md`（将 21 个 ToolSpecs 更新为 28 个 ToolSpecs 并校准模块说明）与 `ARCHITECTURE.md` 中的关键目录与能力偏差；验证：`rg -n "28" backend/CLAUDE.md && ! rg -n "21 ToolSpecs" backend/CLAUDE.md`
- [x] 3.2 审计 `backend/app/agent/mode_router.py` 对中文口语化复合指令与边界语句的路由行为，补充回归测试矩阵并修复暴露的误判；验证：`cd backend && uv run pytest tests/test_agent_execution_modes.py tests/eval -q`
- [x] 3.3 审计 `frontend/src/i18n/locales/zh-CN.json` 与 `en.json` 的键一致性与未使用孤立键，修复偏差并验证前端词典测试通过；验证：`cd frontend && pnpm test -- src/i18n/__tests__`

## 4. 最终主干全量回归基线

- [x] 4.1 在最终干净的 `main` 基线上执行全量静态检查、前后端单测、离线 Agent 评测与模型无关全链路冒烟，确认全部绿灯；验证：`just verify && just smoke`
- [x] 4.2 校验所有活跃 OpenSpec 变更严格合法并确认无残留临时测试数据或未跟踪脏文件；验证：`openspec validate --strict && git status --short`

> **4.1 基线记录（2026-11-26，本地 mock 栈）**：`just verify` → ruff / pyright (0 errors) / biome / tsc 全绿，后端 pytest 738 passed，前端 vitest 202 passed，离线评测 12 passed；`just smoke` → 10 passed。
>
> **4.2 记录**：`openspec validate --strict` 全部有效；清理 33 个测试用户与 1346 个 storage 孤儿目录后，`git status --short` 仅剩本次治理相关的文档、i18n、路由、测试与 OpenSpec 归档改动，无临时图片或未跟踪脏文件。
