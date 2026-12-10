## Why

除文生图外，`CloudAPIProvider` 的 `remove_background`、`decompose_layers`、`inpaint`、`relight`、`upscale` 全部直接委托 `MockVisionProvider`：用户点“去背景”得到程序化椭圆，点“超分”得到插值放大。核心 AI 能力仍是占位实现，产品价值不成立，也阻塞了选区与智能拆层。

## What Changes

- 将仅覆盖文生图的 `ImageGenAdapter` 扩展为按任务声明的视觉适配器协议：`generate`、`remove_background`、`segment`、`decompose_layers`、`inpaint`、`relight`、`upscale`；每个 provider 显式声明支持的任务集合。
- `CloudAPIProvider` 为每个任务实现真实上游调用（Replicate / fal.ai / 自托管 GPU 端点），按任务独立降级，不再无条件委托 mock。
- 新增任务级路由：按 `task + priority + 凭据可用性` 选择 provider，形成任务级 fallback 链。
- 统一超时、重试、进度映射、错误码与成本记账；mock 仅在显式开发模式或全部 provider 失败时作为最终兜底。
- 配置扩展：每个 provider 声明支持的 `tasks`，新增任务级模型与端点配置。
- 新增只读能力查询接口，暴露当前可用的视觉任务与降级状态，供前端提示。

## Capabilities

### New Capabilities

无新增能力；本次变更扩展现有 provider 契约。

### Modified Capabilities

- `provider-registry`: 从“文生图优先级路由”扩展为“按任务能力路由”，新增任务声明、任务级优先级与任务级降级要求。
- `async-pipeline-and-provider`: `BaseVisionProvider` 的真实实现语义、任务能力声明、任务级降级与成本/进度契约发生变化。

## Impact

- `backend/app/providers/`（adapters、cloud_provider、base、mock）
- `backend/app/core/config.py`（provider tasks 与任务级模型配置）
- `backend/app/worker/worker.py`（任务分发与错误映射）
- `backend/app/api/`（能力查询接口）
- `backend/tests/`（provider 路由、降级、任务执行）
- 新增外部依赖与 env vars；若成本记账落库则需 Alembic 迁移
