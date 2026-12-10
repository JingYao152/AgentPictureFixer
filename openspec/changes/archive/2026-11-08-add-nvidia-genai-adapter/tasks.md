## 1. 配置与适配器

- [x] 1.1 在 `backend/app/core/config.py` 的 `ProviderConfig` 增加 `protocol: Literal["openai", "nvidia-genai"] = "openai"`；验证：新增配置测试断言省略 `protocol` 时为 `openai`、显式 `nvidia-genai` 可解析、非法值被拒绝。
- [x] 1.2 在 `backend/app/providers/adapters.py` 新增 `NvidiaGenAIAdapter(OpenAICompatibleAdapter)`，只覆盖 `generate()` 与 `_path_for()`：`{base_url}/genai/{model}`、body 仅 `prompt/width/height/seed/steps`、`schnell` 用 4 步其余 50 步、`count` 循环请求、非 `generate` 任务抛 `AdapterError(SERVICE_ERROR)`；验证：新增单元测试通过（见 2.1–2.3）。
- [x] 1.3 在 `build_adapters()` 中按 `provider.protocol` 选择 `NvidiaGenAIAdapter` 或 `OpenAICompatibleAdapter`，保持返回类型与优先级排序不变；验证：测试断言两种 protocol 各自的适配器类型。

## 2. 契约测试

- [x] 2.1 测试 genai 请求：`count=1` 时 POST 到 `https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.1-dev`，body 含 `prompt/width/height/seed/steps` 且不含 `model/n/size/response_format`，`artifacts[].base64` 解码为原始字节；验证：`cd backend && uv run pytest tests/test_cloud_provider.py -q`。
- [x] 2.2 测试多候选与步数：`count=2` 时 `post.await_count == 2` 且返回两张图；模型名含 `schnell` 时 `steps == 4`，否则 `50`；验证：同一测试文件通过。
- [x] 2.3 测试错误路径：非 `generate` 任务直接抛 `AdapterError`；上游 403/404 时 `hybrid` 模式回落 Mock 并带 `SERVICE_ERROR` 的 `fallback_reason`，`strict` 模式抛 `ProviderUnavailableError`；验证：同一测试文件通过。

## 3. 本地配置与端到端验证

- [x] 3.1 用户提供 NIM key 后，在本地 `backend/.env` 增加 `CLOUD_PROVIDERS` 的 `nvidia-genai` 条目（`base_url=https://ai.api.nvidia.com/v1`、`model=black-forest-labs/flux.1-dev`、`tasks=["generate"]`、`timeout_seconds=120`）；验证：`backend/.env` 未被 git 跟踪，启动后 provider 列表包含 nvidia。
- [x] 3.2 用 live curl 验证正确路径与模型 ID：`POST https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.1-dev` 返回 `artifacts[0].base64`；验证：解码出可打开的 PNG。若返回 403，记录为账号需开启 Public API Endpoints，不改代码路径。
- [x] 3.3 运行后端门禁：`cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest`；验证：全绿（本仓库需在 `backend/` 目录内直接执行 pyright）。

## 4. 场景映射

- [x] 4.1 按下方映射表核对 `provider-registry` delta 的每个场景都有命名测试；验证：`pytest` 输出包含表中全部测试名。

### Scenario → Test Mapping

| Scenario | Test |
| --- | --- |
| Genai request shape | `test_cloud_provider.py::test_nvidia_adapter_posts_genai_path_and_body` |
| Artifacts are decoded | `test_cloud_provider.py::test_nvidia_adapter_posts_genai_path_and_body` |
| Multiple candidates | `test_cloud_provider.py::test_nvidia_adapter_loops_for_multiple_candidates` |
| Step count follows the model | `test_cloud_provider.py::test_nvidia_adapter_uses_schnell_steps` |
| Unsupported task | `test_cloud_provider.py::test_nvidia_adapter_rejects_non_generate_tasks` |
| Upstream denies the request | `test_cloud_provider.py::test_nvidia_adapter_falls_back_on_denied_request` |
| Protocol omitted | `test_cloud_provider.py::test_provider_protocol_defaults_to_openai` |
