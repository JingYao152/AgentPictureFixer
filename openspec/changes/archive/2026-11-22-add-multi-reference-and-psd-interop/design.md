## Context

参见 `proposal.md` 的动机说明。当前 `DashScopeAdapter._request` 已支持多模态 `content` 列表，但 `BaseVisionProvider` 与 `ToolSpec` 仅接收单张 `image_data`；导出服务 `render_svc.py` 仅输出扁平 PNG/JPEG/WebP，工作台仅支持单张栅格图上传建会话。

## Goals / Non-Goals

**Goals:**
- 打通画布多图层作为参考条件（`reference_layer_ids` / `@layer`）传入多模态生图与重绘模型的端到端链路。
- 实现标准分层 `.psd` 的双向导入与导出，使 `decompose_layers` 拆出的文字/主体层可无缝进入 Photoshop，且外部 PSD 可导入工作室由 Agent 编辑。

**Non-Goals:**
- 不支持 Photoshop 智能对象（Smart Object）、矢量形状路径、图层样式（投影/描边）或 CMYK 色彩空间的无损往返；导入时不支持的复杂效果图层按其预渲染栅格像素降级导入。
- 不在单次请求中支持超过 4 张参考图或超过 50MB 的 PSD 文件。

## Decisions

- **多图参考协议与显式能力门控**：
  - 在 `BaseVisionProvider` 的 `generate_image`、`inpaint` 与 `CloudAPIProvider.run_task` 增加可选 `reference_images: list[bytes] | None = None`。
  - `DashScopeAdapter` 将 `reference_images` 依次编码为 `{"image": data_uri}` 放入 `messages[0].content`；`FalAdapter` 对支持多图参考的模型（如 `flux-kontext`）映射 `image_urls`；未声明 `supports_multi_reference` 的适配器在收到非空 `reference_images` 时抛出 `MultiReferenceUnsupportedError`，由 `CloudAPIProvider` 路由到下一个支持该能力的适配器或返回 `provider.multi_reference_unsupported`，绝不静默丢弃参考图。
- **参考图层与画布可见性解耦**：
  - 允许用户将图层设为 `role="reference"` 并默认隐藏（`visible=false`），这样参考图不会遮挡最终导出画面，但仍可在 `AiToolsPanel` 与 `@layer` 补全中被选中并传给模型。
- **PSD 双向解析与写入选型**：
  - 新增 `backend/app/services/psd_svc.py`，导入使用 `psd-tools`（纯 Python + Pillow/NumPy 生态成熟，支持读取图层树、混合模式、透明度、可见性与 TypeLayer 文字内容/字号/颜色/边界框）；导出使用 `pytoshop`（或 `psd-tools` 兼容写入）写入 8-bit RGBA 分层 PSD，每个栅格图层先经 `render_svc` 应用非破坏性调色与变换后写入对应图层通道，文字图层同时写入文字元数据与栅格化预览像素以保证跨软件打开可见。
  - 导入限制：单文件 ≤ 50MB、最多解析 50 个图层（超出时合并或拒绝并给出明确错误码），防止恶意超大 PSD 耗尽内存。

## Risks / Trade-offs

- **不同云端模型对多图参考的语义理解差异** → 在 `planner.py` 系统提示中约定按顺序引用参考图（如“参考图 1 为主体，参考图 2 为背景/风格”），并在 `AiToolsPanel` 展示参考图序号徽标。
- **PSD 文字图层字体在服务端缺失或跨平台名称不一致** → 导入时保留原始字体名并在缺失时回退 `Inter` / `Noto Sans SC`；导出时附带 Pango 栅格化像素缓存，确保在 Photoshop 打开时视觉不走样。
- **大尺寸 PSD 导入耗时较长** → 限制 50MB 与 50 图层上限，并在 `asyncio.to_thread` 中执行解析，避免阻塞 FastAPI 事件循环。
