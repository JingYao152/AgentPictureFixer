## Why

用户说「日系清新」时，已有的调色工具能表达具体调整。给常用风格一套命名配方，用户就能从对话或 Inspector 得到同一个可微调的起点。

## What Changes

- 首版提供「日系清新」「电影感」「复古胶片」三种中英文预设。应用时只覆盖配方列出的调色字段，用户随后可以继续调滑块或撤销。
- `auto` 模式下，整句匹配单个内置预设的指令生成一条 `adjust_color` 计划。复合指令、咨询和显式选择执行模式的请求沿用各自的入口。
- Inspector 从同一份目录读取配方，对选中的栅格图层一键应用。验收时以同一张图和同一组初始参数比较两个入口的结果。

## Capabilities

### New Capabilities

- `style-presets` 定义内置调色配方、应用范围和 Inspector 入口。

### Modified Capabilities

- `agent-execution-modes` 为 `auto` 增加单风格指令的确定性计划路径。

## Impact

FastAPI 通过 OpenAPI 提供调色预设目录。Agent 复用同步调色工具，Inspector 复用调色提交和历史，画布根据原有 WebGL2 管线渲染结果。
