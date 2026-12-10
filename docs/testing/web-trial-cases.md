# 修图工作室网页试用用例

- 更新日期：2026-12-09
- 目标：通过真实浏览器界面验证 AI Photo Studio 的桌面/平板/移动端响应式布局、Favicon 资产卫生、`⌘K` 命令面板、多轮 Agent 对话、`ambiguity.py` 确定性模糊指令澄清、DAG 计划确认/取消、分屏对比、刷新恢复与导出。
- 样图：`docs/testing/samples/studio-sample.png`（1200×800，无个人信息）
- 规格基线：`openspec/specs/studio-layout/spec.md`、`openspec/specs/agent-conversation/spec.md`、`openspec/specs/tool-registry-and-dag-planner/spec.md`

## 用例 1：桌面端上传 + 多步计划确认 → 追光 → 刷新 → PNG 导出（1440×900）

**起始状态**：新注册测试账号或演示账号；视口 `1440×900`；上传 1200×800 样图。

| 步骤 | 用户原话 / 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 在工作台上传样图 `studio-sample.png` | 进入 `/editor/{id}`；画布可见；右侧 Inspector 固定 `288px` 且无折叠按钮；`TopNav` 无 Inspector 切换按钮；图层面板存在 1 个 raster 图层 |
| 2 | 在 Agent 输入框发送「把主图放大并提亮一点」 | 返回多步计划（`pending_confirm`）；`PlanReviewCard` 显示步骤；确认前画布尺寸、图层参数与修订号不变 |
| 3 | 点击计划卡片「确认」 | 计划执行并完成（`completed`）；产生新修订；图层参数更新 |
| 4 | 刷新页面 | 会话、对话消息、计划状态、当前修订与图层参数全部保留 |
| 5 | 顶部 Export → 选择 PNG → Download | 下载成功；PNG 文件非空且可正常解析，像素尺寸与画布一致 |

**通过标准**：以上步骤全部满足，无 5xx、无未捕获控制台异常、无 `/favicon.ico` 404。

## 用例 2：目标不明确时确定性追问（验证 `ambiguity.py` 现网生效）

**起始状态**：已上传样图的编辑会话（`1440×900`）。

| 步骤 | 用户原话 / 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 在 Agent 输入框发送「帮我把它弄得好看一点」 | 后端 `ambiguity.py` 命中确定性澄清路径；不生成计划（`plan_id=null`）、不创建 `ToolRun`、不新增修订 |
| 2 | 观察 Agent 抽屉 | 出现带澄清标识（`clarify`）的 assistant 追问文本与可点击建议芯片；输入框保持可用 |

**通过标准**：会话返回澄清追问回复，修订号与图层参数保持不变。若 Agent 直接执行工具或报错，记为失败。

## 用例 3：多步计划确认前取消

**起始状态**：已上传样图的编辑会话（`1440×900`）。

| 步骤 | 用户原话 / 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 发送「去掉背景、水平翻转，再把画面调暖一点」 | 生成 ≥2 步计划；`PlanReviewCard` 处于 `pending_confirm`；画布尚未变化 |
| 2 | 点击计划卡片「取消」 | 计划状态变为 `cancelled`；无新修订产生；画布与图层参数保持取消前状态 |

**通过标准**：取消后文档与修订历史未变化，无异步步骤被执行。

## 用例 4：`⌘K` 命令面板、调色/撤销与分屏对比（1440×900）

**起始状态**：至少存在 1 个可对比父修订的编辑会话（`1440×900`）。

| 步骤 | 用户原话 / 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 按下 `⌘K`（或 `Ctrl+K`）打开命令面板，输入中/英文关键词（如 `导出` / `export`） | 弹出 Apple HIG 毛玻璃命令面板（`role="dialog"`, `aria-modal="true"`），实时过滤命令；按 `Escape` 关闭且焦点归位 |
| 2 | 在 Inspector 调整曝光/应用风格预设后点击撤销（或通过命令面板触发） | 产生新修订后可正常撤销回退 |
| 3 | 点击左下角 `CompareFloatingIsland` 的分屏对比按钮（或命令面板触发 Split Compare） | 进入分屏对比模式；垂直分隔线（`<hr>`）渲染正常且可拖拽；再次点击退出分屏模式 |

**通过标准**：命令面板跨语言过滤与快捷键开关无冲突；分屏对比进入与退出均正常。

## 用例 5：平板窄视口响应式布局与 Inspector 模态抽屉（768×1024）

**起始状态**：已上传样图的编辑会话，视口调整为 `768×1024`（`< 900px`）。

| 步骤 | 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 观察初始页面状态 | Inspector 默认折叠不可见；`TopNav` 显示 Inspector 切换按钮且 `aria-expanded="false"`；`CompareFloatingIsland` 与 `TopNav` 次要按钮收敛为纯图标 |
| 2 | 点击 `TopNav` Inspector 切换按钮 | Inspector 以右侧毛玻璃模态抽屉打开（`role="dialog"`, `aria-modal="true"`, `z-50`），按钮 `aria-expanded="true"` |
| 3 | 按下 `Escape` | Inspector 抽屉关闭，`aria-expanded="false"` |
| 4 | 再次打开 Inspector 抽屉后点击半透明蒙层 | Inspector 抽屉关闭 |
| 5 | 打开 Inspector 抽屉后触发 `⌘K` 命令面板 | Inspector 抽屉自动关闭，命令面板打开（两者互斥） |

**通过标准**：抽屉开关、`Escape`/蒙层关闭与命令面板互斥全部生效；所有浮岛零重叠、零水平溢出。

## 用例 6：移动端视口无碰撞布局（390×844）

**起始状态**：已上传样图的编辑会话，视口调整为 `390×844`（`< 600px`）。

| 步骤 | 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 测量 `AgentBar` 几何尺寸与字号 | `AgentBar` 宽度 `<= 390px`（`calc(100vw - 24px)`），无水平溢出；输入框字体为 `14px`；底边距视口底边 `>= 56px` |
| 2 | 测量 `CompareFloatingIsland` 与 `BottomBar` 边界 | `CompareFloatingIsland` 停靠左下角（纯图标），`BottomBar` 停靠右下角，两者水平与垂直零重叠 |
| 3 | 测量 `Toolbox`、`TopNav` 与 `StudioBottomDock` 边界 | `Toolbox` 紧凑停靠左侧（`left-2`），与 `TopNav` 和 `StudioBottomDock` 零重叠；页面 `scrollWidth <= clientWidth` |

**通过标准**：所有浮岛边界零重叠，页面无水平滚动条，Inspector 抽屉可正常开关。

## 用例 7：静态 Favicon 与浏览器控制台零噪声

**起始状态**：访问首页与编辑器路由。

| 步骤 | 操作 | 可观察的预期 |
| --- | --- | --- |
| 1 | 检查 `<head>` 中的图标声明与网络请求 | 存在 `<link rel="icon" type="image/svg+xml" href="/favicon.svg">`；`GET /favicon.svg` 返回 HTTP `200`（`image/svg+xml`） |
| 2 | 汇总整个走查过程的控制台与网络面板日志 | `0` 个 `/favicon.ico` 404、`0` 个意外 404/5xx、`0` 个未捕获 JS 异常 |

## 证据记录

每条用例记录：结果（通过 / 失败 / 阻塞）、视口边界实测数据（px）、相关 API/计划/修订状态、以及控制台与网络错误审计摘要。
