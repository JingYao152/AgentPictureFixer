## Context

`route_turn_mode` 负责自动选择执行模式。现有 Plan 的关键词规则位于规划图内，主要用作模型不可用时的回退。后端 `adjust_color` 只更新传入的字段。Inspector 通过客户端调色预览与提交更新 `LayerDocument`。

## Goals / Non-Goals

首版提供三个固定配方，覆盖单风格对话和 Inspector 应用。两条路径使用同一组有边界的绝对参数，写入可编辑的图层属性。

## Decisions

- **目录由后端维护。** 每个配方包含稳定 ID、中英文名称和显式设置的参数。`GET /api/style-presets` 通过 Pydantic 模型和生成的 SDK 提供目录，Inspector 用 TanStack Query 缓存。序列化保留字段省略的语义。参数与 `ColorAdjustments` 使用同一套约束，避免前后端维护两份配方。
- **整句匹配走单步计划。** `auto` 的会话入口在准备规划观测前识别完整名称或受支持的应用短句，例如「调成日系清新」和 `apply Japanese Fresh`。匹配处理空白、英文大小写和陈述句末尾标点，保留问号和其他词语。将映射后的参数交给普通单步 Plan 校验与执行，规划阶段无需调用模型，执行后的验证遵循现有设置。
- **按现有目标和提交语义应用。** Agent 落在当前文档的活动图层，Inspector 落在面板选中的图层。两条路径要求可编辑的栅格图层，应用后保留未列出的字段及原素材引用。Inspector 通过现有预览与提交通道保存一次颜色编辑。两条路径使用现有的版本校验和撤销行为。

### 首版配方

| ID | 名称 | 参数 |
| --- | --- | --- |
| `japanese-fresh` | 日系清新 / Japanese Fresh | `temperature=-0.15`, `saturation=-0.10`, `exposure=0.10`, `highlights=0.20`, `shadows=0.15` |
| `cinematic` | 电影感 / Cinematic | `contrast=0.30`, `temperature=0.10`, `saturation=-0.15`, `shadows=-0.20`, `vignette=0.40` |
| `retro-film` | 复古胶片 / Retro Film | `temperature=0.20`, `contrast=0.15`, `saturation=-0.25`, `shadows=0.10`, `vignette=0.30` |

## Risks / Trade-offs

配方的视觉效果随素材和原有调整而变。明确显示配方名并保持参数可编辑。整句匹配限制可识别的说法，同时保留普通路由处理更复杂的表达。
