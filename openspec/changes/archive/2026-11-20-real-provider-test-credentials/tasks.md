# Tasks

> 执行结果（2026-11-20）：真实链路最终采用阿里云百炼 Token Plan Essential
> （`PROVIDER_PROFILE=budget`，生成与编辑 `qwen-image-3.0-pro`）加本地 CV。
> fal 未充值；相关任务保留为未执行说明，由 Token Plan 与 local CV 覆盖。

## 1. 凭据注册（操作者执行）

- [x] 1.1 NVIDIA Key 已确认可用，保留在 `CLOUD_PROVIDERS` 作为 `generate` 兜底；验证：`REAL_PROVIDER_SMOKE=1 REAL_PROVIDER_TASKS=generate uv run pytest -m live tests/test_real_provider_smoke.py -q` 通过，`result.source` 以 `cloud:` 开头
- [x] 1.2 本机 Magpie 代理可用（`GET /models` 返回 200）；规划链路验证：`plan_with_llm('把背景换成蓝色，再放大 2 倍', ...)` 返回 `mode=plan` 与两步（`replace_background`、`upscale`）
- [x] 1.3 未执行 fal：改用阿里云百炼 Token Plan Essential（`sk-sp-` Key + 北京专属端点）覆盖 `generate` 与 `inpaint`，其余 6 个任务由本地 CV 覆盖；fal 保留为 performance 档后续项

## 2. 配置模板与本地装配

- [x] 2.1 `backend/.env.example` 已存在并列出 `DATABASE_URL`、`REDIS_URL`、`OPENAI_*`、`PLANNER_MODEL`、`CLOUD_PROVIDERS`、`VISION_PROVIDER_*`、`STORAGE_*`、`EMAIL_*`、`RESEND_API_KEY`，全部使用占位符；验证：文件中不含真实 Key 前缀
- [x] 2.2 本地 `backend/.env` 保持 `OPENAI_BASE_URL=http://127.0.0.1:3425/v1` 与 `OPENAI_API_KEY=local`，规划使用 Magpie；验证：规划真实指令返回非空步骤
- [x] 2.3 未执行：未添加 fal 条目；见 1.3，performance 档待 fal 充值
- [x] 2.4 已验证 `GET /api/providers/capabilities`：budget 档下 `generate`/`inpaint` 解析到 dashscope，其余 6 个任务解析到 local-cv，无 mock 回退
- [x] 2.5 不适用：OCR 由本地 RapidOCR 提供；`REAL_PROVIDER_TASKS=ocr` smoke 通过，无需 fal OCR 端点覆盖

## 3. 测试入口与运行手册

- [x] 3.1 未新增 `test-live-all` recipe：`just test-live` 默认运行全部 live 用例，`REAL_PROVIDER_TASKS` 用于收窄；验证：`just --list` 与 `Justfile` 内容一致
- [x] 3.2 新增 `docs/real-provider-testing.md`：厂商与 Key 形态、Token Plan 配置、任务矩阵、测试命令、费用说明、常见失败与排查
- [x] 3.3 文档包含“结果记录”与“不记录密钥、完整响应或 `.env` 内容”的规则

## 4. 真实测试执行

- [x] 4.1 Token Plan `generate` smoke 通过（`qwen-image-3.0-pro`）
- [x] 4.2 Magpie 规划真实指令通过：`mode=plan`，步骤包含 `replace_background` 与 `upscale`，参数符合 ToolSpec
- [x] 4.3 8 任务全量 smoke 通过（budget 档）：`generate`、`inpaint`、`remove_background`、`segment`、`ocr`、`decompose_layers`、`relight`、`upscale`
- [x] 4.4 本地栈全量 e2e 通过：29 passed、1 skipped（无真实 segment provider 时的 503 用例已由 local-cv 覆盖而跳过）、0 failed
- [x] 4.5 结果已写入 `docs/real-provider-testing.md` 的“Results”一节，包含日期、命令、逐任务结果与耗时，不含密钥

## 5. 回归与收尾

- [x] 5.1 `just verify` 通过：后端 561 项离线测试、前端检查与类型检查、Agent 评测全部通过；同时修复了 5 个依赖开发机 `.env` 的测试隔离问题
- [x] 5.2 工作区不含真实密钥：`git status --short` 未列出 `backend/.env`，测试文档与代码中无真实 Key 前缀
- [x] 5.3 `openspec validate real-provider-test-credentials --strict` 通过
