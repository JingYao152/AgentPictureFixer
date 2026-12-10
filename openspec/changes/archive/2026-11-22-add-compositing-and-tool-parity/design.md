## Context

参见 `proposal.md` 的动机说明。当前 `LayerDocument` v1.0 仅支持 `opacity` 与 `z_index`，`render_svc.py` 固定使用 `pyvips.enums.BlendMode.OVER`，选区蒙版仅保存在 Redis（24h TTL），`AiToolsPanel.tsx` 仅暴露 7/11 个异步工具，且 `_run_inpaint` 与 `_run_outpaint_and_upscale` 存在覆盖整图或拍平图层的问题。

## Goals / Non-Goals

**Goals:**
- 在不破坏历史 `LayerDocument` JSONB 数据的前提下，为图层增加混合模式与持久化非破坏性 Alpha 蒙版，并保证前端 Konva/WebGL2 与后端 `pyvips` 渲染一致。
- 暴露全部 11 个异步 AI 工具与画布内图片图层导入/候选图插入图层能力。
- 让局部重绘结果以“羽化蒙版 + 自动色彩匹配参数”的独立补丁图层落地，并修复扩图拍平图层的问题。

**Non-Goals:**
- 本阶段不引入浏览器端 WebGPU SAM-2 推理（点选分割继续复用现有 `/segment-point`）。
- 本阶段不实现图层编组文件夹（`group`）或矢量形状图层。

## Decisions

- **向后兼容扩展 `LayerNode`（保持 `schema_version="1.0"`）**：在 `LayerNode` 新增 `blend_mode`（默认 `"normal"`）、`mask_asset_id`（默认 `None`）与 `mask_inverted`（默认 `False`）。历史 Revision 反序列化无需数据迁移即可直接读取。
- **双端混合模式与蒙版合成对齐**：
  - 首批支持 5 种高频且 Konva `globalCompositeOperation` 与 `pyvips.enums.BlendMode` 均原生支持的模式：`normal`（`OVER`）、`multiply`（`MULTIPLY`）、`screen`（`SCREEN`）、`overlay`（`OVERLAY`）、`soft_light`（`SOFT_LIGHT`）。
  - 前端 `RasterLayerNode` 在 WebGL2 调色输出后，若存在 `mask_asset_id`，在离屏 2D Canvas 上用 `destination-in`（或反转后 `destination-out`）合成蒙版 Alpha，再交给 `<KonvaImage globalCompositeOperation={...} />`；后端 `render_svc.py` 在 `_apply_opacity` 前将蒙版灰度通道乘入图层 Alpha，并在 `_composite_layer` 传入对应 `pyvips.enums.BlendMode`。
- **画布内导入与资产归属校验**：复用现有 `POST /api/assets/upload` 上传图片，前端通过 `useDocumentHistory` 追加新 `LayerNode` 并走防抖 `PATCH /api/sessions/{id}`。在 `update_session` 中对新增的 `asset_id` / `mask_asset_id` 校验 `Asset.user_id == current_user.id`，防止跨用户资产引用。`select-candidate` 新增可选 `mode: Literal["replace", "insert_layer"] = "replace"`，保持旧客户端兼容。
- **局部重绘色彩匹配转化为非破坏性 `ColorAdjustments`**：`_run_inpaint` 对选区蒙版做轻量高斯羽化后保存为补丁图层的 `mask_asset_id`，并对比选区外环（dilated ring）源像素与生成区域边缘像素的均值亮度与红蓝通道差，映射为有界 `exposure`、`contrast`、`temperature` 初始值写入新图层 `adjustments`（而非直接烘焙像素），用户可随时用 `ScrubberSlider` 微调或一键归零。
- **扩图保留非背景图层**：`_run_outpaint_and_upscale` 先渲染当前底图（或仅背景层）进行扩图与超分，再将原有 `subject` / `object` / `text` 图层按 `(offset_x, offset_y)` 平移并按 `scale` 缩放坐标，避免丢失可编辑文字与抠图主体。

## Risks / Trade-offs

- **Konva 与 `pyvips` 混合模式在半透明边缘的细微差异** → 仅开放 5 种标准 Porter-Duff/PDF 混合模式，并在 `test_export_fidelity.py` 增加混合模式与蒙版导出像素容差回归测试。
- **自动色彩匹配在极端高对比边缘可能过调** → 将自动估算的 `exposure`/`contrast`/`temperature` 限制在 `[-0.35, 0.35]` 安全区间，且作为可编辑 `ColorAdjustments` 暴露给用户随时重置。
- **蒙版资产随会话长期保留增加存储占用** → 仅在绑定为图层蒙版时持久化为 `Asset`，临时画笔选区仍沿用 Redis 24h TTL。
