# AI 修图智能体全栈项目：总体架构设计与开发蓝图

> **文档用途**：本文档完整汇总了原参考项目（19 张截图全量信息）的功能解构、开源/闭源标杆对标、轻量化高性能后端改造、Apple HIG 前端设计系统、核心数据契约、零返工里程碑排期，以及防止 Vibe Coding 技术债的 Google Python Style 与 `CLAUDE.md` 工程护栏。你可以直接将本文档上传至新的 AI 会话或放入项目仓库根目录作为 `ARCHITECTURE.md` 使用。
>
> **全量联网核实与修正说明**：本蓝图已完成对原参考项目、10 余个开源/闭源标杆、AI 视觉模型商业许可、libvips 性能基准及前后端工程配置的联网核实，并合入了 4 项关键技术修正（**离屏 WebGL2 Canvas + Konva 纹理桥接方案**、**BlurHash 渐进加载替代错配的 Recraft 轮播案例**、**BiRefNet MIT 商用合规与百炼 `wanx2.1-t2i` / Seedream 模型标识校准**、以及 **Ruff `preview = true` 与 `flake8-type-checking` 运行时防崩溃配置**）。

## 一、 原参考项目全量解构（源自 19 张项目截图）

为了让你在切换账号后无需重新上传那 19 张截图，本节完整还原了原教程项目（[yuyuanweb/ai-picture-editor](https://github.com/yuyuanweb/ai-picture-editor)，克隆别名 `ai-retouch-agent`）的所有功能细节、业务链路与原始大纲。

### 1.1 原项目 10 大功能模块与交互细节

| 模块编号 | 模块名称 | 原项目核心交互与实现机制 |
| :--- | :--- | :--- |
| **01** | **AI 文生图（创作台）** | 输入提示词、选择比例（`1:1`、`4:3`、`3:4`、`9:16`、`16:9`）与生成数量（`1/2/4` 张），支持拖拽上传本地图（JPG/PNG/WebP，≤20MB）及查看历史素材列表；通过 SSE 实时显示生成进度，生成四宫格候选图后挑选一张进入编辑器（其余留在会话图片墙随时切回）。 |
| **02** | **画布编辑器** | 基于 `react-konva` 搭建图层渲染画布，支持无限缩放、平移；底部/右侧会话图片墙展示所有历史版本和候选图，点击任意一张切换画布内容；内置**前后对比滑杆（Before/After Slider）**直观对比修改效果（按 `Esc` 退出对比）。 |
| **03** | **AI Agent 对话修图** | 在编辑器对话框用自然语言描述修图需求（如“去掉背景，把主体放大一点，调亮一些”），LangGraph 自动规划工具调用方案；**单步操作直接执行，多步计划弹出确认卡片**，支持确认执行、取消后续或单步重试。 |
| **04** | **抠图与 11 项参数调色** | 一键去除背景（原版基于 `rembg` 本地 CPU 推理）；调色面板支持 **曝光、对比度、高光、阴影、色温、色调、饱和度、自然饱和度、锐化、清晰度、暗角** 共 11 个参数的精细滑杆调节（支持重置、应用写入新版本、勾选“同时处理文字层”）。 |
| **05** | **画布变换与图层控制** | 裁剪（自由/`1:1`/`4:5`/`9:16`/`16:9`）、水平翻转、垂直翻转、图层缩放、旋转（`-180°~180°`）、移动；这些变换**只改文档 JSON 数据不碰像素（`queued=False`），毫秒级响应**，松手写入修订号（Revision），支持 `⌘Z` 撤销；图层控制支持透明度（`0~100%`）、显隐切换、锁定状态、层序调整（置顶/上移/下移/置底）及属性检视（分辨率、修订号、格式、大小、透明通道）。 |
| **06** | **AI 生成式编辑** | 包含**智能换背景**（输入背景描述词，选生成 1/2/4 张）、**扩图（Outpainting）**、**超分辨率（Upscale）**；调用远程模型 API（10~30 秒），生成结果进入图片墙，用户选中后替换当前画布内容。 |
| **07** | **区域选择与局部编辑** | 支持 **SAM（Segment Anything）点选**（点击画面物体自动圈出精确轮廓，首次点击算 Embedding，后续点击仅跑毫秒级 Decoder）与 **自由笔刷涂抹遮罩**；选区实时存入 Redis 并绑定 `revisionId`（切换版本自动恢复选区）；圈好后可执行 **局部消除（Inpainting 自动填补）** 或 **局部替换（按提示词重绘选区）**，并通过遮罩合成保护选区外像素不被破坏。 |
| **08** | **语义图层拆分** | 一键将单张图片拆分为 **主体层 + 背景层（自动 Inpainting 修复主体移走后的背景空洞） + 可选 OCR 文字层**；支持点选画面中任意物体按需提升为独立图层（带幂等校验：检查是否已是独立图层）；每个图层可单独缩放、调色、移动，持久化为 PostgreSQL 中的 `LayerDocument`（JSONB），切图片再切回来图层不丢失。 |
| **09** | **多步计划与人机协作（HITL）** | LLM 输出结构化 JSON 计划（最多 8 步）；服务端校验工具存在性、参数合法性、自动补全依赖并做 DAG 环检测；按拓扑排序推进就绪步骤，SSE 实时汇报单步百分比进度（如 `1. 去背景 47%`，`2. 垂直翻转 等待中`），支持失败单步重试与中途取消后续。 |
| **10** | **营销图交付与批量处理** | 支持一键生成电商主图、场景图、模特图、海报（适配 `1:1` / `4:5` / `9:16` 投放尺寸）；支持批量上传最多 20 张图统一执行修图流水线，实时展示成功/失败明细并打包导出 ZIP。 |

### 1.2 原项目技术栈与三路执行分流

* **原版后端**：Python 3.13 + FastAPI + Pydantic v2 + SQLAlchemy 2 (asyncpg) + Alembic + Uvicorn + bcrypt + JWT httpOnly Cookie。
* **原版前端**：React 19 + TypeScript + Vite + Tailwind CSS v4 + `react-konva` + Zustand（视口状态）+ TanStack Query（数据管理）。
* **原版 Agent 与模型**：LangGraph 状态图 + LangChain Core (`ChatOpenAI` 接入 `qwen-plus` 负责规划) + 阿里云百炼 `DashScope` 图像模型 + `Provider` 抽象层 + 21 个 `ToolSpec` 统一注册。
* **原版图像处理（痛点集中区）**：`rembg` 本地抠图 + `SAM vit_b` 量化版 + `Pillow` 色彩管线 + `OpenCV` 图像操作 + `ONNX Runtime` + `RapidOCR`。
* **原版异步与存储**：ARQ 异步任务队列 + Redis 7（队列 / PubSub / 选区临时存储）+ SSE 实时进度推送（快照恢复 + 心跳保活）+ PostgreSQL 17（业务数据 / JSONB）+ MinIO（S3 兼容图片与遮罩资产）+ Docker Compose profile。
* **原版三路执行分流（由 `ToolSpec.queued` 决定）**：
  1. **不碰像素（`queued=False`）**：翻转、旋转、缩放、移动、裁剪 -> 仅修改文档 JSON 数字 -> API 进程内毫秒级直接返回。
  2. **本地 CPU（`queued=True`）**：`rembg` 抠图、`Pillow` 调色 -> 提交 ARQ 队列由 Worker 在 CPU 上跑 2~5 秒。
  3. **远程模型（`queued=True`）**：换背景、扩图、超分、文生图 -> 提交 ARQ 队列由 Worker 调百炼 API 跑 10~30 秒。

### 1.3 原项目两条核心业务链路

1. **文生图 10 步异步链路**：
   * `01` 前端输入提示词/比例/数量（默认 4 张） -> `02` FastAPI `POST /api/generations` 校验参考图归属 -> `03` PostgreSQL 写入 `ToolRun` 记录并返回 `202 + run_id` -> `04` ARQ 任务入队 Redis（`job_id = run_id` 防重） -> `05` Worker 消费任务并切换状态为 `running` -> `06` 调用 `Provider`（Mock / DashScope 可切换）创建任务并轮询下载结果 -> `07` 立即下载模型临时链接字节存入 S3/MinIO，向 PostgreSQL 写入 `Asset` 元数据 -> `08` `on_progress` 更新数据库进度并发布至 Redis Pub/Sub 频道 `run:{id}` -> `09` FastAPI SSE 接口（**先订阅 Redis 频道，再读取数据库任务快照**，配合心跳保活，防止漏消息） -> `10` 浏览器 `EventSource` 更新进度条，终态后读取快照展示四宫格，选图进入编辑器。
2. **一句话修图指令 12 步链路**：
   * `01` 用户输入复合指令（如“去背景，再调亮一点”） -> `02` 组装画布上下文（画布尺寸、图层列表、当前选区、`revision`） -> `03` LangGraph 调用规划模型输出结构化 `tool_calls` -> `04` 服务端校验（工具存在、参数合法、补齐依赖、DAG 环检测、限制最多 8 步） -> `05` 确认策略（单步直接启动，多步返回前端弹出确认卡片） -> `06` 按拓扑依赖推进就绪步骤 -> `07` `ToolRegistry` 从 21 个 `ToolSpec` 取定义并统一验参 -> `08` 按 `queued` 标志分流（轻量同步 vs ARQ 异步） -> `09` API / Worker 执行并汇报进度 -> `10` PostgreSQL 写入会话与 `LayerDocument` JSONB，S3 存新图，`revision + 1` -> `11` 运行状态发布 Redis Pub/Sub 转 FastAPI SSE -> `12` 前端画布、图片墙与版本链实时刷新。

### 1.4 双执行模式与自动路由（ReAct + Plan-And-Execute）

在现有对话回合接口 `POST /api/sessions/{session_id}/agent/turns` 上，Agent 支持按回合选择 `mode`（`auto` / `react` / `plan`，默认 `auto`），由确定性路由器 `backend/app/agent/mode_router.py` 分流：

1. **自动路由规则（`auto`）**：
   * 显式选择 `react` 或 `plan` 时直接绕过自动规则。
   * 含异步工具、破坏性操作（删除图层/裁剪/撤销）或多步明确编辑动作 → `plan`（复用 `backend/app/agent/graph.py` 的 DAG 规划与 HITL 确认）。
   * 含迭代/试探性标记（如“先…看看效果”“一步步”“根据结果再决定”）且无异步/破坏性动作 → `react`。
   * 缺乏可量化目标的模糊美化或咨询类问题（如“帮我把它弄得好看一点”） → `clarify`（无工具绑定模型追问或给出最多 3 个选项，不创建计划与修订）。
   * 其余单步明确同步编辑默认走 `plan`，保持向后兼容。
2. **ReAct 迭代循环（`backend/app/agent/react.py`）**：
   * 基于 LangGraph `Reason -> Act -> Observe -> End` 状态机，每轮最多调用 1 个工具。
   * 仅在进程内直接执行 `SYNC_DOCUMENT` 工具：每次 `Act` 前重读当前修订号防并发冲突、校验 `ToolRegistry` 参数与锁定图层守卫，调用 `apply_sync_tool_to_document` 与 `commit_revision` 提交独立修订，并通过 `agent_step` SSE 事件实时推送轮次、工具、状态、修订号与有界观察摘要（≤300 字符）。
   * 守卫上限：最多 6 轮（`max_iterations`）、连续 2 次相同工具与参数后第 3 次拦截（`repeated_action`）、第 2 轮失败时保留第 1 轮已提交修订且不留孤儿用户消息。
   * **异步工具交接（`async_handoff`）**：当 ReAct 选中 `ASYNC_WORKER` 工具时立即停止循环，创建单步 `ExecutionPlan` 并交由 `PlanService.advance_plan` 走现有异步队列与 `PlanReviewCard` 链路，避免阻塞对话请求。
3. **持久化与前端展示**：
   * 复用 `agent_messages.meta` JSONB 持久化 `agent_mode`、`resolved_mode`、`iterations`、`stop_reason` 与有界 `react_trace`（无需数据库迁移）；前端 `AgentBar.tsx` 与 `ReactTraceList.tsx` 展示模式选择器、解析模式徽章与 ReAct 轨迹，`PlanReviewCard.tsx` 继续专用于计划模式与异步交接。
   * 对应测试与离线评测：`backend/tests/test_agent_mode_router.py`、`backend/tests/test_agent_react.py`、`backend/tests/test_agent_execution_modes.py`、`backend/tests/eval/cases/agent-modes.json`、`frontend/src/features/agent-bar/__tests__/AgentBar.test.tsx`、`frontend/src/pages/editor/__tests__/StudioEditorPage.test.tsx`。

---

## 二、 开源与闭源标杆对标及我们的架构升级决策

为了实现你提出的 **“Apple 原生设计风格 + 后端极低资源占用 + 接入最强且商用合规模型 + Google Python 编程规范”** 目标，我们对标了 GitHub 顶级开源项目与商业闭源标杆，做出以下架构演进决策：

### 2.1 行业标杆对标与核实清单

| 对标项目 | 类型与状态 | 核心借鉴点与工程核实细节（融入我们的架构） |
| :--- | :--- | :--- |
| **[InvokeAI](https://github.com/invoke-ai/invokeai)** | 开源标杆<br>（活跃维护） | 借鉴其 **Konva 多层画布隔离架构**（底图层、Mask 笔刷 `destination-out` 擦除层、交互框层分离）与基于 **`jsondiffpatch` 的轻量级 Undo/Redo 状态栈**，以及使用 `uv` 管理 Python 环境。 |
| **[Sanster/IOPaint](https://github.com/Sanster/IOPaint)** | 开源标杆<br>（只读归档） | 借鉴其 **`hdStrategy: Crop`（Mask 外扩 `hdStrategyCropMargin` 局部裁剪推理策略）**：局部消除/替换时，只裁剪 Mask 外扩 Padding 区域送入模型推理，再羽化贴回原图，推理速度提升 3 倍且 100% 保护非选区像素。*(注：该仓库目前已处于 Public Archive 只读归档状态，我们仅用 `pyvips` 复现其裁剪合成算法逻辑，不将其作为活跃 Python 依赖包引入。)* |
| **[GraphiteEditor/Graphite](https://github.com/GraphiteEditor/Graphite)** | 开源标杆<br>（Rust 2D 引擎） | 借鉴其 **完全非破坏性编辑（Non-destructive Compositing）** 思想：所有调色与几何变换均作为图层节点上的参数字典存在，随时可逆。 |
| **[PhotoCraft for iPad](https://github.com/1puni/photocraft-ipad)** & **[PhotoSuite](https://github.com/eolix/photosuite?ref=linuxmint.hu)** | 开源标杆<br>（Rust 修图套件） | 借鉴其 **全屏无干扰画布视野**、PhotoSuite 架构定义的 `LayerContent::Smart` 智能滤镜栈（Smart-filter stacks）数据结构、写时复制（COW）思想及全局 `CommandRegistry` 肌肉记忆快捷键体系。 |
| **[Apple Pixelmator Pro](https://www.apple.com/pixelmator-pro/)** & **[Photomator](https://www.pixelmator.com/photomator/)** | 闭源标杆<br>（Apple Creator Studio） | Apple 已完成收购并将 Pixelmator Pro 纳入 Apple Creator Studio（鉴于 Photomator 自 3.4 版本后长期未大更，前端视觉规范以 **Pixelmator Pro 最新 macOS/iPadOS 规范** 为主）：借鉴其 **单窗口深色毛玻璃工作台（Vibrancy Inspector）**、**刻度尺微调滑杆（双击归零）**，以及鼠标划过画面主体时的 **磁吸流光轮廓高亮**。 |
| **[Photoroom API](https://docs.photoroom.com/)** | 闭源标杆<br>（商业图像 API） | 升级“换背景”与“电商主图”管线：参考 Photoroom 成熟的 `shadow.mode` 与 `lighting.mode=ai.auto` 管线，在抠图后串联 **接触阴影生成（AI Shadows）+ 环境光重打光（IC-Light Relighting）**，彻底告别“假贴纸感”。 |
| **[Krea Edit](https://www.krea.ai/edit)** & **[Recraft V4](https://www.krea.ai/models/recraft-v4)** | 闭源标杆<br>（生成式工作台） | 抛弃笨重的左侧聊天栏，参考 Krea Edit 与 Recraft V4 将 Agent 对话框改造为 **画布底部居中的“Apple Intelligence 灵动岛式悬浮命令胶囊”**；图片渐进式加载直接使用 4.3 节 `assets.blurhash` 字段在前端解码渲染高斯模糊占位图，高清纹理就绪后平滑淡入过渡。 |

### 2.2 核心技术栈改造（如何把后端内存压到 200MB 以内？）

原教程最大的问题是在后端用 CPU 跑 `Pillow` 调色、`rembg`、`SAM vit_b` 和 `RapidOCR`，一旦部署在轻量级服务器（如 2C2G）上会直接 OOM 崩溃。我们将其从“三路架构”重构为 **“端侧实时引擎 + 云端 Serverless AI 网关”双路架构**：

1. **彻底砍掉后端 `Pillow` 调色任务，升级为前端“离屏 WebGL2 Canvas + Konva 纹理桥接”实时着色器（`queued=False`）**：
   * **技术事实与避坑说明**：Konva.js 底层基于 2D Canvas Context，其原生 `Konva.Filters` 是在 CPU 主线程直接遍历修改 `ImageData` 像素数组，**原生不支持 WebGL**（若直接在 Konva Filter 中编写 11 项调色逻辑，高分辨率下拖拽滑杆会严重掉帧卡死）。
   * **离屏 WebGL2 桥接架构**：
     1. 11 项调色参数（曝光、对比度、高光、阴影、色温、色调、饱和度、自然饱和度、锐化、清晰度、暗角）全部写入图层 JSON 的 `adjustments` 字段。
     2. 保留 `react-konva` 负责图层几何变换、层级编排与选区交互；同时为每个栅格图层维护一个隐藏的 **离屏 WebGL2 Canvas（`HTMLCanvasElement` / `OffscreenCanvas`）**，在 GPU 中运行自定义 GLSL Fragment Shader 完成 11 项实时调色。
     3. 将渲染好的离屏 `webglCanvas` 直接作为纹理源传入 `<KonvaImage image={webglCanvas} />`，并在 Shader 重绘后触发所在 `Konva.Layer` 的 `batchDraw()`，即可真正实现 **60FPS 零延迟丝滑调色**。无论是手动拖滑杆，还是 Agent 下发 `adjust_color(exposure=0.3, temperature=0.2)`，都不产生后端图片处理请求，0 服务器 CPU 消耗、0 额外对象存储开销。
   * **React 19 与 `react-konva` 版本对齐约束**：`react-konva@19` 在 `ReactKonvaCore` 中对 React 19 的次版本号有强校验（例如 `react-konva 19.2.x` 对应 `react 19.2.x`，更高版本要求 `react >= 19.3`），前端 `package.json` 初始化时必须严格对齐并锁定匹配的 `react`、`react-dom` 与 `react-konva` 小版本。
2. **图像处理库由 `OpenCV + Pillow` 替换为 `pyvips` (`libvips`)**：
   * 后端仅在“图像元数据校验、缩略图/BlurHash 生成、Mask 羽化合成、最终多图层扁平化导出（Flatten Export）”时触碰像素。
   * **官方性能基准支撑**：根据 libvips 官方基准测试，处理 10,000×10,000 RGB 图像时，`pyvips` 仅耗时 `0.69s`、峰值内存仅 `109 MB`（相比之下 `pillow-simd` 耗时 `1.51s` / 峰值内存 `1,040 MB`，`opencv` 耗时 `3.15s` / 峰值内存 `797 MB`）。基于流式处理的 `pyvips` 内存占用降低 75% 以上，速度提升 4~5 倍，可确保后端常驻内存稳定控制在 **200MB 以内**。
3. **视觉与生图模型全面插件化（兼顾 SOTA 效果与商业许可证合规）**：
   * **Agent 规划大脑**：通过统一接口支持 **DeepSeek-V3 / Qwen-2.5-72B-Instruct / Claude 3.5 Haiku**（JSON Schema 强约束输出）。
   * **文生图与电商海报**：接入 **FLUX.1 [dev] / [schnell]**、**Recraft V3/V4**、阿里云百炼 **通义万相 2.1（模型标识：`wanx2.1-t2i-turbo` / `wanx2.1-t2i-plus`；注：开源 `Wan-AI/Wan2.1` 主打文生视频，文生图需使用百炼 `wanx2.1-t2i` 系列）**，以及字节跳动 **豆包 Seedream 系列 API（如 Seedream 4.5 / 5.0 Pro，对中文海报排版与参考图编辑支持极佳）**，通过 Fal.ai、Replicate、硅基流动或百炼/火山方舟 API 统一驱动。
   * **发丝级抠图（商用合规首选 BiRefNet）**：主推 **BiRefNet**（代码与权重均为 **MIT 许可证**，可放心用于商业级交付或开源分发），同时前端可选集成 `@huggingface/transformers` (WebGPU) 运行端侧导出模型（如 `NardoCreations/birefnet-lite-webgpu`）实现免费预览。*(合规提示：Bria RMBG-2.0 底层虽基于 BiRefNet 架构训练，但其模型权重采用 **CC BY-NC 4.0 非商业许可**，仅在已购买 Bria 商业授权或纯非商用测试时作为备选 Provider 启用。)*
   * **SAM-2 交互式点选**：采用 **“后端生成一次 Image Embedding 缓存至 Redis + 前端 ONNX Runtime Web (WebGPU) 运行轻量级 SAM-2 Mask Decoder（如 `SharpAI/sam2-hiera-tiny-onnx` 或 `imagingforgood/sam2.1-hiera-tiny-onnx`）”**，实现鼠标移动时 0 毫秒实时预览分割轮廓。
   * **局部消除与换背景**：局部消除与局部重绘使用 **LaMa + FLUX.1 Fill [dev]**；换背景串联 **BiRefNet 抠图 + 接触阴影生成 + IC-Light（环境光融合）**。
4. **存储层轻量化**：
   * 使用 `aioboto3` 封装标准 S3 协议：生产/个人开源部署可直接挂载免费的 **Cloudflare R2**（免出网流量费），本地开发支持基于 Rust 的高性能轻量对象存储 **[RustFS](https://github.com/rustfs/rustfs)**（主流 MinIO 轻量替代方案）或本地磁盘目录直接映射，零负担启动。

---

## 三、 Apple HIG 前端视觉与交互设计规范（Pixelmator Pro + visionOS 风格）

为了让 Claude Code 写出纯正的苹果原生质感界面，前端在 Tailwind CSS v4 中锁定以下设计系统（以 Pixelmator Pro 最新 macOS/iPadOS 视觉规范为准，严禁 AI 自由发挥拼凑蓝紫渐变）：

### 3.1 空间布局（Full-Bleed Studio Canvas）

* **100% 沉浸式画布底板**：整个窗口底层是无限画布（`w-screen h-screen overflow-hidden select-none`），默认背景为专业修图暗色 `#0F0F12`（支持一键切换中性灰 `#808080` 或棋盘格）。
* **四大悬浮毛玻璃岛（Floating Vibrancy Islands）**：
  1. **顶部中央模式胶囊（Top Mode Pill）**：高度 `44px`，圆角 `rounded-full`，包含工具模式切换（选择/变换、SAM 点选、笔刷遮罩、裁剪、前后对比、撤销/重做、导出按钮）。
  2. **底部中央灵动岛命令框（Apple Intelligence Command Bar）**：宽度 `560px`（展开时），悬浮于底部胶片墙上方。平时是一行精致的毛玻璃自然语言输入框（带微光呼吸图标）；当生成多步计划时，向上弹簧展开为 **HITL 计划确认与进度卡片**。
  3. **右侧上下文检查器（Context Inspector）**：宽度 `300px`，悬浮于右侧（距边缘 `16px`），顶部切换 `图层 (Layers)` 与 `调节 (Adjustments)`，内嵌 Apple Photos / Pixelmator Pro 风格的分组折叠面板。
  4. **底部历史与候选胶片墙（Dock Filmstrip）**：高度 `68px`，悬浮于底部左下或居中偏下，展示当前会话的版本链与生图候选（先渲染 `blurhash` 渐进占位，原图加载完毕后平滑淡入），支持鼠标滑过时的平滑放大过渡。

### 3.2 Tailwind CSS v4 Apple Design Tokens

```css
/* frontend/src/styles/apple-theme.css */
@import "tailwindcss";

@theme {
  /* Apple Pro Dark Mode Surfaces */
  --color-canvas-bg: #0f0f12;
  --color-glass-surface: rgba(28, 28, 32, 0.72);
  --color-glass-elevated: rgba(44, 44, 50, 0.78);
  --color-glass-border: rgba(255, 255, 255, 0.09);
  --color-glass-highlight: rgba(255, 255, 255, 0.16);

  /* Typography & Neutral Hierarchy */
  --color-text-primary: #f5f5f7;
  --color-text-secondary: rgba(235, 235, 245, 0.6);
  --color-text-tertiary: rgba(235, 235, 245, 0.35);

  /* Apple System Accents */
  --color-accent-blue: #0a84ff;
  --color-accent-indigo: #5e5ce6;
  --color-accent-green: #30d158;
  --color-accent-amber: #ffd60a;
  --color-accent-red: #ff453a;

  /* Radii & Shadows */
  --radius-island: 18px;
  --radius-pill: 9999px;
  --radius-control: 10px;
  --shadow-island: 0 20px 48px -12px rgba(0, 0, 0, 0.65), 0 0 0 1px rgba(255, 255, 255, 0.08);
}
```

### 3.3 标志性微交互规范

* **物理弹簧过渡（Spring Physics）**：所有面板显隐、卡片高度变化、图层拖拽排序统一使用 `motion` 的物理弹簧参数：`{ type: "spring", stiffness: 380, damping: 32, mass: 0.8 }`。
* **刻度尺滑杆（Scrubber Slider）**：11 项调色滑杆采用中心零点（`-100` 到 `+100`）双向填充条，支持**双击滑杆任意位置瞬间重置为 `0`**，按住 `Shift` 拖动时进入 `0.01` 步进微调模式。
* **Apple Intelligence 选区流光**：当某个图层或 SAM 选区正在执行异步 AI 任务（如局部消除 47%）时，不在画布中央放遮挡视线的转圈 Loading，而是在选区轮廓或图层边框渲染柔和的多彩流光扫描着色器（Shimmer Overlay），用户仍可缩放查看细节。

---

## 四、 核心数据 Schema 与 28 个工具注册契约（Schema-First）

在写任何业务代码前，必须先锁定以下核心数据结构，确保从 Milestone 1 到 Milestone 5 **零表结构推翻重构**。

### 4.1 多图层画布文档树（`LayerDocument` - 存入 PostgreSQL JSONB）

```python
"""Core schema definitions for non-destructive multi-layer canvas documents."""

from __future__ import annotations

from typing import Literal
import uuid

from pydantic import BaseModel, Field


class ColorAdjustments(BaseModel):
    """Non-destructive 11-parameter color grading settings rendered via an offscreen WebGL2 Canvas bridged into Konva."""

    exposure: float = Field(default=0.0, ge=-1.0, le=1.0)
    contrast: float = Field(default=0.0, ge=-1.0, le=1.0)
    highlights: float = Field(default=0.0, ge=-1.0, le=1.0)
    shadows: float = Field(default=0.0, ge=-1.0, le=1.0)
    temperature: float = Field(default=0.0, ge=-1.0, le=1.0)
    tint: float = Field(default=0.0, ge=-1.0, le=1.0)
    saturation: float = Field(default=0.0, ge=-1.0, le=1.0)
    vibrance: float = Field(default=0.0, ge=-1.0, le=1.0)
    sharpen: float = Field(default=0.0, ge=0.0, le=1.0)
    clarity: float = Field(default=0.0, ge=-1.0, le=1.0)
    vignette: float = Field(default=0.0, ge=-1.0, le=1.0)


class CropBox(BaseModel):
    """Normalized or pixel crop rectangle relative to the layer asset."""

    x: float = 0.0
    y: float = 0.0
    width: float
    height: float
    aspect_ratio: str | None = None


class Transform2D(BaseModel):
    """Non-destructive affine transform state for a single canvas layer."""

    x: float = 0.0
    y: float = 0.0
    scale_x: float = Field(default=1.0, gt=0.01, le=20.0)
    scale_y: float = Field(default=1.0, gt=0.01, le=20.0)
    rotation: float = Field(default=0.0, ge=-180.0, le=180.0)
    flip_x: bool = False
    flip_y: bool = False
    crop: CropBox | None = None


class LayerNode(BaseModel):
    """Represents an individual raster or OCR text layer in the document tree."""

    id: str = Field(default_factory=lambda: f"layer_{uuid.uuid4().hex[:8]}")
    name: str
    kind: Literal["raster", "text"] = "raster"
    role: Literal["base", "subject", "background", "object", "text"] = "base"
    asset_id: uuid.UUID | None = None
    text_content: str | None = None
    font_family: str = "Inter"
    font_size: int = 32
    font_color: str = "#FFFFFF"
    visible: bool = True
    locked: bool = False
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    z_index: int = 0
    transform: Transform2D = Field(default_factory=Transform2D)
    adjustments: ColorAdjustments = Field(default_factory=ColorAdjustments)


class LayerDocument(BaseModel):
    """Root JSONB document stored per Revision in PostgreSQL."""

    schema_version: Literal["1.0"] = "1.0"
    canvas_width: int = Field(default=1080, gt=0, le=8192)
    canvas_height: int = Field(default=1080, gt=0, le=8192)
    active_layer_id: str | None = None
    layers: list[LayerNode] = Field(default_factory=list)
```

### 4.2 28 个统一编辑工具（`ToolRegistry` 全量清单与执行分流）

所有 28 个工具（17 个 `SYNC_DOCUMENT` + 11 个 `ASYNC_WORKER`）由前端 UI 按钮与后端 Agent 共享同一套 `ToolSpec` 注册表，彻底消灭 `if-else` 硬编码。下表为最初 21 个工具的基线清单；后续新增的 5 个同步工具（文字层增改、混合模式、图层蒙版、版本回退）与 2 个异步工具（`relight`、`upscale`）以 `backend/app/tools/defs.py` 的 `ALL_TOOLS` 为准：

| 分类 | 序号 | 工具标识 (`tool_name`) | 功能说明 | 执行模式 (`execution_mode`) | 耗时预期 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A. 画布与几何变换**<br>*(不碰像素)* | 01 | `crop_canvas` | 自由或按比例（1:1/4:5/9:16/16:9）裁剪画布 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 02 | `flip_horizontal` | 水平翻转当前选中图层或画布 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 03 | `flip_vertical` | 垂直翻转当前选中图层或画布 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 04 | `rotate_layer` | 按指定角度（-180°~180°）旋转图层 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 05 | `scale_layer` | 按比例缩放当前图层大小 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 06 | `move_layer` | 移动当前图层坐标 (`dx, dy` 或绝对位置) | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| **B. 非破坏性色彩管线**<br>*(离屏 WebGL2 + Konva 桥接)* | 07 | `adjust_color` | 调节 11 项色彩参数（支持单参或复合调节，如“调亮并加点暖色调”） | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 08 | `reset_color` | 一键重置当前图层的所有调色参数归零 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| **C. 图层树管理**<br>*(状态树更新)* | 09 | `set_layer_opacity` | 调节指定图层的不透明度（0%~100%） | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 10 | `toggle_layer_visibility` | 切换图层的显示/隐藏状态 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 11 | `reorder_layer` | 调整图层层序（`top`置顶 / `up`上移 / `down`下移 / `bottom`置底） | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| | 12 | `delete_layer` | 删除指定非锁定图层 | `SYNC_DOCUMENT` (`queued=False`) | < 20ms |
| **D. 智能分割与拆层**<br>*(异步视觉算力)* | 13 | `remove_background` | 发丝级一键去背景（主推 MIT 许可的 BiRefNet；商业授权下可选 RMBG-2.0） | `ASYNC_WORKER` (`queued=True`) | 1~3s |
| | 14 | `decompose_layers` | 语义拆层：自动拆分为主体层 + 修复后的背景层 + 可选 OCR 文字层 | `ASYNC_WORKER` (`queued=True`) | 4~8s |
| | 15 | `extract_object_to_layer` | 将当前 SAM 点选/笔刷选区中的物体独立提升为新图层，并自动修补原背景空洞 | `ASYNC_WORKER` (`queued=True`) | 3~6s |
| **E. 区域局部编辑**<br>*(Mask + Inpaint)* | 16 | `select_region_by_prompt` | 语义选区（Grounded-SAM）：根据文字（如“选中左边的耳机”）自动生成选区 | `ASYNC_WORKER` (`queued=True`) | 1~3s |
| | 17 | `erase_selection` | 局部消除：移除选区/笔刷遮罩内物体并无痕填补背景（Crop-around-Mask） | `ASYNC_WORKER` (`queued=True`) | 2~5s |
| | 18 | `replace_selection` | 局部替换：根据提示词重绘选区内部内容（FLUX.1 Fill [dev]），选区外像素 100% 锁定保护 | `ASYNC_WORKER` (`queued=True`) | 5~12s |
| **F. 生成式全局编辑**<br>*(AIGC 管线)* | 19 | `generate_image` | AI 文生图：根据提示词、比例、数量生成候选图（FLUX.1 / `wanx2.1-t2i` / Seedream） | `ASYNC_WORKER` (`queued=True`) | 6~15s |
| | 20 | `replace_background` | 智能换背景：BiRefNet 去背景 + 生成新场景 + 接触阴影与 IC-Light 边缘环境光融合 | `ASYNC_WORKER` (`queued=True`) | 8~15s |
| | 21 | `outpaint_and_upscale` | 智能扩图（Outpainting 按目标比例延展画面）与超分辨率放大（2x/4x Upscale） | `ASYNC_WORKER` (`queued=True`) | 6~15s |

### 4.3 数据库核心表结构（PostgreSQL 17）

* **`users`**：`id (UUID PK)`, `email (Unique)`, `password_hash`, `created_at`。
* **`assets`**：`id (UUID PK)`, `user_id (FK)`, `storage_key (S3 Path)`, `mime_type`, `width`, `height`, `file_size`, `has_alpha`, `blurhash (前端高斯模糊渐进加载占位符)`, `created_at`。
* **`edit_sessions`**：`id (UUID PK)`, `user_id (FK)`, `title`, `source_asset_id (FK)`, `current_revision_id (UUID FK)`, `candidate_asset_ids (UUID[])`, `created_at`, `updated_at`。
* **`revisions`（支持树状撤销/重做的版本链）**：`id (UUID PK)`, `session_id (FK)`, `revision_number (INT)`, `parent_revision_id (UUID Nullable FK)`, `document (JSONB - 存 LayerDocument)`, `preview_asset_id (FK - 合成预览图)`, `action_summary (TEXT - 如 "水平翻转 + 调亮")`, `created_at`。
* **`execution_plans`（Agent 多步计划表）**：`id (UUID PK)`, `session_id (FK)`, `base_revision_id (FK)`, `user_prompt`, `status (pending_confirm | running | completed | cancelled | failed)`, `dag_steps (JSONB - 存拓扑步骤与依赖关系)`, `created_at`。
* **`tool_runs`（单步执行与异步任务追踪表）**：`id (UUID PK - 同时作为 ARQ job_id)`, `plan_id (UUID Nullable FK)`, `session_id (FK)`, `tool_name`, `input_params (JSONB)`, `status (queued | running | succeeded | failed | cancelled)`, `progress (INT 0-100)`, `output_revision_id (UUID Nullable)`, `error_message`, `created_at`, `finished_at`。

---

## 五、 零返工 5 阶段实现路线图（替代原教程 10 期顺序）

为了避免原教程“先做单图层画布、第 8 期才推翻重做多图层 JSONB”的返工坑，请严格按以下 5 个里程碑推进 Claude Code 开发：

| 里程碑 | 阶段名称 | 核心交付内容 | 为什么这样排期？（防返工逻辑） |
| :--- | :--- | :--- | :--- |
| **Milestone 1** | **契约锁定、数据底座与存储抽象** | 1. 初始化 Monorepo（`backend/` 使用 `uv` + FastAPI，`frontend/` 使用 Vite + React 19 + Tailwind v4，严格锁定对齐 `react`、`react-dom` 与 `react-konva` 次版本号）。<br>2. 一次性编写上述 6 张数据库表的 SQLAlchemy 2 模型与 Alembic 迁移。<br>3. 实现 `StorageService`（支持本地文件系统、RustFS 与 Cloudflare R2 签名 URL）与 JWT httpOnly Cookie 认证。<br>4. 配置 OpenAPI 自动生成前端 TypeScript SDK 脚手架。 | **Day 1 就确立 `LayerDocument` 多图层 JSONB 和树状 `Revision` 表**，后续 4 个阶段不需要修改任何核心表结构。 |
| **Milestone 2** | **Apple HIG 画布工作台与端侧零延迟引擎** | 1. 搭建 Apple Photos / Pixelmator Pro 暗色悬浮毛玻璃工作台骨架（4 大悬浮岛 + 物理弹簧动画）。<br>2. 基于 `react-konva` 实现 `LayerDocument` 多图层渲染、缩放平移、前后对比滑杆、底部版本胶片墙（含 `blurhash` 渐进过渡）。<br>3. 实现 **序号 01~12 的全部 `SYNC_DOCUMENT` 工具**（几何变换、图层管理、以及**基于离屏 WebGL2 Canvas 桥接 `<KonvaImage />` 的 11 项 60FPS 实时调色着色器**）及基于 `Revision` 链的 `⌘Z` 撤销/重做。 | 不依赖任何 AI 模型，先把最复杂的**前端画布交互、离屏 WebGL2 调色管线、状态同步、撤销重做版本链**彻底打磨成 60FPS 的丝滑产品。 |
| **Milestone 3** | **ARQ 异步管道、SSE 快照恢复与 MockProvider** | 1. 定义 `BaseVisionProvider` 抽象接口，实现零成本的 **`MockVisionProvider`**（用 `pyvips` 动态生成带时间戳与网格的测试图/透明圆及 `blurhash`）。<br>2. 打通 `FastAPI -> ToolRun -> ARQ (Redis) -> Worker -> Redis Pub/Sub -> FastAPI SSE（先订阅后读快照） -> 前端流光进度条` 全链路。<br>3. 完成创作台文生图、四宫格选图进入编辑器会话。 | 在不花一分钱 API 费用的前提下，把最容易出 Bug 的 **SSE 断线重连、页面刷新恢复进度、并发防重** 彻底测透。 |
| **Milestone 4** | **ToolRegistry 与 LangGraph 多步 DAG 规划引擎** | 1. 完成全部 28 个 `ToolSpec` 的 Pydantic 参数注册。<br>2. 搭建 LangGraph `Plan -> Validate (工具存在/参数校验/依赖补齐/DAG环检测/最多8步) -> Execute` 状态图。<br>3. 实现底部“灵动岛”对话框：单步自动执行、多步弹出确认卡片、按拓扑序自动接力推进、单步失败重试、点击“取消后续”中断队列。 | 此时 28 个工具（17 个同步 + 11 个 Mock 异步）已全部就位，可直接在端到端测试中验证复杂的“去背景 -> 拆层 -> 水平翻转 -> 调亮”混合编排。 |
| **Milestone 5** | **顶配视觉模型接入、SAM 选区与批量交付** | 1. 编写 `CloudAPIProvider`（接入 FLUX.1 / 百炼 `wanx2.1-t2i-turbo` / 豆包 Seedream、MIT 许可的 BiRefNet、IC-Light、LaMa / FLUX.1 Fill [dev]）替换 Mock。<br>2. 实现 SAM-2 点选（后端生成 Embedding 缓存至 Redis + 前端 ONNX Runtime Web 运行 `sam2.1-hiera-tiny-onnx` 实时轮廓高亮）与自由笔刷遮罩（Redis 绑定 `revision_id` + Crop-around-Mask 局部重绘）。<br>3. 实现语义拆层（含 OCR 文字矢量化成层）与营销图模板、20 张批量处理 ZIP 导出。 | 底层管道与 UI 已 100% 稳定，最后一步纯粹是往 Provider 插件里填模型 API，架构零震荡。 |

---

## 六、 扼杀 Vibe Coding 技术债：Google Python 规范与 `CLAUDE.md` 模板

在使用 Claude Code 开发时，请直接在项目根目录创建以下配置文件与 `CLAUDE.md`，将 AI 编程行为关进强类型与架构契约的“笼子”里。

### 6.1 Monorepo 标准目录结构

```text
ai-photo-studio/
├── CLAUDE.md                     # Claude Code 全局工程铁律与命令手册
├── docker-compose.yml            # PostgreSQL 17, Redis 7, 可选 RustFS/MinIO
├── Justfile                      # 统一开发命令 (just dev, just gen-api, just check)
├── backend/
│   ├── CLAUDE.md                 # 后端 Google Python 风格与分层约束
│   ├── pyproject.toml            # uv 依赖 + Ruff (Preview DOC + TC 运行时保护) + Pyright Strict
│   ├── alembic/                  # 数据库迁移脚本
│   └── app/
│       ├── main.py               # FastAPI 入口与生命周期管理
│       ├── core/                 # config.py, security.py, exceptions.py, logging.py
│       ├── models/               # SQLAlchemy 2.0 Mapped 强类型 ORM 模型
│       ├── schemas/              # Pydantic v2 契约 (layer_doc.py, plan.py, sse.py)
│       ├── api/                  # Routers (仅负责 HTTP/SSE 协议转换，禁写业务逻辑)
│       ├── services/             # 核心业务层 (session_svc, plan_validator, dag_runner)
│       ├── agent/                # LangGraph 状态图、Prompt 模板与 Checkpointer
│       ├── tools/                # ToolRegistry 与 28 个 ToolSpec 实现
│       ├── providers/            # 任务型适配器 (mock, NVIDIA genai, DashScope, fal, local-cv)
│       ├── mcp/                  # MCP Server，复用 ToolRegistry 暴露工具
│       └── worker/               # ARQ Worker 入口、任务外壳与 Redis Pub/Sub 进度上报
└── frontend/
    ├── CLAUDE.md                 # 前端 Apple HIG 规范与状态管理边界
    ├── package.json              # React 19 + react-konva (次版本号严格锁齐), Zustand, TanStack Query, Motion
    └── src/
        ├── api/generated/        # 由 openapi-ts 自动生成，严禁手改！
        ├── styles/               # apple-theme.css (Tailwind v4 Tokens)
        ├── components/ui/        # Apple 原子组件 (GlassIsland, ScrubberSlider, SpringCard)
        ├── features/canvas/      # Konva 多图层渲染器、离屏 WebGL2 调色 Canvas 桥接、SAM-2 选区与笔刷层
        ├── features/agent-bar/   # 底部灵动岛命令框、HITL 多步计划卡片、SSE 订阅 Hook
        ├── features/inspector/   # 右侧图层树拖拽面板与 11 项调色检查器
        └── stores/               # Zustand 仅存纯客户端视口状态 (zoom, pan, activeTool)
```

### 6.2 后端 `pyproject.toml`（强制 Google Style + 100% 类型提示 + Pydantic/SQLAlchemy 运行时防崩溃）

将以下配置放入 `backend/pyproject.toml`。其中特别开启了 `preview = true` 以激活 `DOC` (`pydoclint`) 规则，并配置了 `[tool.ruff.lint.flake8-type-checking]` 运行时反射白名单，防止 `TC` 规则配合 `from __future__ import annotations` 将 `uuid.UUID` 或子 Schema 移入 `if TYPE_CHECKING:` 块而引发 Pydantic v2 (`PydanticUndefinedAnnotation`) 与 SQLAlchemy 2.0 运行时崩溃：

```toml
[project]
name = "ai-photo-studio-backend"
version = "0.1.0"
description = "Commercial-grade AI Photo Editing Agent Backend"
requires-python = ">=3.13"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.32.0",
    "pydantic>=2.10.0",
    "pydantic-settings>=2.6.0",
    "sqlalchemy[asyncio]>=2.0.36",
    "asyncpg>=0.30.0",
    "alembic>=1.14.0",
    "redis>=5.2.0",
    "arq>=0.26.1",
    "langchain-core>=0.3.20",
    "langchain-openai>=0.2.10",
    "langgraph>=0.2.50",
    "pyvips>=2.2.3",
    "aioboto3>=13.2.0",
    "httpx>=0.28.0",
    "bcrypt>=4.2.0",
    "pyjwt>=2.10.0",
]

[dependency-groups]
dev = [
    "pytest>=8.3.0",
    "pytest-asyncio>=0.24.0",
    "ruff>=0.8.0",
    "pyright>=1.1.389",
]

[tool.ruff]
line-length = 88
target-version = "py313"

[tool.ruff.lint]
preview = true  # 必须开启以激活处于 Preview 状态的 DOC (pydoclint) 规则
select = [
    "E", "W",   # pycodestyle
    "F",        # pyflakes
    "I",        # isort (Google import sorting)
    "N",        # pep8-naming
    "D",        # pydocstyle (Google docstrings)
    "DOC",      # pydoclint (Docstring args/returns/raises match signature)
    "UP",       # pyupgrade (Enforce Python 3.13 modern syntax: list[str], str | None)
    "ANN",      # flake8-annotations (Enforce 100% type annotations)
    "TC",       # flake8-type-checking (Enforce TYPE_CHECKING blocks safely)
    "TID",      # flake8-tidy-imports (Ban relative imports)
    "B",        # flake8-bugbear
    "SIM",      # flake8-simplify
    "RUF",      # Ruff-specific rules
]
ignore = ["D100", "D104"]

[tool.ruff.lint.flake8-type-checking]
runtime-evaluated-base-classes = [
    "pydantic.BaseModel",
    "sqlalchemy.orm.DeclarativeBase",
]
runtime-evaluated-decorators = [
    "fastapi.APIRouter.get",
    "fastapi.APIRouter.post",
    "fastapi.APIRouter.put",
    "fastapi.APIRouter.patch",
    "fastapi.APIRouter.delete",
]

[tool.ruff.lint.pydocstyle]
convention = "google"

[tool.ruff.lint.flake8-tidy-imports]
ban-relative-imports = "all"

[tool.ruff.lint.isort]
force-sort-within-sections = true
combine-as-imports = true

[tool.pyright]
pythonVersion = "3.13"
typeCheckingMode = "strict"
reportMissingTypeStubs = false
reportUnknownMemberType = true
reportUnknownParameterType = true
reportUnknownVariableType = true
```

### 6.3 可直接复制使用的根目录 `CLAUDE.md`

将以下内容保存为项目根目录的 `CLAUDE.md`，Claude Code 启动时会自动加载并遵守所有约束：

```markdown
# AI Photo Studio — Claude Code Engineering Constitution

## 1. Project Overview & Architecture Philosophy
- **Goal**: An Apple-grade (Pixelmator Pro style) AI Photo Editing Agent & Multi-Layer Canvas Studio.
- **Hybrid Execution Engine**:
  1. `SYNC_DOCUMENT` (`queued=False`): Crop, flip, rotate, scale, move, layer opacity/z-index, and **all 11 color adjustments** mutate `LayerDocument` JSONB in-process (<20ms). Because Konva natively uses 2D Canvas CPU filters and does not support WebGL filters directly, each raster layer renders its 11-parameter GLSL shader on a hidden **offscreen WebGL2 Canvas** (`HTMLCanvasElement`) and passes it into `<KonvaImage image={webglCanvas} />`. **NEVER run CPU Pillow color grading on the backend or CPU `ImageData` loops in Konva filters.**
  2. `ASYNC_WORKER` (`queued=True`): Text-to-image (`FLUX.1`, `wanx2.1-t2i-turbo` / `wanx2.1-t2i-plus`, `Seedream`), background removal (MIT-licensed `BiRefNet` as commercial default), SAM-2 layer decomposition, inpainting (`LaMa` / `FLUX.1 Fill [dev]`), relighting (`IC-Light`), outpainting, and upscaling run via ARQ workers through a pluggable `BaseVisionProvider` (`MockVisionProvider` for dev/test, `CloudAPIProvider` for production).

## 2. Hard Anti-Tech-Debt Guardrails (NON-NEGOTIABLE)
1. **Contract-First OpenAPI Sync**:
   - Backend Pydantic v2 schemas in `backend/app/schemas/` are the Single Source of Truth.
   - **NEVER hand-write TypeScript API types or fetch wrappers in `frontend/`**. Always run `pnpm gen:api` after modifying any FastAPI router or Pydantic schema.
2. **Google Python Style Guide, Strict Typing & Runtime Annotation Safety**:
   - Target Python 3.13. Use built-in generics (`list[str]`, `dict[str, Any]`) and union syntax (`str | None`). `typing.List`, `typing.Optional`, and bare `Any` are strictly forbidden.
   - Do NOT move types used in Pydantic `BaseModel` fields, SQLAlchemy `Mapped[...]` columns, or FastAPI route signatures into `if TYPE_CHECKING:` blocks, as they are evaluated at runtime.
   - Every public class, function, and method MUST have a Google-style docstring (`Args:`, `Returns:`, `Raises:`) and 100% explicit parameter and return type annotations.
   - Absolute imports only (`from app.services...`). Relative imports (`from ..models...`) are banned.
3. **Frontend State Separation & React 19 Version Alignment**:
   - Pin matching minor versions of `react`, `react-dom`, and `react-konva` (e.g., `19.2.x` with `react-konva@19.2.x`) to satisfy `ReactKonvaCore` peer checks.
   - **TanStack Query**: Owns all server state (`EditSession`, `Revision` history chain, `Asset` URLs & `blurhash` placeholders).
   - **Zustand**: Owns ONLY transient client viewport state (`zoom`, `pan`, `activeTool`, `brushSize`, `isComparing`, `liveSliderPreview`). Never duplicate server `LayerDocument` inside Zustand permanent store.
4. **Apple HIG Design System Enforcement**:
   - Full-bleed dark canvas (`#0F0F12`) with 4 floating translucency islands (`backdrop-blur-2xl bg-zinc-900/75 border border-white/10`), aligned with the latest macOS/iPadOS Pixelmator Pro guidelines.
   - All layout transitions and popovers MUST use `motion` spring physics (`stiffness: 380, damping: 32`).
   - Never use raw HTML `<input type="range">` or generic Bootstrap/admin-template layouts; always use `ScrubberSlider` and `GlassIsland` primitives.

## 3. Verification Commands (Run After Every Task)
- Backend Lint & Format: `cd backend && uv run ruff check --fix . && uv run ruff format .`
- Backend Strict Type Check: `cd backend && uv run pyright`
- Backend Unit Tests: `cd backend && uv run pytest`
- Frontend Type & Lint Check: `cd frontend && pnpm biome check --write . && pnpm tsc --noEmit`
```

---

## 七、 切换新账号后的无缝续接指南（附开局 Prompt）

当你切换到新的账号继续设计或开始编写代码时，只需**上传本 Markdown 文件**，并复制发送以下开局指令，新的 AI 就能瞬间接上我们所有的讨论上下文与工程修正细节：

> **复制给新账号的开局 Prompt**：
> “我上传了《AI 修图智能体全栈项目：总体架构设计与开发蓝图》Markdown 文档。这份文档已完成全量联网核实，汇总了原参考项目的 10 大模块、业务链路，以及我们敲定的商业级改进方案（Apple Pixelmator Pro 毛玻璃前端风格、前端离屏 WebGL2 Canvas + Konva 桥接 60FPS 实时调色 + 后端 Serverless AI Provider 双路轻量化架构、BiRefNet MIT 商用合规选型、带有 Ruff Preview 与 Type-Checking 运行时保护的 Google Python Style 强类型规范、以及 M1~M5 零返工里程碑）。请先完整阅读这份文档，然后我们从 **Milestone 1（契约锁定、PostgreSQL 数据库模型、FastAPI 骨架与前端初始化）** 开始，帮我审查细化 M1 的具体代码实现方案与给 Claude Code 的分步执行 Prompt。”


---

## 八、 已落地商业化与可观测增强模块（Milestone 5+ 演进）

在完成 M1~M5 核心基线后，项目进一步落地了以下商业化与工程可观测模块（均已纳入 OpenSpec 规范与前后端测试）：

1. **批量处理流水线（Batch Studio · `/batch`）**：
   - 后端：`batch_jobs` / `batch_job_items` 表（`0011_batch_jobs.py`）、`POST /api/batch-jobs`（1~20 张图、1~5 步有序流水线）、ARQ `execute_batch_job`（单图故障隔离）、`GET /api/batch-jobs/{id}/events`（Redis Pub/Sub SSE 订阅重放）及 `export-zip`（含 `manifest.json`）。
   - 前端：`frontend/src/pages/batch/BatchStudioPage.tsx`，支持拖拽批量上传、流水线编排、模板预设套用、实时进度网格与一键导出 ZIP。
2. **营销场景模板与自定义 CRUD（`/api/marketing-templates`）**：
   - 后端：内置 4 类投放模板 + `user_marketing_templates` 用户自定义模板表（`0012_user_marketing_templates.py`），支持 `GET` / `POST` / `PATCH` / `DELETE` / `POST /apply`（内置模板 `403 template.immutable` 保护），并内置/派生 `batch_steps`。
   - 前端：`MarketingTemplatesSection.tsx`、`MarketingTemplateModal.tsx`、`CustomTemplateModal.tsx`，支持从 Workspace 直接新建/编辑/删除自定义模板，或一键跳转 `/batch?templateId=...` 批量出图。
3. **浏览器端 SAM-2 ONNX 实时悬停预览**：
   - 后端：`POST /api/sessions/{id}/segment-embedding` 提取并缓存 `float16 + gzip` 图像嵌入至 Redis（`sam:embedding:{sha256}`），`GET /api/sessions/segmentation/decoder-model` 可选提供本地量化解码器 `.onnx`。
   - 前端：`samOnnxPreview.ts` 与 `useSamHoverPreview.ts` 按需懒加载 `onnxruntime-web`（`webgpu` → `wasm` 自动降级），在 `SelectionToolbar.tsx` 实时展示预览就绪/回退状态，无运行时或模型时静默回退至服务端 `segment-point`。
4. **用量与成本统计看板（`/usage`）**：
   - 后端：`GET /api/usage/summary?days=7|30|90` 聚合用户的 `ToolRun` 调用次数、成功率、平均耗时、存储占用、批处理统计、实时队列配额与估算费用。
   - 前端：`frontend/src/pages/usage/UsageDashboardPage.tsx` 提供 KPI 卡片、每日趋势 SVG 图表、工具/来源分布与最近运行明细。
5. **Live Agent 评测与 Verified Record/Replay**：
   - 见 [`docs/live-agent-evaluation.md`](docs/live-agent-evaluation.md)：提供 `just eval-live`（真实 Planner 评测与基线回归检测）、`just eval-record`（脱敏且通过离线校验的 fixture 晋升）与 `just eval-replay`（离线快照回放）。
