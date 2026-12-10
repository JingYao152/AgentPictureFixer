## Context

worker 已有六个分支（`generate_image`、`remove_background`、`decompose_layers`、inpaint 三类、`replace_background`/`relight`、`outpaint_and_upscale`/`upscale`），其余 `ASYNC_WORKER` 工具落入 `else` 默认分支并直接标记 succeeded。`select_region_by_prompt` 与 `extract_object_to_layer` 已在 `tools/defs.py` 注册但无分支；`replace_background` 与 `relight` 共用分支；`outpaint_and_upscale` 与 `upscale` 共用分支且忽略 target 尺寸。选区状态由 `SelectionService` 以 `selection:{session}:{revision}` 存 Redis。导出 / 扁平化已有 `render_svc.render_document`。`LayerNode` 目前没有提取来源标识。

## Goals / Non-Goals

**Goals:**

- 四个工具的行为与名称一致；未处理工具显式失败。
- 选区类工具不产生 Revision；图像类工具产生一个 Revision 并记录 provenance。
- 幂等：同一源图层 + 同一 mask 的提取不重复出层。
- 离线可测：mock provider 下也能验证图层、选区、Revision、事件。

**Non-Goals:**

- 不做 OCR 文字层、接触阴影（AI Shadows）与 IC-Light 边缘融合；换背景只做抠图 + 生背景 + 合成。
- 不改 plan DAG 引擎、不改 SSE 协议、不改前端选区 UI。
- 不做多步组合的中间产物保留（扩图会拍平文档）。

## Decisions

1. **`source_hash` 放在 `LayerNode`，而不是查 ToolRun 历史。**
   - 值 = SHA-256(`source_layer_id` + `mask_asset_id`) 的前 16 位十六进制；提取出的 object 图层携带它。
   - 用源图层 id 而非 `asset_id`：打孔会把源图层的 `asset_id` 换成新资产，按资产计算会让第二次提取算出不同摘要，幂等失效。
   - 提取前扫描当前 revision 图层，命中则直接返回既有图层 id；这比查询历史 ToolRun 简单，且不依赖运行记录保留策略。
   - 替代方案：查询 `ToolRun.result_data`。否决：历史保留策略未定义，且需要额外查询；替代方案：用图层名匹配。否决：不可靠。

2. **提取使用全尺寸抠图，不用 bbox 裁切。**
   - 新图层资产与源图层同尺寸、同 transform、z-index 在源之上；透明区域保留。这样旋转 / 缩放 / 翻转都天然对齐，避免 bbox 坐标换算。
   - 同时在新的 revision 中把源图层的同区域打成透明（生成新的源资产），避免对象重复出现。
   - 源图层本身已是 `role="object"` 时拒绝提取（已独立）。

3. **`select_region_by_prompt` 只写选区，不写文档。**
   - 调用 `SEGMENT(prompt=...)`，保存 mask Asset，`SelectionService.commit(session, revision, mask_id)`，返回 mask id。
   - 没有当前 revision 时失败；没有真实 provider 时按 hybrid / real 模式失败或披露 mock 回退。
   - `step_completed` 的 `result_data` 只带 mask id 与 provenance，不产生新 revision。

4. **`replace_background` 用“抠图 + 生成背景 + 合成”。**
   - 目标图层 = 参数 `layer_id` → active layer → 第一张 raster。
   - `REMOVE_BACKGROUND` 得到前景（同尺寸 RGBA），用它替换目标图层资产并设 `role="subject"`。
   - `GENERATE(prompt, canvas_width, canvas_height, count=1)` 得到背景，按 cover 裁切 / 缩放到画布，插入 z=0 的新背景图层，其余图层 z+1。
   - 不调用 `RELIGHT`；provenance 记录两次调用。任一步失败则整个任务失败。
   - 替代方案：直接用图上编辑模型换背景（参考教程做法）。否决：项目已有 BiRefNet + 生成模型，组合语义更可控，也符合产品架构。

5. **`outpaint_and_upscale` 先拍平再扩图。**
   - 用 `render_document(current_doc, asset_bytes, scale=1.0)` 得到当前画布 PNG。
   - 目标画布 = `target_width × target_height`；源图按 contain 缩放居中；新增边界区域生成 mask=255，其余 0；`INPAINT(mask, prompt)` 补全。
   - `scale > 1` 时再 `UPSCALE`；最终画布 = target × scale。
   - 结果文档替换为单个 base 图层（identity transform）；旧图层被烘焙进输入，靠 Revision 历史回退。
   - 替代方案：保留图层并平移坐标。否决：旋转 / 缩放下的边界坐标与 mask 对齐复杂，首版不值得。

6. **进度与失败统一。**
   - 每个分支至少发 15 / 40 / 75 / 100 四个进度；复用现有 `_lock_running_run` + `publish_session_event`。
   - 默认分支改为抛 `ValueError`，由现有异常路径写 failed + error 事件，使用现有 `TASK_EXECUTION_FAILED` 错误码。

7. **测试用 fake provider + 真实 pyvips。**
   - fake provider 返回确定性 PNG（纯色 / 透明），断言图层数量、role、transform、`source_hash`、Revision 号、selection Redis 键。
   - 失败场景让 fake provider 抛 `AdapterError`；strict 模式断言不落 mock。

8. **入队前校验工具与参数。**
   - `execute-tool` 端点先 `tool_registry.get_required(tool_name)`，拒绝非 `ASYNC_WORKER` 工具，再 `spec.validate_params(input_params)`；校验失败返回 422 `REQUEST_VALIDATION_FAILED`，不创建 ToolRun。
   - 替代方案只在 worker 内校验。否决：用户会先拿到 202，再等一个必然失败的作业；入队前拒绝更诚实。
   - worker 仍保留一次校验，防止历史队列或内部调用绕过 API。

9. **扩图结果受文档上限约束。**
   - `OutpaintUpscaleParams` 增加 `model_validator`：`target_width * scale <= 8192` 且 `target_height * scale <= 8192`，否则参数校验失败。
   - 换背景生成背景时，生成尺寸取 `min(canvas, 4096)`，再 cover 缩放 / 裁切到画布；避免超过生成模型尺寸上限。

10. **提取图层保持源图层外观。**
   - 新 object 图层复制源图层的 `transform`、`opacity` 与 `adjustments`，z-index 紧随源图层之上；这样在移动前视觉上与原图一致。
   - 源图层必须是 `kind="raster"` 且带 `asset_id`；text 图层或无资产图层直接失败。

## Risks / Trade-offs

- [拍平扩图丢失图层可编辑性] → 明确写入 spec / 任务；用户可用 Revision 回退；后续如需保留图层可另开变更。
- [换背景后前景边缘生硬] → 首版不做阴影 / IC-Light；记录为非目标，后续接入 relight。
- [source_hash 增加文档体积] → 16 字符字符串，可忽略。
- [mock 下选区是椭圆] → 只用于离线结构验收；live / real 模式走真实 SAM。
- [提取时源图层被打孔，若用户只想复制对象] → 这是“提取”语义；复制对象应另开工具（非目标）。

## Migration Plan

1. 先加 `source_hash` 字段并跑 `pnpm gen:api`；旧文档反序列化不受影响。
2. 部署 worker 分支；未处理工具从“成功”变“失败”是行为收紧，需要在发布说明中标注。
3. 回滚：恢复 worker 默认分支或回退提交；文档字段可保留（前端忽略）。
