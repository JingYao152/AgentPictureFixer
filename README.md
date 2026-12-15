# AI Photo Studio

[![CI](https://github.com/JingYao152/AgentPictureFixer/actions/workflows/ci.yml/badge.svg)](https://github.com/JingYao152/AgentPictureFixer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev/)

中文 | [English](README.en.md)

Apple Pro 质感的多图层非破坏画布工作室与全栈 AI 修图智能体。

结合 **<20ms 进程内同步渲染（WebGL2 + Konva）** 与 **异步视觉模型编排（ARQ + Redis Pub/Sub + SSE）**，在统一 29 工具契约之上提供 **Clarify / ReAct / Plan-And-Execute** 三模式智能体、VLM 画布观察与 Verify 自检闭环、MCP Server 接入、BYOK 加密密钥配置与分层 PSD 互通。

---

## 核心特性

- **混合执行引擎**：17 个同步工具（裁剪、翻转、旋转、缩放、移动、混合模式、蒙版、文字、撤销、11 参 WebGL2 实时调色）进程内直改 `LayerDocument` JSONB；12 个异步视觉工具（生图、BiRefNet/u2net 去背景、拆层、目标提取为图层、OCR 文字提取、文字区域替换、点选抠图、局部重绘/消除、换背景、重打光、扩图、Real-ESRGAN 超分）经 ARQ Worker 调度并实时推送 SSE 进度，支持 DashScope 多参考图生图/重打光、NVIDIA NIM FLUX.2/Nemotron OCR 及 `SAM_REMOTE_URL` 远程纯 CPU ONNX 推理卸载（`segment` + `remove_background` + 分块 `upscale`）。
- **可控 AI 修图智能体**：确定性路由按指令复杂度自动分流 `Clarify`（意图澄清）、`ReAct`（边调边看迭代循环，含重复动作拦截与异步交接）和 `Plan-And-Execute`（DAG 依赖校验、人工确认、单步重试、崩溃对账恢复），配合 VLM 视觉观察与 Verify 自动复查。
- **专业画布与端侧 SAM-2 预览**：Apple HIG 深/浅双主题与毛玻璃悬浮岛、11 参 WebGL2 非破坏调色 + 风格预设、图层拖拽排序与缩略图、按住对比 / 分屏对比、笔刷 + 浏览器端 `onnxruntime-web`（WebGPU → WASM 降级 + Redis Embedding 缓存）SAM-2 实时轮廓预览、多参考图与分层 PSD 导入/导出、内置示例项目与一键快捷 Prompt。
- **营销模板与批量流水线（`/batch`）**：内置 4 类营销场景模板并支持用户自定义模板 CRUD（`1:1` / `4:5` / `9:16`），可在 Batch Studio 一次上传最多 20 张图片、一键套用模板流水线、SSE 实时追踪单图进度并打包导出 ZIP（含 `manifest.json`）。
- **用量看板（`/usage`）与可观测评测**：按用户实时聚合 AI 调用量、成功率、队列配额、存储占用与估算费用；提供 `eval-live` / `eval-record` / `eval-replay` 真实模型评测与可移植离线录制回放闭环。
- **开放生态与并发可靠**：内置 stdio / HTTP MCP Server（支持个人访问令牌 PAT）供 Claude Code / Cursor 直接调用修图；支持按用户加密保存 BYOK Provider 密钥；后端 `SELECT ... FOR UPDATE` 领取任务 + `base_revision_id` 乐观并发控制，前端单飞保存 + 跨端版本冲突合并。

---

## 系统架构

```
  Browser (React 19 · Konva · WebGL2 · TanStack Query · Zustand)
        │  REST / SSE / Contract-First OpenAPI SDK (via Nginx)
        ▼
  FastAPI API & MCP Server (Multi-Worker Uvicorn · Python 3.13 · SQLAlchemy 2.0 · Pydantic v2)
    ├── PostgreSQL 17 ◀── PgBouncer (Transaction Pooling, DB_PGBOUNCER_MODE=true)
    ├── Agent Engine ──▶ Mode Router (Clarify / ReAct / Plan DAG)
    │                     ├── 17 SYNC_DOCUMENT Tools ──▶ LayerDocument JSONB (<20ms)
    │                     └── 12 ASYNC_WORKER Tools ───▶ Queue Redis (AOF noeviction)
    │                                                        │
    └── VLM Observe & Verify ◀── Revision Snapshots ◀── 4-Queue ARQ Workers
                                                         ├── q:io_cloud (CloudIOWorkerSettings · Cloud/BYOK)
                                                         ├── q:local_cv (LocalCVWorkerSettings · CPU/ONNX)
                                                         ├── q:batch_item (BatchItemWorkerSettings · Batch/ZIP)
                                                         ├── q:control (ControlWorkerSettings · Cron/Verify)
                                                         └── Cache Redis (allkeys-lru) ──▶ SSE Pub/Sub Live Stream
```

---

## 界面预览

| 暗色专业工作区 | 智能体计划审查与执行追踪 |
| :---: | :---: |
| ![Studio Dark Editor](docs/testing/screenshots/01-editor-uploaded.png) | ![Agent Plan Review](docs/testing/screenshots/agent-modes-plan.png) |

---

## 快速开始

### 1. 容器一键启动（推荐）

```bash
cp .env.example .env
just up          # 启动 PostgreSQL 17 + PgBouncer、双 Redis 7、自动迁移、多 Worker API、4 队列隔离 ARQ Worker 与前端 Web
just ps          # 查看服务健康状态
# 可选：同时启动可观测性栈（Prometheus :9090 + Grafana :3001）
docker compose --profile app --profile monitoring up -d
```

> 本地演示如需在 `/login` 开启「一键体验演示账号」按钮，可在 `.env` 中设置 `DEMO_LOGIN_ENABLED=true`（默认关闭）。

### 2. 本地开发启动

```bash
just infra-up    # 启动 PostgreSQL 17、PgBouncer 与双 Redis 7（队列 + 缓存/PubSub）
just dev-backend # 启动 FastAPI (:8000)
# 新终端启动本地单进程兼容 Worker（生产/容器使用 4 队列独立 Worker）
cd backend && uv run arq app.worker.worker.WorkerSettings
# 新终端启动前端开发服务 (:5173)
just dev-frontend
```

### 3. 质量门禁与离线评测

```bash
just verify      # Ruff + Pyright + Biome + TypeScript + 后端单测 + 前端单测 + Agent 离线评测
just eval        # 仅运行离线 Agent 行为评测（输出 JSON/Markdown 报告）
just smoke       # 模型无关端到端冒烟（注册 → 建会话 → 生成 → 计划 → 导出）
```

---

## 架构与文档索引

- **系统完整架构**：[`ARCHITECTURE.md`](ARCHITECTURE.md) · [`CONSTITUTION.md`](CONSTITUTION.md)
- **Live Agent 评测与录制回放**：[`docs/live-agent-evaluation.md`](docs/live-agent-evaluation.md)
- **MCP Server 接入指南**：[`docs/mcp-server.md`](docs/mcp-server.md)
- **Provider 配置与部署**：[`docs/provider-profiles.md`](docs/provider-profiles.md) · [`docs/deployment.md`](docs/deployment.md)
- **100x 扩容压测与可观测性方案**：[`docs/testing/scale-100x-plan.md`](docs/testing/scale-100x-plan.md)（配合 `docker compose --profile app --profile monitoring up -d` 启动 Prometheus `:9090` 与 Grafana `:3001` 看板）

---

## 参与贡献

欢迎提交 Issue 与 Pull Request！请先阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md) 与 [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) 了解开发规范、OpenSpec 提案流程与质量门禁要求。安全漏洞请遵循 [`SECURITY.md`](SECURITY.md) 私密报告。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
