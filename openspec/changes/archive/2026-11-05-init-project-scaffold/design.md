## Context

See `proposal.md - Why` 与根目录蓝图 `ARCHITECTURE.md`。本项目基于双路混合架构（端侧离屏 WebGL2 Canvas 桥接 60FPS 调色 + 云端 Serverless AI 网关），后端常驻内存目标控制在 200MB 以内，前端遵循 Apple HIG (Pixelmator Pro 风格)。项目初始化必须从一开始锁定代码规范、工具链配置及版本约束，杜绝后续重构成本。

## Goals / Non-Goals

**Goals:**
- 初始化 Git 仓库并建立完善的多语言（Python/TypeScript/Docker/OS/AI 资产）`.gitignore`。
- 固化工程架构蓝图与 Claude Code 工程宪法（`CLAUDE.md`），配置预防 Vibe Coding 技术债的静态分析工具链（Ruff Preview + flake8-type-checking 白名单 + Pyright Strict）。
- 初始化 `backend/` 依赖体系（`uv`、Python 3.13、FastAPI、SQLAlchemy 2.0、pyvips 等核心依赖声明）。
- 初始化 `frontend/` 依赖体系（`pnpm`、React 19、TypeScript、Tailwind CSS v4，并精准对齐 `react-konva` 次版本号）。
- 编排本地基础设施容器（PostgreSQL 17, Redis 7, RustFS）与统一开发任务管理脚本（`Justfile`）。

**Non-Goals:**
- 编写业务 API 端点或具体数据模型（属于 Milestone 1 业务实施任务）。
- 实现具体的 WebGL2 着色器与画布组件渲染（属于 Milestone 2 任务）。
- 配置远程模型 API 密钥或云端存储集成（属于 Milestone 3~5 任务）。

## Decisions

### 1. 依赖管理选型：uv (后端) + pnpm (前端)
- **Decision**: 后端统一采用 `uv` 管理 Python 3.13 虚拟环境及依赖，前端统一采用 `pnpm` 管理 Node 依赖。
- **Rationale**: `uv` 是目前最快速的 Python 包管理工具，支持清晰的 lockfile 与工作区隔离；`pnpm` 具有严格的依赖隔离和极速硬链接特性，能避免 `npm` 的幽灵依赖问题。
- **Alternatives considered**: Poetry/Pipenv（启动缓慢且难以管理复杂的 C 扩展环境）、npm/yarn（缓存和幽灵依赖问题）。

### 2. 后端代码质量体系：Ruff (Preview DOC + TC 白名单) + Pyright Strict
- **Decision**: 在 `backend/pyproject.toml` 中开启 `preview = true` 以激活 `DOC` (`pydoclint`) 规则，并配置 `[tool.ruff.lint.flake8-type-checking]` 的 `runtime-evaluated-base-classes`（包含 `pydantic.BaseModel` 和 `sqlalchemy.orm.DeclarativeBase`）。
- **Rationale**: 配合 `from __future__ import annotations` 时，Ruff 的 TC 规则容易将字段类型移入 `if TYPE_CHECKING:`，导致 Pydantic v2 与 SQLAlchemy 2.0 在运行时反射字段类型时崩溃（报 `PydanticUndefinedAnnotation`）。配置白名单可从根本上预防此类运行时崩溃。
- **Alternatives considered**: 禁用 `flake8-type-checking`（会导致测试或类型检查期循环引用问题频发）。

### 3. 前端版本锁定策略：React 19 与 react-konva 次版本强对齐
- **Decision**: 在 `frontend/package.json` 中显式锁定与 React 19 次版本号对应的 `react-konva` 版本（如 `react@19.2.x` 匹配 `react-konva@19.2.x`）。
- **Rationale**: `ReactKonvaCore` 在运行时强校验 React 次版本号，小版本错配会导致运行时警告或无法正常更新 Fiber 树。
- **Alternatives considered**: 自由使用 `^19.0.0`（在 pnpm install 更新依赖时极易引入不兼容的次版本号冲突）。

### 4. 任务编排工具：Justfile
- **Decision**: 使用 `Justfile` 作为 Monorepo 全局任务入口，封装 `just dev-backend`, `just dev-frontend`, `just check`, `just lint` 等跨平台命令。
- **Rationale**: 语法比 Makefile 现代干净，原生支持变量传递、跨平台和命令聚合，减少开发者记忆路径和长参数负担。
- **Alternatives considered**: npm scripts（后端命令难以优雅嵌套）、Makefile（Windows 兼容性较弱）。

## Risks / Trade-offs

- **[Risk]** 本地可能未安装 `pyvips` 底层 C 库（`libvips`）。
  → **Mitigation**: 在初始化文档中注明 macOS 可通过 `brew install vips` 安装，并提供环境预检提示。
- **[Risk]** Docker 守护进程未启动导致本地数据库服务起不来。
  → **Mitigation**: 配置文件提供本地 SQLite/内存降级说明，并保证 `just check` 在无 Docker 情况下依然可以运行代码静态检查。
