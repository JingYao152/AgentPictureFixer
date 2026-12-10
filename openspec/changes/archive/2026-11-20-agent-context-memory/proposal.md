## Why

Agent 已保存会话和执行记录。用户说「把刚才那个人再放大一点」时，仍需要把对话里的指代绑定到实际编辑过的图层，避免当前选中图层变化后改错对象。

## What Changes

- 在当前会话的近期执行记录中查找已提交的编辑，用实际图层 ID 解析「它」「刚才那个人」等指代。Plan 和 ReAct 都使用解析结果，增量编辑以当前画布属性为起点。
- 当图层已删除、没有可用记录或同名对象无法区分时，询问用户并保持版本不变。涉及选区时，只使用本轮允许引用的当前有效选区。
- 刷新编辑器后从同一组持久化记录恢复候选。验收时先编辑人物，再刷新并选中背景图层，发出追问后确认修改仍落在人物图层。

## Capabilities

### New Capabilities

- `agent-context-window` 提供会话内的图层与选区指代消解。

### Modified Capabilities

- `agent-conversation` 将有明确目标的追问绑定到已提交的编辑对象。
- `agent-execution-modes` 将解析后的目标与当前属性提供给 ReAct。

## Impact

Agent turn 服务、Plan 与 ReAct 的目标校验、图层与选区上下文，以及现有会话回归测试。复用 `LayerDocument`、执行记录和 `ToolSpec` 校验。
