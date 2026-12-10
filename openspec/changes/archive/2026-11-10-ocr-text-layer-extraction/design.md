## Context

现有拆层链路由 `decompose_layers` 工具触发：worker 调用 `VisionTask.DECOMPOSE_LAYERS`，provider 在内部组合去背景与背景修复，返回 `subject` / `background` 两份字节；worker 只替换被拆的源图层，保留其他图层。文字图层契约（`kind="text"`、`text_content`、`font_family`、`font_size`、`font_color`、`source_hash`）与文字编辑工具已经存在，但没有任何任务能生成文字层。

Provider 侧已有 `VisionTask` 枚举、按任务路由、能力查询与 `fal` 协议；`include_text` 能力只缺一个 OCR 任务。参考教程的 `split_layers` 通过 `include_text` 在拆层时识别文字，先擦除主体与背景中的原文字，再按文字框插入可编辑层；本设计沿用这个产品语义，但把 OCR 放在云端 fal 上，避免引入本地 ONNX 模型与额外部署体积。

## Goals / Non-Goals

**Goals:**

- 拆层可选识别文字，生成可直接编辑、可导出的文字层。
- 原文字从主体与背景中移除，避免可编辑文字与原像素叠影。
- 默认不改变现有拆层成本与行为。
- OCR 输出与 provider 解耦：换模型不改 worker，换 provider 不改文字层映射。
- 重复拆层不产生重复文字层，不删除用户手工创建的文字层。

**Non-Goals:**

- 不做独立的"只提取文字、不拆层"工具；本变更只扩展 `decompose_layers`。
- 不做字体匹配、文字颜色采样或旋转文字恢复；文字层使用默认字体与颜色，用户可再编辑。
- 不做前端直接工具入口或"同时拆出文字"开关；入口由后续 `direct-ai-tool-entries` 变更承载，本变更通过 API / Agent 参数触发。
- 不引入本地 OCR / ONNX / GPU 依赖。
- 不改变现有拆层对用户文字层与已提取物体层的保留语义。

## Decisions

1. **扩展 `decompose_layers`，而不是新增独立工具。**
   - 教程与产品语义都把文字提取作为拆层的一部分；复用现有源图层替换、Revision 提交、幂等与错误处理，工具数量不增加。
   - 替代方案：新增 `extract_text_layers`。否决原因：需要独立的图层替换与背景修复语义，且与拆层重复；只提取文字的轻量路径留待有明确需求时再拆。

2. **新增 `VisionTask.OCR`，不复用 `SEGMENT`，也不引入本地 OCR。**
   - `segment` 返回 alpha mask，OCR 返回文本、坐标与置信度，输出契约不同；混用会让 provider 路由与能力查询失真。
   - 全云视觉决策已经确定：非生图任务走 fal。本地 `rapidocr-onnxruntime` 会引入模型下载、ONNX Runtime 与镜像体积，且与当前 provider 抽象不一致。
   - 默认模型 `fal-ai/paddleocr-vl`，通过 `task_models[ocr]` 覆盖；模型 ID 在实现时对照 fal 当前目录锁定。

3. **Provider 输出归一化文字框，坐标保持源图像像素。**
   - 上游模型返回的字段名、坐标顺序与置信度语义各不相同；在适配器出口统一为 `text`、`x`、`y`、`width`、`height`、可选 `confidence`。
   - 坐标不在 provider 内缩放；worker 拿到源图尺寸后统一映射到画布，避免 provider 猜测画布状态。
   - 过滤规则（空文本、2px 以下、置信度 < 0.5）放在系统内统一执行，Mock 返回空列表，避免伪造文字。

4. **先 OCR，再移除文字：主体挖空，背景用现有 `inpaint` 修复。**
   - 文字层若直接叠在原像素上，字体差异与抗锯齿会留下叠影；必须先清除原文字。
   - 主体是 RGBA 抠图，按文字框把 alpha 打成透明即可，不需要上游调用。
   - 背景需要真实的像素修复，复用 `VisionTask.INPAINT` 与现有 fal fill 模型；prompt 使用"移除文字并自然修复背景"。
   - 替代方案：本地模糊/均值填充。否决原因：文字常跨越纹理与渐变，简单填充质量不足；且需要新增图像算法依赖。
   - 代价：`include_text=true` 时多一次 OCR 与一次 inpaint 上游调用；默认关闭，成本可控。

5. **文字层样式取确定性的最小映射。**
   - 每个文字框一个文字层，位置取框左上角，`font_size = max(10, round(height * 0.72))`，字体与颜色使用现有默认值（`Inter`、`#FFFFFF`）。
   - 不采样原文字颜色、不做字体识别：OCR 不提供这些信息，猜测会带来更大的视觉偏差；文字层可编辑，用户可修正。
   - 文字层按阅读顺序插入在主体之上、已有用户图层之下或之上？选择插入在主体之后、其他已有图层之前会改变叠放语义；更简单的做法是追加到文档顶部并保持阅读顺序，确保文字可见。实现时以"主体之上、OCR 文字层按阅读顺序排列"为准。

6. **Mock OCR 直接失败，不静默返回零文字。**
   - 真实 OCR 返回空列表是合法结果；Mock 返回空列表无法与"图中没有文字"区分，会误导用户。
   - `include_text=true` 且 OCR 来源为 Mock 时，worker 抛出 `ocr.provider_unavailable`，ToolRun failed，SSE 返回稳定错误码。
   - 替代方案：持久化 `simulated` 并提示。否决原因：没有文字层可承载 provenance，提示容易被忽略；失败更诚实。

7. **幂等使用 `source_hash` 约定，不新增图层字段。**
   - OCR 文字层的 `source_hash` 使用固定前缀加稳定摘要；重复拆层时 worker 只移除带该前缀的文字层，再插入新层。
   - 用户手工创建的文字层没有该标记，必须保留；已提取物体层与背景/主体不受影响。
   - 替代方案：新增 `origin` 字段。否决原因：需要改图层契约、OpenAPI 与前端类型，收益仅是语义更显式；`source_hash` 已是为派生层幂等设计的字段。

8. **超时按最坏调用链调整。**
   - `decompose_layers` 从 600 秒提高到 900 秒：拆层本身可能包含去背景 + 背景修复两次调用，`include_text=true` 再增加 OCR 与一次 text-mask inpaint。
   - worker 总超时保持 960 秒，仍在 ARQ backstop 之下；`TOOL_DEADLINE_SECONDS` 与 `worker_job_timeout_seconds` 的关系不变。

9. **测试分三层。**
   - 单元：文字框过滤、坐标缩放、字号推导、幂等清理、Mock 失败。
   - mocked HTTP：fal OCR 请求形状、鉴权、响应解码、错误映射；默认 pytest 零外网。
   - live：`REAL_PROVIDER_TASKS=ocr` 的 smoke，使用本地生成的小图，验证真实返回与能力矩阵。

## Risks / Trade-offs

- [fal OCR 模型 ID 或响应 schema 漂移] → 模型 ID 可配置；mocked 契约测试固定归一化出口；实现时用 live smoke 验证默认 ID。
- [OCR + inpaint 增加延迟与费用] → `include_text` 默认关闭；仅显式请求时发生；deadline 已上调。
- [旋转文字或艺术字识别框不准] → OCR 通常返回轴对齐框；旋转文字可能被近似覆盖。文字层仍可手动旋转修正，作为已知限制记录。
- [字体与颜色不匹配原图] → 不猜测字体/颜色，使用默认值并保持可编辑；视觉还原不是本变更目标。
- [文字区域修复出现纹理伪影] → 复用真实 inpaint 模型；失败时整个任务失败，不提交半成品。
- [密集文字图片产生大量文字层] → v1 不设硬上限；先观察真实样本，若出现文档膨胀或画布性能问题，再在后续变更中加入上限与排序策略。
- [Mock 模式下 `include_text` 不可用] → 返回 `ocr.provider_unavailable` 与可读错误；前端能力徽章在后续直接入口变更中展示。

## Migration Plan

1. 合入 provider 契约与 worker 分支；`include_text` 默认 `false`，现有拆层行为与成本不变。
2. 在 `CLOUD_PROVIDERS` 的 fal 配置中把 `ocr` 加入 `tasks`，按需配置 `task_models.ocr`；能力查询开始报告 `ocr` 的真实/Mock 状态。
3. 通过 API 或 Agent 以 `include_text=true` 触发一次真实拆层，验证文字层、原文字清除与导出。
4. 回滚：从 provider 的 `tasks` 移除 `ocr`，或调用方不再传 `include_text=true`；已生成的文字层是普通文档数据，保留不影响旧版本读取。无需数据库迁移。

## Open Questions

- `fal-ai/paddleocr-vl` 的具体响应字段与置信度语义需要在实现时用真实请求确认；由于适配器出口已归一化，字段差异只影响一个适配器方法，不改变 specs 或任务拆分。
- 0.5 的置信度阈值可能需要根据真实样本微调；实现时集中为常量，调整不影响契约。
