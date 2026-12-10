## Context

`LayerNode` 已含 `text_content`、`font_family`、`font_size`、`font_color`；`TextLayerNode` 用 Konva.Text 渲染；`render_svc._render_text` 用 pyvips / Pango 导出；`Toolbox` 已有 Text 按钮；`useDocumentHistory` 已有 `pushDocument` / `updatePreview` / `commitPreview` 与 500ms 防抖 PATCH；`plan_svc._apply_sync_tool` 执行服务端同步工具。缺口是创建 / 编辑入口、工具契约与 Inspector 控件。

## Goals / Non-Goals

**Goals:**

- 点击画布即可创建文字层并立即编辑；双击已有文字层进入编辑。
- 编辑、字体、字号、颜色全部走同一条文档更新与持久化路径。
- 服务端 Agent 计划也能创建 / 修改文字层。

**Non-Goals:**

- 不做 OCR 提取文字层、文字描边 / 阴影 / 渐变、多文本框排版、富文本。
- 不做字体上传或任意系统字体；只提供白名单。
- 不改导出渲染器，除非字体映射测试暴露问题。

## Decisions

1. **两个工具：`add_text_layer` + `update_text_layer`，而不是拆成改文案 / 改字体多个工具。**
   - `add_text_layer`: `text`、`font_family`、`font_size`、`font_color`、`x`、`y`、`name`。
   - `update_text_layer`: `layer_id` + 上述可选项；只接受 `kind="text"`。
   - 移动 / 缩放 / 旋转 / 透明度 / 排序 / 删除复用已有工具。
   - 替代方案：`set_layer_text` 只改文案 + Inspector 直接改字段。否决：Agent 无法一次完成字体 / 颜色修改。

2. **工具总数 21 → 23，spec 中保留旧 requirement 名称但更新正文。**
   - OpenSpec 的 MODIFIED 要求 header 与主 spec 完全匹配，因此保留 “Unified 21 ToolRegistry Architecture” 作为历史名称，正文写 23；避免 rename + modify 的归档歧义。

3. **内联编辑用 DOM textarea 覆盖层，不用 Konva 自绘光标。**
   - `TextEditOverlay` 用 Konva 节点的绝对变换矩阵计算屏幕位置、宽高、旋转、缩放与翻转；字体、字号、颜色、行高跟随图层；背景透明、无边框；编辑时隐藏底层 Konva 文本，避免双影。
   - 创建与键入期间用 `updatePreview` 更新文档预览，提交时 `commitPreview`，取消或空文本用 `discardPreview`；一次编辑 = 一条 history，创建本身不额外产生 history。
   - 提交后切回 Select 工具并保持图层选中，避免下一次点击又创建文字层。
   - 处理 IME：`compositionstart/end` 或 `nativeEvent.isComposing` 时 Enter 不提交，避免中文输入法选词被当作提交。
   - 文本域获得焦点时，`useDocumentHistory` 的 ⌘Z 监听已经跳过 input / textarea，不会误触发行级撤销。

4. **新建默认值与空文本策略。**
   - 默认 `text_content=""`（进入编辑后显示占位）、`font_family="Inter"`、`font_size=32`、`font_color="#FFFFFF"`、`role="text"`、`kind="text"`、`z_index` 置顶。
   - 点击位置用 `stage.getRelativePointerPosition()` 转成画布坐标；图层 `transform.x/y` = 点击点。
   - 新层提交空文本 → 删除且不产生 history；已有层改成空文本 → 删除并产生一条 history。

5. **字体白名单。**
   - `Inter`（默认）、`system-ui`、`Georgia`、`Courier New`、`Noto Sans SC`。
   - 浏览器端直接用 CSS 字体名；导出端 `_render_text` 继续用 Pango 名称，失败回退 `sans`。`system-ui` 在导出端映射为 `sans`，`Noto Sans SC` 缺失时回退 `sans`。
   - 替代方案：任意字体输入。否决：浏览器与服务端字体集不一致，导出必然失真；白名单可逐步扩展。

6. **检查器复用 `onUpdateLayer`，并补齐文字字段处理。**
   - 文字区放在 Adjustments 标签内、调色组之前；仅 `activeLayer.kind === "text"` 显示。
   - 字号用数字步进（整数、1–1000）；颜色用原生 `<input type="color">`；字体族用 `<select>`。
   - 内容编辑用 textarea，`onBlur` 提交。
   - 现有 `StudioEditorPage.handleUpdateLayer` 只处理 opacity / visible / locked / transform，必须扩展文字字段（或新增 `onUpdateTextLayer`），否则 Inspector 的修改会被静默丢弃。

7. **服务端计划执行。**
   - `_apply_sync_tool` 增加两个分支；`add_text_layer` 追加 LayerNode 并设 active；`update_text_layer` 校验 kind 后更新字段，使用 `model_dump(exclude_unset=True)` 只写入显式提供的字段。
   - 确定性关键词兜底规划器不强制支持文字（非目标）；LLM 规划器通过工具签名自动获得能力。

8. **字体校验与导出映射。**
   - `font_color` 在 Pydantic schema 中用 regex 校验 hex / rgba；`font_family` 使用 `min_length=1`。
   - `add_text_layer` / `update_text_layer` 的 `font_size` 复用 `[1, 1000]`。
   - 导出端把 `system-ui` 映射为 Pango 的 `sans`；其余字体缺失时回退 `sans`。CJK 文本需要运行时存在 CJK 字体（例如 Noto Sans CJK），在部署文档中记录；没有 CJK 字体时回退字体可能渲染方框，作为已知限制。

9. **画布摘要包含文字内容。**
   - `build_canvas_context` 为 text 图层追加截断后的 `text_content`（例如前 40 字符），否则 Agent 只能看到图层名，无法判断该改哪一层。

## Risks / Trade-offs

- [字体在浏览器与导出端不一致] → 白名单 + 导出回退 + 保真测试；后续可打包字体。
- [内联覆盖层在缩放 / 平移下错位] → 用 Konva 节点的绝对变换计算；加 Vitest / 手测覆盖 100%、200%、fit 三种缩放。
- [IME Enter 误提交] → 显式 `isComposing` 守卫 + 测试。
- [空文本层残留] → 提交时删除；图层列表与导出都会跳过空文本。
- [文字层的调色在画布与导出端不一致] → 画布不经过 WebGL 调色，导出会对文字应用 adjustments；新层默认零调整，暂不扩展调色到文字，记录为已知限制。

## Migration Plan

1. 后端先加工具与 plan 执行分支，跑测试；工具不暴露 API，无迁移。
2. 前端加覆盖层、文字区与接线；旧文档无文字层不受影响。
3. 回滚：移除前端入口即可；已有文字层仍可渲染 / 导出。
