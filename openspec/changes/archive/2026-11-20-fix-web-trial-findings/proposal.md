## Why

2026-11-19 的网页试用发现两个真实缺陷：用户说「帮我把它弄得好看一点」时，Agent 没有追问，而是自行展开 7 个参数直接执行并新增修订；显式要求「超分辨率放大 2 倍」时，Mock 放大丢失了源图层的曝光和缩放，画面变暗、构图变化，Verify 因此返回 `needs_user_action`。同轮测试发现的 16-bit PNG 导出全白已在排查时修复，但还没有进入正式契约与回归测试。现在把这三点收口，避免同类问题在后续 Agent 改动中回归。

详细证据与截图见 `docs/testing/web-trial-report.md`。

## What Changes

- **模糊审美指令必须追问**：在进入 Planner 前增加确定性的模糊指令检测。当指令包含「好看一点」「优化一下」「弄得漂亮」等审美目标，但没有任何可测量编辑目标（亮度、色彩、构图、尺寸、图层、文字、背景等）时，返回一条带选项的澄清回复，不创建计划、ToolRun 或修订。存在明确目标时（如「调亮一点」「把标题字号改大一点」）继续正常执行。
- **强化 Planner 提示**：把「目标不明确且存在多种合理解释时必须追问」写成明确规则和示例，减少模型自行补全意图的情况；确定性检测作为安全网。
- **修复 Mock 超分的外观继承**：`upscale` 必须解析目标 raster 图层；按源画布放大后，保留该图层的透明度、颜色调整、裁剪与位置，缩放其他图层的 transform 和文字字号，保持整体构图与色调；不得再新增一个默认参数的重复图层，也不得在没有 raster 源时合成一张新图。
- **16-bit 导出契约化**：保留本轮已完成的渲染器修复（按 `uchar`/`ushort`/`uint`/`float` 位深归一化），补充 spec 场景与回归测试；8-bit 行为保持不变。
- 新增回归测试与离线评测：覆盖模糊指令追问、明确目标不误判、超分继承单层/多层/文字/无源失败、16-bit 与 8-bit 导出。
- 不改变工具名、ToolSpec 参数、Plan 确认语义、前端布局或 Provider 路由。

## Capabilities

### New Capabilities

无新增能力。

### Modified Capabilities

- `agent-conversation`: 增加「模糊审美指令澄清」契约，要求无计划、无 ToolRun、无修订；明确可测量目标不触发追问。
- `async-pipeline-and-provider`: 增加 `upscale` 的外观/构图继承与无源失败契约，确保放大只改变分辨率，不改变曝光、色彩、堆叠或相对几何。
- `cloud-models-sam-and-export`: 增加位深安全导出契约，记录 16-bit PNG 不再被截断为白色的行为。

## Impact

- 后端：新增 `backend/app/agent/ambiguity.py`（或其他合适的确定性检测模块）；修改 `app/services/agent_svc.py`（进入 Planner 前分流并持久化澄清回复）、`app/agent/planner.py`（提示规则）、`app/worker/worker.py`（`_run_upscale` 与图层继承/变换缩放辅助函数）、`app/core/errors.py`（如无现成错误码，补一个稳定的 upscale 源缺失错误码）。
- 测试：`backend/tests/test_agent_ambiguity.py`、`backend/tests/test_worker.py`（超分继承/失败）、`backend/tests/test_export_fidelity.py`（16-bit 回归）、`backend/tests/eval/cases.json`（模糊指令与超分意图用例）。
- 前端：不需要新增控件；澄清回复沿用现有 assistant 消息气泡。若错误码新增，重新生成 SDK。
- 数据：无迁移，复用 `AgentMessage.meta` 与现有修订链。
- 验证：`just verify` 全绿；重新执行网页试用中的模糊指令、超分、刷新与导出步骤，确认超分后 Verify 不再因亮度/构图变化返回 `needs_user_action`；Mock 来源仍会如实标记。
