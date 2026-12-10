## Why

编辑器当前使用模拟进度和重复示例图，用户提交提示词并未触发真实生图；浮动控件分散、画布利用率偏低，影响编辑效率。

## What Changes

- 将生图入口连接到真实会话、异步任务、结果资产及候选图选择，展示实际进度和失败状态。
- 明确区分云端生成和 mock 回退，避免将模拟结果误认为真实模型结果。
- 参照专业图像编辑器优化四个玻璃岛的布局与画布适配，提升空间利用率并兼顾小屏。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `async-pipeline-and-provider`: 编辑器使用真实会话生成、结果和候选选择流程。
- `cloud-models-sam-and-export`: 云端调用和 mock 回退对用户透明可辨。
- `canvas-and-webgl`: 优化工作区布局和画布适配。

## Impact

涉及前端会话、生成任务及画布布局，可能涉及后端任务结果、资产访问及云端回退信息；保持现有 LayerDocument、ToolSpec 和 OpenAPI 合同一致。布局参考 [Photopea 工作区](https://www.photopea.com/learn/index.php?page=workspace)。
