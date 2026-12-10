## Why

导出合成只应用了 `x`、`y`、`scale_x`、`scale_y`，完全忽略 11 项调色、`rotation`、`flip_x` / `flip_y`、`opacity` 和文字层。用户在前端看到的是调过色、转过、半透明的图，下载得到的却是未处理的原始图层，所见即所得不成立。

## What Changes

- 导出合成按 z-order 应用每个图层的完整变换：`rotation`、`flip_x` / `flip_y`、`opacity`、`crop`。
- 在 pyvips 中复刻 11 项 GLSL 调色数学（exposure、contrast、highlights、shadows、temperature、tint、saturation、vibrance、sharpen、clarity、vignette），保证与 WebGL 渲染一致。
- 渲染 `kind = "text"` 的文字层（字体、字号、颜色、位置）。
- 单张导出与批量 ZIP 导出共用同一保真合成路径。
- 增加像素级/容差对比测试，锁定“导出 == 画布”。

## Capabilities

### New Capabilities

无新增能力；本次变更修正现有导出行为。

### Modified Capabilities

- `cloud-models-sam-and-export`: 导出要求从“可见图层合成”升级为“完整文档保真合成”（调色、变换、透明度、文字层）。

## Impact

- `backend/app/api/export.py`
- `backend/app/services/image_svc.py`（如抽公共渲染）
- `backend/tests/test_export.py`
- 可能新增 pyvips 文字渲染依赖或字体资源
