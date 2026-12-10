## Why

异步 AI 工具目前只能通过 AgentBar 的自然语言计划触发。用户必须知道"去背景""拆层并识别文字"等说法，无法直接选择工具、设置拆层文字开关或超分倍数；画完选区后也没有"消除选区""替换选区"的直接入口。功能存在但不可发现，能力状态（真实 provider / Mock）也只在角落徽章里出现。

## What Changes

- 在编辑器 Inspector 增加第三个 "AI" 标签页，直接列出异步编辑工具：
  - 去背景
  - 拆层（含"同时识别文字"开关）
  - 消除选区
  - 替换选区（提示词）
  - 替换背景（提示词）
  - 重打光（提示词）
  - 超分（2x / 4x）
- 每个工具卡片显示名称、简短说明、可用状态与运行按钮；能力查询结果决定 Mock 标识、OCR 开关和选区类工具的可用性。
- 参数在卡片内就地编辑：`include_text` 复选框、提示词输入、2x/4x 分段控件。
- 运行通过现有 `POST /api/sessions/{id}/execute-tool`，进度继续由会话 SSE 驱动 AgentBar；错误使用现有错误信封与本地化文案。
- 运行中的任务与当前 `activeTask` 互斥，避免重复排队。
- 不新增后端 API、工具或数据库字段。

## Capabilities

### New Capabilities

- `ai-tool-entries`: 编辑器内异步 AI 工具的直接入口、能力披露、参数控件、执行与反馈。

### Modified Capabilities

无。后端工具契约、SSE 和错误码保持不变。

## Impact

- `frontend/src/features/inspector/Inspector.tsx`（新增 AI 标签）
- 新增 `frontend/src/features/ai-tools/AiToolsPanel.tsx`
- `frontend/src/pages/editor/StudioEditorPage.tsx`（传入 session、active layer、selection mask、activeTask）
- 中英文 i18n 文案
- 前端组件测试
- 不涉及真实 API、Docker 或后端改动；本地可用 Mock provider 验证
