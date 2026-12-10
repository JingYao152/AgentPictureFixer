## 1. 已提交编辑与指代解析

- [x] 1.1 从同一会话的近期执行记录提取已提交的实际目标，处理旧记录和候选上限。扩展 `tests/test_agent_conversation.py` 并运行 `cd backend && uv run pytest tests/test_agent_conversation.py -q`，覆盖重载、待执行计划和会话隔离。
- [x] 1.2 按当前文档解析图层与选区，覆盖同名、已删除、已锁定图层以及关闭选区上下文。运行 `cd backend && uv run pytest tests/test_agent_conversation.py tests/test_agent_ambiguity.py -q`，确认无有效目标的追问不产生编辑。

## 2. 执行路径与验收

- [x] 2.1 让 Plan 和 ReAct 使用解析后的实际目标与当前属性，保留工具参数及版本校验。运行 `cd backend && uv run pytest tests/test_agent_execution_modes.py tests/test_agent_react.py tests/test_revision_sync.py -q`，覆盖模型给出错误目标、版本冲突和成功追问。
- [x] 2.2 在会话 API 回归中先调整人物，再将背景设为当前活动图层，从已保存会话发出「再把它调亮一点」。核对两个回合的目标图层 ID、提交版本和调整值，运行 `cd backend && uv run pytest tests/test_agent_conversation.py -q`。
