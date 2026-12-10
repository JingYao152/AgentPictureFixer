## Context

在 `add-agent-conversation-and-revisions` 建立多轮对话底座后，规划器仍只能看到纯文本图层摘要，无法感知画面像素、色彩倾向、过曝/欠曝或文字排版问题；同时 `erase_selection` / `replace_selection` 的 `mask_asset_id` 必填约束阻塞了“先文本选区再局部消除/替换”的多步规划。详见 `proposal.md`。

## Goals / Non-Goals

**Goals:**
- 让规划器在每次对话/规划前看到当前画布的 ≤768px 缩略图（含选区高亮）与 `pyvips` 量化体检指标。
- 兼容支持多模态工具调用的 VLM 与仅支持纯文本工具调用的规划模型（两阶段降级）。
- 解除 `erase_selection` / `replace_selection` 的 `mask_asset_id` 必填阻塞，同时防止无选区空跑云端 API。

**Non-Goals:**
- 不在前端引入截图上传接口（由后端统一渲染，保证与导出及后续 Verify 阶段一致）。
- 不在本阶段实现执行后自动验收闭环（由 `add-agent-verify-loop` 负责）。

## Decisions

### 1. 后端 `pyvips` 预降采样渲染缩略图 + Redis 缓存
- **选择**：在 `vision_observe_svc.py` 中先按 `thumb_scale = min(1.0, 768 / max(w, h))` 对栅格图层做 `pyvips` 预降采样，再复用 `render_svc` 的调色与合成逻辑输出 JPEG（`Q=80`），并以 `vision_thumb:{revision_id}:{mask_asset_id or 'none'}` 缓存 5 分钟。
- **理由**：避免 4K/8K 原图先跑全分辨率调色再缩放带来的 CPU 峰值，单次渲染控制在 ~50ms 内，且连续追问命中缓存零开销。
- **替代方案**：前端 `stage.toDataURL()` 上传截图 → 无法在 Worker 后台 Verify 阶段复用，且受浏览器视口缩放/裁剪影响，放弃。

### 2. 量化体检（`ImageDiagnostics`）与 VLM 协同
- **选择**：用 `pyvips` 计算 `mean_luma`、`luma_std`、`highlight_clip_pct`、`shadow_clip_pct`、`channel_means`、`sharpness_score`，并复用 `render_svc._render_text` 获取真实文字栅格尺寸结合 `Transform2D` 旋转矩阵计算 4 角点包围盒与背景对比度。
- **理由**：VLM 擅长语义定位（“右上角路人”、“背景偏暗”），但不擅长精确估算曝光/色偏数值；量化指标既能辅助规划参数，也能直接被后续 Verify Level 1 复用。

### 3. 单阶段多模态 vs 两阶段 `vlm_model` 降级
- **选择**：默认单阶段（仅最后一条 `HumanMessage` 附带 `image_url` + `ImageDiagnostics`，历史消息剥离图片）；当配置了独立的 `vlm_model` 时，先由 `vlm_model` 生成 ≤120 字视觉描述拼入 `canvas_context`，再交给纯文本 `planner_model`。
- **理由**：兼顾主流多模态模型（如 Gemini / GPT-4o / Qwen-VL）的低延迟与纯文本工具调用模型的兼容性，同时防止多轮历史图片撑爆上下文窗口。

### 4. 选区契约放宽与上下文感知校验
- **选择**：将 `EraseSelectionParams.mask_asset_id` 与 `ReplaceSelectionParams.mask_asset_id` 改为 `uuid.UUID | None = None`，并在 `validate_dag_plan` 与 `execute_tool` 入口校验“显式 `mask_asset_id` / 活跃选区 / 上游 `select_region_by_prompt` 依赖”三者至少满足其一。
- **理由**：既打通 `select_region_by_prompt -> erase_selection` 两步规划，又堵住 `worker.py:1212` 在无选区时生成全黑 Mask 空跑云端 API 的漏洞。

## Risks / Trade-offs

- **[Risk] 某些 OpenAI 兼容网关在 `image_url` 与 `tools` 同传时报错** → **Mitigation**：捕获多模态调用异常或通过 `vlm_model` 配置自动切换两阶段模式，保证规划链路不中断。
- **[Risk] 选区叠加颜色与原图主色调接近导致 VLM 看不清选区** → **Mitigation**：使用高饱和洋红半透明填充（`rgba(255, 45, 85, 0.40)`）叠加白色 2px 轮廓线，并在 Prompt 中明确说明。
- **[Risk] `EraseSelectionParams` 放宽后旧测试若依赖 Pydantic 报缺参错误会受影响** → **Mitigation**：在 `validate_dag_plan` 与 `execute_tool` 保留严格校验，并更新对应单测断言 `selection.required` / `PlanValidationError`。
