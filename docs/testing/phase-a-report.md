# Phase A 测试报告

- 日期：2026-11-08
- 范围：真实 NVIDIA 生图 + 现有链路回归 + Mock 任务管线验收
- 不包含：非生图真实 provider 的图像质量验收（Phase B）

## 环境

| 组件 | 值 |
| --- | --- |
| 后端 | FastAPI，`127.0.0.1:8000` |
| Worker | ARQ，Redis 队列 `arq:queue` |
| 前端 | Vite，`127.0.0.1:5173` |
| 数据库 | PostgreSQL，`localhost:5433` |
| Redis | `localhost:6379` |
| 生图 provider | NVIDIA `black-forest-labs/flux.1-dev`（`nvidia-genai`） |
| 非生图 provider | 无，hybrid 回落 Mock |

## 运行入口

```bash
just dev-backend
cd backend && uv run arq app.worker.worker.WorkerSettings
just dev-frontend

just test-live          # REAL_PROVIDER_SMOKE=1，默认预算 6 次生成
just test-e2e           # E2E=1，需要上述服务全部运行
just test-frontend-e2e  # Playwright，需要上述服务全部运行
LIVE_HEAVY=1 ...        # 解锁 count=4、非方图、schnell 等重用例
```

默认 `uv run pytest` 不访问外网，`live` / `e2e` marker 自动跳过。

## 测试矩阵

| 分组 | 覆盖 | 真实/ Mock | 结果 |
| --- | --- | --- | --- |
| 静态门禁 | ruff / format / pyright / pytest / biome / tsc / vitest | 离线 | 全绿：后端 `ruff`/`format`/`pyright` 通过，pytest `356 passed`；前端 biome/typecheck 通过，Vitest `112 passed` |
| 真实生图 | 768/1024 方图、count=2、512 拒绝、非方图/schnell 重型用例 | 真实 | 768/1024/count=2 通过；512 返回 422；重型用例本轮被上游 90s 超时阻塞 |
| 错误映射 | 403/404/429/超时/空 artifacts/非 JSON/finishReason | 本地 stub | 通过；finishReason 已校验，非 SUCCESS 返回安全错误 |
| API E2E | 认证、会话、生成、SSE、资产、选图、导出、鉴权、删除 | 真实生成 | 通过 |
| Worker / 计划 | 状态机、计划确认/取消、并发、SSE 鉴权 | 真实 + Mock | 通过 |
| Mock 管线 | 去背景、拆层、局部消除/替换、换背景、放大、分割 503 | Mock | 8/8 通过（P1 修复后） |
| 浏览器 | 认证、创建、候选、刷新恢复、裁剪入口、导出、控制台审计 | 真实生成 | 通过（认证 2/2；工作室流程 1/1，5.2 分钟） |

## 已知缺陷

### 0. Worker 调用真实生图缺少宽高，真实生成必然失败（P0）

- 观测：`execute_tool_job` 的 `generate_image` 分支调用
  `provider.run_task(VisionTask.GENERATE, prompt=..., count=...)`，未传 `width` / `height`；
  `CloudAPIProvider.run_task` 直接调用适配器方法，而 `generate(prompt, width, height, count)`
  需要这两个参数，抛出 `TypeError`，ToolRun 失败。
- 影响：从 UI/API 触发的任何真实文生图都无法完成；Mock 任务不受影响。
- 位置：`backend/app/worker/worker.py`，`generate_image` 分支。
- 期望：传递明确宽高（至少默认 1024×1024），并在后续变更中解析 `aspect_ratio`。
- 处理：已在 `fix-phase-a-blockers` 修复；worker 回归测试与真实生成 E2E 均通过。

### 0.1 Mock inpaint / relight 拒绝 RGBA（P1）

- 观测：`MockVisionProvider.inpaint` / `relight` 用 3 元素向量乘以图像，RGBA 输入报
  `linear: vector must have 1 or 4 elements`。
- 影响：`erase_selection`、`replace_selection`、`replace_background` 的 Mock 管线失败。
- 处理：已在 `fix-phase-a-blockers` 按 band 数选择系数（1/3/4 band），RGBA 回归测试通过；
  Mock 管线 E2E 8/8 通过。

### 1. `aspect_ratio` 曾被 worker 忽略（P1，已修复）

- 观测：会话按 16:9 创建，候选图始终为 1024×1024；选图后画布尺寸被重置为 1024×1024。
- 位置：`backend/app/worker/worker.py` 的 `generate_image` 分支读取默认宽高 1024，但未解析请求中的 `aspect_ratio`。
- 期望：候选尺寸符合请求比例，或明确拒绝不支持的比例。
- 处理：已在 `fix-editor-ux-gaps`（ba3a2c5）修复：API 边界把 `aspect_ratio` 解析为宽高并写入运行参数，worker 透传；`test_api_e2e.py::test_candidates_match_requested_aspect_ratio` 的 `xfail(strict=True)` 已移除。

### 2. `segment-point` 必然 503（P1）

- 观测：当前没有真实 segment provider，接口强制 `mode="real"`，返回 503 `segment.provider_unavailable`。
- 位置：`backend/app/api/segmentation.py::get_segmentation_provider`。
- 期望：Phase B 接入 SAM 后恢复；在此之前前端需明确提示不可用。

### 3. 两个异步工具静默成功（P1）

- 工具：`extract_object_to_layer`、`select_region_by_prompt`。
- 观测：worker 无对应分支，落入通用分支，ToolRun 标记 succeeded 且 `result_data={}`。
- 期望：要么实现，要么显式失败并返回可读错误码。

### 4. `finishReason` 未校验（P2，已修复）

- 观测：上游返回 `finishReason != SUCCESS` 但带 base64 时，适配器仍把图像当作成功结果。
- 位置：`backend/app/providers/adapters.py` 的解码逻辑。
- 处理：`NvidiaGenAIAdapter.generate` 在解码前校验每个 artifact 的 `finishReason`，非 `SUCCESS` 抛非重试 `SERVICE_ERROR`；缺失字段保持兼容。
- 回归保护：`test_nvidia_adapter_errors.py::test_nvidia_adapter_rejects_failed_finish_reason`，`xfail` 已移除并通过。

### 5. 前端缺少异步工具直接入口（P2，已修复）

- 观测：去背景、拆层、局部消除等只能通过自然语言计划触发，Toolbox 没有直接按钮。
- 处理：Inspector 新增 "AI" 标签，提供去背景、拆层（含 OCR 开关）、消除/替换选区、替换背景、重打光、超分的直接入口；能力状态、选区/图层前置条件与运行中的互斥均在面板内处理。
- 验证：`frontend/src/features/ai-tools/__tests__/AiToolsPanel.test.tsx`；`StudioEditorPage.test.tsx` 覆盖 AI 标签打开。

### 6. 基础设施端口不一致（P3）

- 观测：`docker-compose.yml` 将 Postgres 映射到 5432，`.env` 使用 5433。
- 期望：统一端口或文档说明使用本机 Postgres。

## 运行记录

- `fix-phase-a-blockers` 回归：`28 passed`（worker 宽高透传、RGBA inpaint/relight、既有 worker/provider 用例）。
- 修复后 E2E：`24 passed, 1 xfailed`（Mock 8 + API/Worker 16；当时 xfail 为 aspect-ratio，现已随 `fix-editor-ux-gaps` 修复并移除标记）。
- 真实生图经 worker 的 `count=2` 流程在 18:08–18:13 多次成功；NVIDIA 偶发 500 由 `max_retries=1` 重试覆盖。
- Playwright：认证 2/2 通过；工作室流程生成、选图、刷新恢复、图层/裁剪、导出均通过；控制台审计中的 401 来自访客态 `/auth/me`，已加入预期过滤。
- Vitest 已排除 `e2e/**`，避免 Playwright 用例被 Vitest 收集；16 文件 / 57 测试通过。
- strict worker E2E：`1 passed`（6.5s），失败原因为上游 403 stub 触发 `TASK_EXECUTION_FAILED`，未回落 Mock。
- live smoke：`1 passed, 1 skipped`（remove_background 无真实 provider，按设计跳过）。
- preflight 负向验证：worker 停止后相关 E2E `1 skipped`（1.09s）。

## 环境与清理说明

- **strict worker E2E**：已通过（1 passed，6.5s），`fetch_tool_run` 补上了 `error_code` 字段。
- **Vitest**：已通过（16 文件 / 57 测试，67s）。
- **重型 live 用例**（`count=4`、非方图、`schnell`、长/中文 prompt）：本轮执行时 NVIDIA 768 直接返回 90s 读超时（`httpx.ReadTimeout`），前 4 个用例失败后停止；属于上游服务降级，代码未改动。
- **E2E preflight**：停止 worker 并删除健康键后，相关用例正确 `skipped`，恢复 worker 后重新可运行。
- **磁盘 I/O**：外置 USB 盘上的两个递归搜索进程（`ugrep` / `rg`）在同一卷上卡住约 3 小时，是测试导入缓慢的主因；停止后同一组导入从 49s 降到 0.8s。
- **测试数据清理**：Playwright 注册的用户仍留在本地库；自动删除 SQL 被安全审查拦截，可手动执行：
  ```bash
  psql "postgresql://postgres@localhost:5433/ai_photo_studio" \
    -c "DELETE FROM users WHERE email LIKE 'playwright-%@example.test' OR email LIKE 'phase-a-%@example.test';"
  ```

## NVIDIA 上游约束（实测）

| 尺寸 | 结果 |
| --- | --- |
| 512×512 | HTTP 422，非重试错误 |
| 768×768 | 成功，PNG |
| 1024×1024 | 首次成功；并发/连续调用曾出现一次 HTTP 500，worker 会按 `max_retries=1` 重试一次 |

默认 live 用例使用 768×768 控制额度；512×512 作为"安全错误映射"用例保留；1024×1024 带一次重试。

## Phase B 验收清单

每接入一个真实 provider，补以下验收并更新 capability 矩阵：

| 任务 | 待补验收 |
| --- | --- |
| `remove_background` | BiRefNet 抠图质量、alpha 边缘、失败与超时 |
| `segment` | SAM 点选精度、mask 分辨率、Redis 选区绑定 |
| `decompose_layers` | subject/background 语义正确性、遮挡处理 |
| `ocr` | 文字识别精度、坐标映射、置信度过滤、文字层导出 |
| `inpaint` | LaMa / FLUX Fill 局部一致性、mask 外像素保护 |
| `relight` | IC-Light 光影方向与主体保持 |
| `upscale` | 真实超分质量、2x/4x 尺寸与耗时 |

## Phase B Provider 接入状态（2026-11-09）

`FalAdapter` 已实现七个非生图任务；`generate` 仍由 NVIDIA `nvidia-genai` 提供。

| 任务 | 默认模型 | live smoke | 当前本地状态 |
| --- | --- | --- | --- |
| `remove_background` | `fal-ai/birefnet` | `test_real_remove_background_smoke` | 代码就绪；未配置 fal 时仍由 mock 兜底 |
| `segment` | `fal-ai/sam-3/image` | `test_real_segment_smoke` | 同上；支持 prompt 与 point prompts |
| `decompose_layers` | `fal-ai/birefnet` + `fal-ai/flux-pro/v1/fill` | `test_real_decompose_smoke` | 组合管线，一次任务内部两次上游调用 |
| `ocr` | `fal-ai/paddleocr-vl` | `test_real_ocr_smoke` | 代码就绪；无真实 provider 时 `include_text=true` 明确失败 |
| `inpaint` | `fal-ai/flux-pro/v1/fill` | `test_real_inpaint_smoke` | 可用 `task_models` 覆盖为 LaMa |
| `relight` | `fal-ai/iclight-v2` | `test_real_relight_smoke` | 同上 |
| `upscale` | `fal-ai/esrgan` | `test_real_upscale_smoke` | 2x / 4x 输出尺寸由适配器校正 |
| `generate` | NVIDIA `black-forest-labs/flux.1-dev` | `test_real_generation_smoke` | 现有 provider，不变 |

默认模型 ID 于 2026-11-09 对照 fal 模型页核实；平台目录会演进，可用 `task_models` 逐任务覆盖。

### 配置示例

```json
[
  {
    "name": "fal",
    "base_url": "https://fal.run",
    "model": "fal-ai/birefnet",
    "api_key": "<FAL_KEY>",
    "protocol": "fal",
    "priority": 10,
    "tasks": ["remove_background", "segment", "decompose_layers", "ocr", "inpaint", "relight", "upscale"],
    "task_timeouts": {"inpaint": 120, "decompose_layers": 180, "ocr": 60},
    "task_models": {"inpaint": "fal-ai/flux-pro/v1/fill", "ocr": "fal-ai/paddleocr-vl"}
  }
]
```

通过 `CLOUD_PROVIDERS` 环境变量传入；凭据只放本地环境，不提交仓库。

### Live smoke

```bash
cd backend
REAL_PROVIDER_SMOKE=1 \
REAL_PROVIDER_TASKS=remove_background \
uv run pytest tests/test_real_provider_smoke.py -q -m live
```

`REAL_PROVIDER_TASKS` 为逗号分隔白名单；不设置时运行全部已配置任务。每个任务只调用一次上游（`decompose_layers` 内部两次），输入图由本地 Mock 生成，不额外消耗生图额度。

Phase B 完成后执行一次 Phase C：全量回归 + 浏览器 E2E + 性能/安全。

### OCR 文字层（2026-11-10）

`decompose_layers` 新增 `include_text` 参数，默认 `false`：

- `false`：保持原拆层行为，不调用 OCR。
- `true`：拆层后识别文字，主体挖空文字区域，背景通过 `inpaint` 清除原文字，再插入可编辑文字层。原文字不会被保留在栅格图层中。
- OCR 解析到 Mock 时，任务失败并返回 `ocr.provider_unavailable`，不会静默返回"没有文字"；真实 OCR 返回零文字框是成功结果。
- 重复拆层只替换带 `ocr:` 前缀 `source_hash` 的文字层，用户手工文字层保留。
- `decompose_layers` 最坏截止时间提高到 900 秒，worker 总超时保持 960 秒。

验证命令：

```bash
# provider 级 OCR live smoke
cd backend
REAL_PROVIDER_SMOKE=1 REAL_PROVIDER_TASKS=ocr \
uv run pytest tests/test_real_provider_smoke.py -q -m live

# 完整 worker + 导出验收（需要 E2E 全栈与真实 fal 凭据）
E2E=1 uv run pytest tests/e2e/test_live_ocr_layers.py -q
```

已知限制：文字层使用默认字体 `Inter` 与颜色 `#FFFFFF`，不采样原字体/颜色；旋转文字按轴对齐框近似；密集文字图片可能产生较多文字层，v1 不设硬上限。

## 备注

- 真实生图测试受 NVIDIA 免费层配额影响；默认 `count<=2`，重用例需 `LIVE_HEAVY=1`。
- 真实生成图片仅写入测试报告目录与本地存储，不进入仓库。
- E2E 用例会创建唯一测试用户并在 teardown 删除，同时清理本地 `storage/sessions` 与 `storage/users` 目录。

## 文字导出字体依赖

- 画布字体白名单：`Inter`、`system-ui`、`Georgia`、`Courier New`、`Noto Sans SC`。
- 导出端把浏览器别名 `system-ui` 映射为 Pango 的 `sans`；其余字体族缺失时回退 `sans`（见 `render_svc._render_text`）。
- 中文（CJK）文字导出要求运行时安装 CJK 字体（例如 `Noto Sans CJK SC` / `Noto Sans SC`，Linux 可通过 `fonts-noto-cjk` 安装）。缺少 CJK 字体时 Pango 会回退到系统默认字体，可能出现方框或替代字形。
- 验证：`cd backend && uv run pytest tests/test_export_fidelity.py -q`（含 `test_cjk_text_exports_ink`）。
