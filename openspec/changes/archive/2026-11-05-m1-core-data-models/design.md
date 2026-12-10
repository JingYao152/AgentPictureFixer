## Context

See `proposal.md - Why` 与根目录 `ARCHITECTURE.md` 第四节。本项目采用非破坏性编辑模型，整个图像编辑状态由包含 11 项调色参数和图层树的 `LayerDocument` JSONB 承载。为了确保 Milestone 1~5 期间零表结构推翻重构，必须在编写业务接口前一次性锁定完整的底层数据模型与异步数据库持久化管道。

## Goals / Non-Goals

**Goals:**
- 实现强类型 Pydantic v2 `LayerDocument` 结构体，提供严格的属性约束和双向 JSON 序列化。
- 实现 6 张核心 PostgreSQL 表的 SQLAlchemy 2.0 ORM 映射模型（`users`, `assets`, `edit_sessions`, `revisions`, `execution_plans`, `tool_runs`），全部采用现代 `Mapped[...]` 强类型注解。
- 实现基于 `asyncpg` 的异步数据库会话生成器 (`get_db_session`) 与生命周期管理。
- 配置支持异步运行的 Alembic 迁移环境，并生成初始数据库 DDL 迁移文件。
- 编写端到端单元测试验证契约校验、JSONB 映射与 ORM 关联关系。

**Non-Goals:**
- 实现具体的用户注册/登录 API 端点（属于后续路由任务）。
- 实现 S3/RustFS 签名 URL 上传业务逻辑（属于后续存储服务任务）。
- 实现 ARQ Worker 的具体执行逻辑（属于 Milestone 3 任务）。

## Decisions

### 1. 文档树存储：快照式 JSONB 优于增量 Diff
- **Decision**: 在 `revisions.document` 字段中存储每一版的完整 `LayerDocument` JSONB 快照，而非仅存操作 Diff。
- **Rationale**: 典型图片编辑会话的 Revision 数量在 10~50 个之间，单份 `LayerDocument` 体积通常小于 4KB，PostgreSQL 17 的 TOAST 机制具备高效透明压缩；快照模式可实现 O(1) 瞬间切回历史版本，避免回放 Diff 链带来的状态漂移与计算开销。
- **Alternatives considered**: 仅存 `jsondiffpatch` 增量 Diff（在服务端重构任意历史节点时需要按序回放所有步骤，容易因单一版本解析错误导致后续全链失效）。

### 2. 全局主键策略：UUIDv4
- **Decision**: 所有实体表的主键均采用 `uuid.UUID`（`as_uuid=True`），图层节点 ID 采用带前缀短 UUID（如 `layer_a1b2c3d4`）。
- **Rationale**: 便于在前端或外部异步任务中提前生成 ID，天然支持分布式并发写入，防止连续自增整数 ID 遍历泄露商业数据。
- **Alternatives considered**: 自增 `BIGINT`（难以安全地在任务入队前由客户端或网关预分配）。

### 3. ARQ Job ID 直通设计：`tool_runs.id == job_id`
- **Decision**: 异步工具任务表 `tool_runs` 的主键 UUID 直接作为 ARQ 任务提交给 Redis 时的 `job_id`。
- **Rationale**: 极大简化状态查询与进度推送。Worker 无需在额外映射表中查找上下文，通过 `job_id` 即可直接更新 `tool_runs` 并向 Redis Pub/Sub 频道 `run:{id}` 发布进度。
- **Alternatives considered**: 生成独立的 `job_id` 并在 `tool_runs` 中维护外键（增加冗余索引和查找成本）。

### 4. 循环外键解耦：`edit_sessions` 与 `revisions`
- **Decision**: `edit_sessions` 包含 `current_revision_id`（指向当前激活版本），而 `revisions` 包含 `session_id`（归属会话）。将 `current_revision_id` 设置为 `nullable=True`，并在 SQLAlchemy 关系中配置 `post_update=True` / Alembic 中配置延迟外键。
- **Rationale**: 会话创建初期尚未生成第一版 Revision，允许 `current_revision_id` 初始为空，首次初始化画布文档后再写入并指向 Revision 0。

## Risks / Trade-offs

- **[Risk]** Pydantic 模型和 SQLAlchemy ORM 之间的类型双向转换可能出现不一致。
  → **Mitigation**: 使用 Pydantic 的 `model_config = ConfigDict(from_attributes=True)`，并在单元测试中强制测试 ORM 模型与 Pydantic 模型的互相转换。
- **[Risk]** `asyncpg` 驱动要求异步迁移环境配置复杂。
  → **Mitigation**: 在 `alembic/env.py` 中使用 `async_engine.connect()` 配合 `await connection.run_sync(do_run_migrations)` 编写标准异步迁移驱动模板。
