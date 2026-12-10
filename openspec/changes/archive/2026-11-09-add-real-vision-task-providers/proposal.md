## Why

provider 路由与适配器框架已经落地，但真实可用的只有 `generate`（NVIDIA genai）；`remove_background`、`segment`、`decompose_layers`、`inpaint`、`relight`、`upscale` 六个任务仍全部回退到 `MockVisionProvider`。用户点“去背景”得到程序化椭圆、点“超分”得到插值放大，产品核心价值不成立。Phase A 测试基线已经完成，其 Phase B 触发条件正是“每接入一个真实 provider 补验收”，现在补齐六个非生图任务。

## What Changes

- 新增 `fal` 上游协议（同步 HTTP）及对应适配器，实现 `remove_background`、`segment`、`decompose_layers`、`inpaint`、`relight`、`upscale` 六类非生图任务；`generate` 继续由现有 NVIDIA `nvidia-genai` provider 提供，本次不迁移。
- 保留现有 `openai`、`nvidia-genai` 协议；后续 Replicate / 自托管网关可复用同一 `VisionAdapter` 契约。
- 建立按任务的默认模型目录：BiRefNet（去背景）、SAM 3 / SAM-2（点选与文本引导分割，默认 SAM 3）、LaMa / FLUX.1 Fill（局部重绘）、IC-Light（重打光）、超分模型（2x / 4x）；模型 ID 均可通过 `task_models` 覆盖。
- `decompose_layers` 以“BiRefNet 主体抠图 + LaMa / FLUX Fill 背景修复”组合实现，返回 `subject` 与 `background` 两份图像字节。
- `segment` 契约新增可选 `prompt`：有文本时走 Grounded-SAM 文本引导分割，无文本时走点选；不支持 prompt 的 provider 以安全错误拒绝，由任务路由降级到下一个 provider。
- 去背景输出统一归一化为源分辨率 RGBA alpha PNG；分割输出统一为源分辨率 8-bit alpha PNG。
- 新增每个任务的 mocked-HTTP 契约测试与 `REAL_PROVIDER_SMOKE=1` 门控的 live smoke；更新 `docs/testing/phase-a-report.md` 的 Phase B 能力矩阵。
- 能力查询接口继续报告每个任务当前由真实 provider 还是 mock 兜底，不暴露凭据；响应结构不变。

## Capabilities

### New Capabilities

无新增能力；本次变更扩展现有 provider 契约与路由。

### Modified Capabilities

- `provider-registry`: 新增 `fal` 协议、按任务模型目录、真实 provider 覆盖与能力报告语义。
- `async-pipeline-and-provider`: `segment` 可选 prompt、`decompose_layers` 组合实现、每个任务的真实上游执行与掩码归一化。

## Impact

- `backend/app/providers/adapters.py`、`cloud_provider.py`、`base.py`、`mock_provider.py`（`segment` 签名透传）
- `backend/app/core/config.py`（`protocol` 取值与默认模型目录）
- `backend/tests/test_cloud_provider.py`、`test_real_provider_smoke.py`，以及新增的按任务契约测试
- `docs/testing/phase-a-report.md`（Phase B 能力矩阵与实测记录）
- 配置文档补充 `FAL_KEY` 与 provider 示例
- NVIDIA `nvidia-genai` 继续作为 `generate` 的 provider，不受本变更影响
- 外部依赖：fal.ai 账号与网络访问（仅非生图任务）；无数据库迁移、无 API schema 变更、无前端产品代码改动
