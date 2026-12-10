## Why

根据《AI 修图智能体全栈项目：总体架构设计与开发蓝图 V2》的 Milestone 1 要求，必须在编写任何业务接口前“Day 1 锁定核心契约”，防止后续阶段推翻重构。本项目采用基于非破坏性编辑的多图层画布架构，所有调色与几何变换均存入 PostgreSQL JSONB 的 `LayerDocument` 树，撤销/重做通过树状 `revisions` 版本链实现。本变更旨在锁定并实现全栈的核心数据契约、SQLAlchemy 2.0 ORM 映射模型、异步数据库引擎与 Alembic 迁移体系。

## What Changes

1. **多图层文档契约 (`backend/app/schemas/layer_doc.py`)**：使用 Pydantic v2 实现非破坏性画布文档树，包含 `ColorAdjustments`（11 项调色参数）、`CropBox`、`Transform2D`、`LayerNode`（支持 raster 与 text 图层）及根文档 `LayerDocument`，设置严格的数值边界与校验规则。
2. **PostgreSQL 17 核心 ORM 映射 (`backend/app/models/`)**：使用 SQLAlchemy 2.0 `Mapped[...]` 强类型体系实现 6 张核心数据库表：
   - `User` (`users`): 用户认证与资产归属。
   - `Asset` (`assets`): 资产元数据、存储路径与 `blurhash` 占位符。
   - `EditSession` (`edit_sessions`): 编辑会话、当前修订号指针与候选图资产。
   - `Revision` (`revisions`): 树状版本链、`document` JSONB 存储与操作摘要。
   - `ExecutionPlan` (`execution_plans`): Agent 多步计划 DAG 步骤。
   - `ToolRun` (`tool_runs`): 单步工具执行记录（`id` 直通 ARQ `job_id`，支持状态与进度追踪）。
3. **异步数据库连接底座 (`backend/app/core/database.py`)**：配置基于 `asyncpg` 的 SQLAlchemy 异步引擎 (`create_async_engine`)、`async_sessionmaker` 与 FastAPI 依赖注入生成器。
4. **Alembic 异步数据库迁移框架 (`backend/alembic/`)**：配置 `alembic.ini` 与 `env.py` 支持异步模式，生成覆盖 6 张表的初始迁移脚本 (`0001_initial_core_models.py`)。
5. **单元测试与契约自校验 (`backend/tests/test_schemas.py`)**：验证 `LayerDocument` 序列化/反序列化、边界值拦截及 ORM 元数据完整性。

## Capabilities

### New Capabilities
- `core-data-contract`: 统一锁定多图层画布文档树（`LayerDocument`）的数据结构、校验规则，以及 PostgreSQL 17 的 6 张核心数据表模型与异步持久化底座。

### Modified Capabilities
<!-- None -->

## Impact

- **后端应用**：引入 `app/schemas/layer_doc.py`、`app/models/*.py`、`app/core/database.py`、`alembic/` 迁移脚本。
- **数据库**：定义 6 张核心表，支持 JSONB 文档树与 UUID 主键。
- **前端集成**：作为后续生成前端 TypeScript 强类型 SDK（`openapi-ts`）的单一大脑真理源（Single Source of Truth）。
