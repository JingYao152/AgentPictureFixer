## Why

当前规划器仅向 LLM 发送纯文本图层摘要，Agent 看不到画布像素、色彩倾向、过曝/欠曝或文字排版问题，无法定位画面中的具体物体或给出基于真实画面的修图参数。同时，`erase_selection` 与 `replace_selection` 的 `mask_asset_id` 在 Schema 中为必填项，导致 Agent 无法在一次多步 DAG 中先调用 `select_region_by_prompt` 再紧接着执行局部消除或替换。

## What Changes

- 新增 `vision_observe_svc`：复用 `render_document` 在后端渲染长边 ≤768px 的 JPEG 画布缩略图（对栅格源图预降采样以控制耗时），当存在活跃选区时叠加半透明洋红高亮与白色轮廓，并以 `(revision_id, mask_asset_id)` 为键在 Redis 缓存 5 分钟。
- 新增 `pyvips` 量化图像体检（`ImageDiagnostics`）：计算平均亮度、动态范围、高光/暗部裁切率、RGB 通道均值偏移、拉普拉斯锐度，以及基于 `render_svc._render_text` 真实尺寸与旋转矩阵的文字越界和 WCAG 对比度检测。
- 升级多模态规划上下文组装：历史消息仅保留纯文本与工具摘要，仅当前最新一条 `HumanMessage` 附带画布缩略图与 `ImageDiagnostics`；新增 `planner_vision_enabled` 与可选 `vlm_model` 配置，支持单阶段多模态规划与两阶段视觉描述降级。
- **BREAKING（Schema 放宽）**：将 `EraseSelectionParams.mask_asset_id` 与 `ReplaceSelectionParams.mask_asset_id` 改为可选 `uuid.UUID | None = None`，并在 `validate_dag_plan` 与 `POST /api/sessions/{session_id}/execute-tool` 增加上下文感知校验（无显式 `mask_asset_id` 时要求存在活跃选区或上游 `select_region_by_prompt` 依赖），无选区时返回 `422 selection.required`。

## Capabilities

### New Capabilities
- `vlm-canvas-observation`: 后端画布缩略图渲染（含选区叠加与缓存）、`pyvips` 量化图像体检与多模态规划上下文组装。

### Modified Capabilities
- `tool-registry-and-dag-planner`: 放宽 `erase_selection` / `replace_selection` 的 `mask_asset_id` 必填约束，并在 DAG 校验与工具派发入口强制校验选区前置条件。
- `error-contract`: 新增 `selection.required` 错误码并在无选区调用选区编辑工具时返回 422。

## Impact

- 配置与服务：更新 `backend/app/core/config.py`；新增 `backend/app/services/vision_observe_svc.py` 与 `backend/app/schemas/vision_observe.py`。
- 规划与校验：更新 `backend/app/agent/planner.py`、`backend/app/agent/graph.py`、`backend/app/agent/validator.py`、`backend/app/tools/defs.py`、`backend/app/api/sessions.py`、`backend/app/core/errors.py`。
- 前端与本地化：运行 `pnpm gen:api`；在 `en.json` / `zh-CN.json` 补充 `selection.required` 错误文案。
- 依赖：复用现有 `pyvips`、`Redis` 与 `langchain_openai`，不引入新第三方库，不新增数据库迁移。
