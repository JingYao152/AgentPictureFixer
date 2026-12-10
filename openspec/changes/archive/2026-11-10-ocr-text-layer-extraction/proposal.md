## Why

当前 `decompose_layers` 只产出主体与背景两层，图片中的文字仍被烘焙在像素里。用户无法修改文案、字号或颜色，Agent 也无法把"把海报上的标题改成……"这类请求映射到可编辑对象。教程第 8 期把"拆出 OCR 文字层"作为拆层的可选能力，本项目已有文字图层契约、文字编辑工具与 provider 任务路由，缺的是一次真实的 OCR 识别、文字区域清除与文字层插入。

本变更补齐这条能力链：拆层时可选识别文字，把原文字从背景与主体中移除，再以可编辑文字层重建；默认行为保持现状。

## What Changes

- 新增 `VisionTask.OCR` 与 provider 契约：输入图片，输出归一化的文字框列表（`text`、`x`、`y`、`width`、`height`、可选 `confidence`），坐标为源图像像素。
- `FalAdapter` 实现 `ocr`，默认模型 `fal-ai/paddleocr-vl`，可通过 `task_models` 覆盖；能力查询把 `ocr` 纳入真实/Mock 报告。
- `MockVisionProvider.ocr` 返回空列表并标注 Mock 来源；不伪造文字。
- `decompose_layers` 工具参数新增 `include_text: bool = False`。为 `true` 时：
  1. 对源图执行 OCR，过滤空文本、退化尺寸与低置信度文字框。
  2. 把文字框按源图像与画布尺寸比例映射到画布坐标。
  3. 生成文字遮罩：主体上挖空文字区域，背景调用现有 `inpaint` 任务清除文字。
  4. 在主体之上插入 `kind="text"`、`role="text"` 的可编辑文字层，字号由文字框高度推导。
  5. 文字层带稳定 `source_hash`；重复拆层只替换 OCR 生成的文字层，保留用户手工创建的文字层。
- `include_text=true` 但 OCR 只能解析到 Mock 时，任务失败并返回稳定的 provider 不可用错误，不静默返回"没有文字"；真实 OCR 返回空列表则是成功的零文字层结果。
- `decompose_layers` 的截止时间从 600 秒提高到 900 秒，覆盖 OCR + 背景修复的额外上游调用；worker 总超时保持 960 秒。
- 确定性规划器识别"拆层 + 文字/OCR"指令并生成 `include_text=true` 的拆层步骤；LLM 规划器通过现有工具 schema 自动获得新参数。
- 测试覆盖：OCR 契约（mocked HTTP）、文字框过滤与坐标映射、文字层插入、幂等、Mock 失败策略、live smoke 与能力矩阵更新。

## Capabilities

### New Capabilities

无新增能力；本变更扩展现有 provider、异步管线、工具与图层契约。

### Modified Capabilities

- `async-pipeline-and-provider`: 新增 OCR 任务契约；拆层支持可选文字识别、文字区域清除与可编辑文字层；明确 Mock/失败语义与超时。
- `provider-registry`: `ocr` 纳入任务路由、能力查询与真实 provider 覆盖；fal 增加 OCR 默认模型。
- `tool-registry-and-dag-planner`: `decompose_layers` 新增 `include_text` 参数，确定性规划器支持文字拆层指令。
- `core-data-contract`: `source_hash` 语义扩展到 OCR 文字层溯源与幂等，文字层约束继续适用。

## Impact

- 后端：`app/providers/tasks.py`、`base.py`、`adapters.py`、`cloud_provider.py`、`mock_provider.py`、`core/config.py`、`worker/worker.py`、`tools/defs.py`、`agent/graph.py`
- 契约：`openapi.json` 与前端生成 SDK（若工具参数进入 API schema）
- 测试：provider 契约、worker、planner、E2E；live smoke 需 fal 凭据
- 文档：`docs/testing/phase-a-report.md` 能力矩阵与 provider 配置示例
- 不涉及：数据库迁移、前端直接工具入口（另见 `direct-ai-tool-entries`）、独立文字提取工具
- 外部依赖：fal OCR 模型调用；`include_text` 默认关闭，不改变现有拆层成本
