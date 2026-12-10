## Why

本项目为基于全新双路轻量化架构的商业级 AI 修图智能体全栈系统（依据《AI 修图智能体全栈项目：总体架构设计与开发蓝图 V2》）。为了防止开发过程中的 Vibe Coding 技术债、保证 200MB 以内极低内存占用与 60FPS 端侧调色性能，需要在编写任何业务代码前完成工程底座的规范化初始化，锁定 Monorepo 目录结构、开发环境、Git 忽略规则与工程宪法。

## What Changes

1. **Git 与版本控制环境**：初始化 Git 仓库，配置多技术栈（Python 3.13、Node 24、Docker、macOS、AI 缓存权重）的严密 `.gitignore`。
2. **架构蓝图与工程宪法归档**：将 Blueprint V2 归档至根目录 `ARCHITECTURE.md`，并在根目录、`backend/`、`frontend/` 分别建立强约束的 `CLAUDE.md`。
3. **后端工程底座 (`backend/`)**：配置基于 `uv` 的 Python 3.13 依赖管理方案，写入严格遵循 Google Python Style 的 `pyproject.toml`，开启 Ruff `preview = true` 并配置 `flake8-type-checking` 运行时反射白名单与 Pyright Strict 模式。
4. **前端工程底座 (`frontend/`)**：配置基于 `pnpm` 的 React 19 + TypeScript + Vite 骨架，锁定与 React 19 次版本号完全对齐的 `react-konva` 版本，引入 Tailwind CSS v4 与 Apple Design Tokens。
5. **本地基础设施与统一命令**：创建 `docker-compose.yml`（PostgreSQL 17, Redis 7, RustFS/MinIO）和 `Justfile` 统一研发命令。
6. **OpenSpec 配置优化**：更新 `openspec/config.yaml` 注入项目上下文与契约护栏。

## Capabilities

### New Capabilities
- `workspace-scaffold`: 定义 Monorepo 目录分层、后端 Python 3.13/uv 环境与代码质量检测规则、前端 React 19/Tailwind v4 依赖锁与类型检查规则、本地基础设施配置与统一命令标准。

### Modified Capabilities
<!-- None -->

## Impact

- **文件系统**：创建 `backend/`、`frontend/` 及根目录工程配置文件，初始化 `.git/`。
- **开发工具链**：引入 `uv`（Python 依赖）和 `pnpm`（Node 依赖），统一通过 `just` 编排。
- **环境要求**：系统需具备 `git`, `uv`, `pnpm`, `node >= 20`, `python >= 3.13`, `docker` (可选用于基础设施)。
