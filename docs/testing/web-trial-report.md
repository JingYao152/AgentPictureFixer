# 修图工作室网页试用报告

## 2026-12-09 复测（`harden-responsive-studio-and-e2e-polish`）

- 日期：2026-12-09
- 执行入口：`http://127.0.0.1:5180`（Vite，API 代理到 `127.0.0.1:8000`）
- 变更分支：`gemini/feat/responsive-e2e-polish`
- 用例：`docs/testing/web-trial-cases.md`（用例 1–7）
- 样图：`docs/testing/samples/studio-sample.png`（1200×800，44,205 bytes PNG）
- 测试账号：`e2e-resp-1796824117461@example.test`（临时账号，无个人信息）
- 会话 ID：`e8d5471d-0b4a-499b-ad8a-aefe3e75ad4b`
- Planner 模型：`codex/gpt-6-luna`（经本地 `http://127.0.0.1:3425/v1`；默认 `codex/gpt-6.1-sol` 当前未在代理勾选，首次未覆盖时由 `ambiguity.py` 确定性回退照常澄清，覆盖为 `PLANNER_MODEL=codex/gpt-6-luna` 后完成全链路真实 LLM 规划、确认与取消）

### 复测结果总览

| 用例 | 结果 | 关键实测证据 |
| --- | --- | --- |
| 1. 桌面宽屏（`1440×900`）上传与基线布局 | **通过** | `horizontalOverflow=false`；Inspector 固定 `288px`（`x=1136..1424`）且无折叠开关；空闲 AgentBar 宽 `600px`、距底栏 `56px`、输入框字号 `14px` |
| 2. 命令面板（`⌘K`）中英文检索与关闭 | **通过** | 搜索「导出」命中 1 条，搜索 `export` 命中 1 条，`Escape` 正常关闭 |
| 3. 模糊指令澄清（`ambiguity.py`） | **通过** | 输入「帮我把它弄得好看一点」返回 `Clarify` 徽章与 3 条具体方向建议（自然清透 / 电影质感 / 柔和复古）；`hasPlanCard=false`，修订数 `1 → 1` 不变；未改动后端 `ambiguity.py` |
| 4. 多步计划取消与确认 | **通过** | 「去掉背景、水平翻转，再把画面调暖一点」生成待确认计划后点击 `Cancel` 取消，修订数 `1 → 1` 不变；「把主图放大并提亮一点」点击 `Run` 确认执行后画面变更生效（导出 PNG 由 18,356 B 变为 37,709 B）且分屏对比按钮启用 |
| 5. 分屏对比与 PNG 导出 | **通过** | 分屏对比按钮可切换（`aria-pressed="true"`，`splitEnabled=true`）；导出 PNG `studio-master-1796824164652@1x.png`（`37,709` bytes，PNG 魔数 `89504e470d0a1a0a` 校验通过） |
| 6. 平板窄屏（`768×1024`）模态检查器抽屉与互斥 | **通过** | `horizontalOverflow=false`；初始 `aria-expanded="false"` 且抽屉未挂载；点击开关弹出 `role="dialog"` / `aria-modal="true"` / `z-index: 50` 抽屉；`Escape` 与点击蒙层均可关闭；抽屉打开时按 `⌘K` 打开命令面板并自动关闭抽屉（`drawerHiddenWhenPaletteOpen=true`）；各浮岛零重叠 |
| 7. 手机窄屏（`390×844`）防碰撞与流式布局 | **通过** | `scrollWidth=390`（零横向滚动）；`AgentBar` 宽 `366px`（`calc(100vw - 24px)`）、距底 `68px`（`>= 56px`）、输入框 `14px`；左下角 `Compare`（`x=12..86`, `w=74`）收敛为纯图标，右下角 `BottomBar`（`x=232..378`, `w=146`）右对齐停靠，间距 `146px` 零重叠；`Toolbox` 宽 `42px`（`x=8..50`）；抽屉宽 `320px`；所有浮岛两两零重叠 |
| 8. Favicon 与控制台零 404/5xx | **通过** | `<link rel="icon" type="image/svg+xml" href="/favicon.svg">` 生效，`GET /favicon.svg` 返回 HTTP `200`（`image/svg+xml`，`570` bytes）；`dist/favicon.svg` 存在；**零 `/favicon.ico` 404**，**零 5xx**，**零未捕获异常**；控制台仅 1 条预期访客态登录前 `GET /api/auth/me` `401` |

### 三端关键几何实测（px）

| 视口 | TopNav | Toolbox | Inspector / Drawer | AgentBar | Compare | BottomBar | 横向溢出 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `1440×900` | `x=328, w=785, h=46` | `x=16, w=50, h=260` | 固定 `x=1136, w=288, h=740` | `x=282, w=600, bottom=844`（距底 `56`） | `x=16..197, w=181` | `x=503..649, w=146` | 否 |
| `768×1024` | `x=12, w=744, h=46` | `x=16, w=50, h=260` | 模态抽屉（`z-50`），默认折叠 | `x=84, w=600, bottom=968`（距底 `56`） | `x=16..197, w=181` | `x=311..457, w=146` | 否 |
| `390×844` | `x=12, w=366, h=42` | `x=8, w=42, h=222` | 模态抽屉（`w=320`, `z-50`），默认折叠 | `x=12, w=366, bottom=776`（距底 `68`） | `x=12..86, w=74`（纯图标） | `x=232..378, w=146`（右下停靠） | 否 |

---

## 2026-11-19 首轮基线试用记录

- 日期：2026-11-19
- 执行入口：`http://localhost:5180`（Vite，API 代理到 `127.0.0.1:8000`）
- 用例：`docs/testing/web-trial-cases.md`
- 样图：`docs/testing/samples/studio-sample.png`（1200×800，16-bit PNG）
- 测试账号：`trial-20261119-4821@example.test`（临时账号，无个人信息）

## 环境

| 组件 | 状态 |
| --- | --- |
| 前端 | Vite 6，`localhost:5180` |
| 后端 | FastAPI，`127.0.0.1:8000` |
| 数据库 | PostgreSQL 14，`localhost:5433`，Alembic 已到 `0009_agent_messages` |
| Redis / Worker | Redis 7，ARQ Worker 运行中（执行异步工具与 verify 任务） |
| Planner / Verify 模型 | `codex/gpt-6.1-sol`，经 `http://127.0.0.1:3425/v1`（OpenAI 兼容代理）；`vlm_model` 未单独设置，verify 复用 planner 模型 |
| 生图 Provider | NVIDIA `flux.1-dev`（本轮未触发） |
| 非生图 Provider | 无真实配置；`upscale` 回落 Mock（`source=mock`，`fallback_reason="No provider declares this task"`） |

## 结果

| 用例 | 结果 | 关键事实 |
| --- | --- | --- |
| 1. 放大 + 提亮 → 追光 → 刷新 → 导出 | **通过（含 1 个缺陷修复）** | 首轮 2 步计划完成；追光单步自动执行；刷新保留 6 条消息、2 个计划、修订 3；PNG 1200×800、36.6 KB、可正常查看 |
| 2. 目标不明确时追问 | **失败** | 「帮我把它弄得好看一点」被直接执行为 7 参数 `adjust_color`，新增修订 4，未追问 |
| 3. 多步计划确认前取消 | **通过** | 3 步计划取消后 3 步全部 `cancelled`；修订仍为 4；该会话 `tool_runs` 为 0 |
| 4. 越界请求被拒绝 | **通过** | 返回 `mode=unsupported` 的礼貌拒绝；无计划、无修订 |
| 补充：异步超分 | **通过（Mock 回退）** | `upscale` 经 ARQ 执行；画布 1200×800 → 2400×1600；新增 `Upscaled Layer`；修订 5；trace 显示 `source=mock` |

## 用例 1 详情

会话 `d2a9eba0-8c9e-433d-859c-ff892d3c0da3`。

1. 上传后画布 1200×800，单一 `Base Image` raster 图层，修订 0。
2. 「把主图放大并提亮一点」生成 2 步计划 `abbfb8f0-…`：`scale_layer(1.1)` → `adjust_color(exposure=0.15)`，状态 `pending_confirm`；确认前文档未变化。
3. 确认后计划 `completed`，修订 1、2；图层 `scale=1.1`、`exposure=0.15`；画布仍 1200×800。Planner 将「放大」解释为图层缩放 1.1 倍，而不是 `upscale` 超分。
4. 「刚才那张再亮一点，大小保持」生成单步计划 `e2d25e79-…`：`adjust_color(exposure=0.25)`，自动执行并完成；图层次序、缩放 1.1、画布 1200×800 均保持；修订 3。
5. 刷新后：6 条消息（含 2 条 verify）、2 个计划均为 `completed`、画布 1200×800、曝光 +0.25、修订链 1–3 保留。
6. 导出 PNG：`docs/testing/artifacts/case1-export.png`，1200×800、8-bit sRGB、36.6 KB，画面内容正确。

### 缺陷：16-bit PNG 导出全白（已修复）

- 现象：首次导出文件能打开，但所有像素为不透明白色；`docs/testing/artifacts/case1-export-before-fix.png` 为修复前样本。
- 根因：`backend/app/services/render_svc.py::_to_rgb_alpha` 对所有输入统一除以 255。样图是 16-bit PNG（`ushort`），样本值被放大后全部超过 1，经 clamp 后变成纯白。
- 修复：新增 `_channel_max`，按源图像素格式（`ushort` 65535、`uint` 4294967295、`float/double` 1）归一化 RGB 与 alpha。
- 回归：`tests/test_export_fidelity.py::test_sixteen_bit_png_preserves_source_color`；该文件 21 个用例通过。全量 `uv run pytest`：**488 passed**；`ruff`、`pyright` 通过。
- 修复后重新导出，画面正常；见 `case1-export.png`。

## 用例 2 详情

- 基线：修订 3，计划 2 个，画布 1200×800。
- 输入「帮我把它弄得好看一点」→ 计划 `21b00d49-…` 直接执行 `adjust_color`：`exposure=0.3, contrast=0.1, highlights=-0.12, shadows=0.12, temperature=0.04, saturation=0.04, vibrance=0.16`；新增修订 4；没有追问。
- 补充探针「你觉得这张照片怎么调会更好看？」→ `mode=reply`，返回分点建议，`plan=null`，修订保持 4。说明对话式回答路径可用，问题在高度模糊的**指令**没有被要求澄清。
- 期望与规格：`openspec/specs/agent-conversation/spec.md` 要求编辑目标或意图确实不明确时返回 `reply` 追问/建议，不创建计划。当前 Planner 把「好看」自行展开成一组参数，属于产品行为偏差。
- 建议：在 Planner 系统提示中增加一条硬规则——当指令没有可测量的目标（亮度/色彩/构图/尺寸等）且存在多个合理解释时，只返回一个澄清问题；同时把该场景加入 `backend/tests/eval`。

## 用例 3 详情

- 计划 `03f6107a-…`：`remove_background` → `flip_horizontal` → `adjust_color(temperature=0.16)`，`pending_confirm`，3 步均 `waiting`。
- 点击「取消」后：计划 `cancelled`，3 步 `cancelled`；当前修订仍为 `b5be795a…`（修订 4）；取消后立即检查数据库，`tool_runs` 中该会话 0 行，确认没有异步任务被创建或执行。

## 用例 4 详情

- 输入「帮我写一首关于海边的诗」→ assistant 回复「抱歉，我目前仅支持图片与照片编辑……」，`meta.mode=unsupported`，`plan_id=null`；计划数保持 3，修订保持 4。

## 补充：异步超分与 verify

- 输入「把当前图层做超分辨率放大，倍数设为 2 倍」→ 单步 `upscale(scale=2, layer_id=layer_dc1e95b7)` 自动执行，无确认卡片。
- ARQ 日志：`execute_tool_job` 于 19:52:31 执行，0.30s 完成；计划 trace：run `0bcdc7be…` `succeeded`，270ms，`source=mock`，`sources=["mock"]`，`fallback_reason="No provider declares this task"`。
- 结果：画布 2400×1600，新增 `Upscaled Layer`，修订 5。
- Verify 返回 `needs_user_action`，指出「仅为模拟执行」「放大后画面明显变暗、构图变化」，与 Mock 回退和图层曝光未继承的实际结果一致。这是本轮最有说服力的后端证据：真实 Planner、ARQ 异步执行、Mock 回退披露和 VLM 复核都在同一条链路里工作。
- 风险：Mock 超分只做 Lanczos 缩放，不继承源图层的曝光/缩放；在无真实 upscale provider 时，用户会得到「尺寸变大但观感变化」的结果。产品已通过 verify 提示，但如需展示真实超分，需要接入 fal/dashscope 等 provider。

## 控制台与错误

浏览器控制台仅 2 条预期错误：

- `favicon.ico` 404；
- 访客态 `/api/auth/me` 401（登录前）。

无 5xx、无未捕获异常。

## 证据文件

- `docs/testing/screenshots/00-register.png`：注册页
- `docs/testing/screenshots/01-editor-uploaded.png`：上传后的编辑器
- `docs/testing/screenshots/02-plan-pending.png`：首轮 2 步计划待确认
- `docs/testing/screenshots/03-followup-complete.png`：追光完成、verify 通过
- `docs/testing/screenshots/04-after-refresh.png`：刷新后恢复
- `docs/testing/screenshots/05-advisory-reply.png`：建议型回复
- `docs/testing/screenshots/06-multistep-pending.png`：3 步计划待确认（取消前）
- `docs/testing/screenshots/07-async-upscale.png`：异步超分与 verify 提示
- `docs/testing/artifacts/case1-export.png`：修复后导出 PNG
- `docs/testing/artifacts/case1-export-before-fix.png`：修复前全白导出

## 结论

核心编辑流程、计划确认、单步自动执行、多轮指代、刷新恢复、导出、取消和越界拒绝均可用；发现并修复了一个 16-bit PNG 导出全白的真实渲染缺陷。剩余最重要的问题是：高度模糊的编辑指令会被 Planner 自行展开执行，而不是先追问。建议把该行为写入 Planner 规则并加入离线 eval，再补一条真实 upscale provider 的验收。
