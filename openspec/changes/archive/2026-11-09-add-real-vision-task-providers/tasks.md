## 1. 协议与配置

- [x] 1.1 在 `ProviderConfig.protocol` 增加 `"fal"`，新增 `FalAdapter` 骨架并让 `build_adapters` 按协议分派；验证：`cd backend && uv run pytest tests/test_cloud_provider.py -q` 通过，省略协议仍走 OpenAI 兼容路径。
- [x] 1.2 在 `adapters.py` 增加按任务默认模型常量，`task_models` 可逐任务覆盖；验证：配置单测断言六个任务的默认值与覆盖行为。
- [x] 1.3 非 loopback 且无凭据的 `fal` provider 被跳过；验证：路由单测断言不发送请求且不会抛 500。

## 2. 任务适配器

- [x] 2.1 实现 BiRefNet 去背景并归一化为源尺寸 RGBA PNG；验证：`httpx.MockTransport` 契约测试断言 URL、鉴权头、body 与输出尺寸 / 通道。
- [x] 2.2 实现 Grounded-SAM / SAM-2 分割，支持 points、prompt、两者组合；验证：契约测试断言 prompt 与 points 均被转发，mask 为源尺寸 8-bit alpha PNG。
- [x] 2.3 实现 LaMa / FLUX Fill 局部重绘；验证：契约测试断言 image、mask、prompt 字段与返回字节。
- [x] 2.4 实现 IC-Light 重打光；验证：契约测试断言 prompt 转发与返回字节。
- [x] 2.5 实现真实超分并校验输出尺寸 = 输入 × scale；验证：2x / 4x 契约测试。
- [x] 2.6 确认 `generate` 仍由 NVIDIA `nvidia-genai` 提供，不新增 fal 生图适配器；验证：`tests/test_nvidia_adapter_errors.py` 与真实生图 smoke 不受影响。
- [x] 2.7 实现 `decompose_layers` 组合：BiRefNet 主体 + inpaint 背景修复；验证：契约测试断言返回 `subject` / `background` 两份同尺寸图像，任一步失败时整体失败。

## 3. Provider 契约与兼容

- [x] 3.1 扩展 `segment(image_data, points, prompt=None)` 到 `BaseVisionProvider`、`CloudAPIProvider`、`MockVisionProvider`；验证：`uv run pytest tests/test_providers.py tests/test_worker.py -q` 全绿。
- [x] 3.2 不支持 prompt 的适配器在 prompt-only 请求上返回安全错误并触发路由降级；验证：单测断言下一个 provider 被调用。
- [x] 3.3 能力查询对每个任务报告真实 / mock；验证：`tests/test_provider_capabilities.py` 断言响应不含凭据且六任务状态正确。
- [x] 3.4 provenance 记录 `cloud:{name}/{model}`；验证：单测断言 `ToolRun.result_data` 与 SSE 事件不含密钥。

## 4. 测试与文档

- [x] 4.1 为六个非生图任务补齐 mocked-HTTP 契约测试；验证：默认 `cd backend && uv run pytest -q` 全部离线通过。
- [x] 4.2 增加 `REAL_PROVIDER_SMOKE=1` 门控的逐任务 live smoke，支持 `REAL_PROVIDER_TASKS` 白名单与每任务 1 次调用预算；验证：无凭据时 skip，有凭据时单任务通过。
- [x] 4.3 更新 `docs/testing/phase-a-report.md` 的 Phase B 能力矩阵与实测延迟 / 尺寸；验证：文档包含六个任务的真实 / mock 状态与默认模型。

## 5. 验证

- [x] 5.1 后端门禁：`cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`。
- [x] 5.2 前端门禁（无产品代码改动）：`cd frontend && npx @biomejs/biome check src && pnpm typecheck`。
- [x] 5.3 在下方映射表记录每个 spec scenario 对应的测试名。

## Scenario → Test Mapping

| Scenario | Test |
| --- | --- |
| Per-task model routing | `test_cloud_provider.py::test_fal_adapter_routes_by_task_model` |
| Per-task model override | `test_cloud_provider.py::test_task_model_override` |
| Missing credential | `test_cloud_provider.py::test_fal_adapter_skips_without_credential` |
| Upstream rejection | `test_cloud_provider.py::test_fal_adapter_error_mapping` |
| Task served by a real provider | `test_cloud_provider.py::test_real_task_provenance` |
| Capability report distinguishes real and mock | `test_provider_capabilities.py::test_capability_report_marks_mock_fallback` |
| Real mode without a real provider | `test_cloud_provider.py::test_real_mode_fails_without_task_provider` |
| Default model per task | `test_cloud_provider.py::test_default_task_models` |
| Prompt-guided mask | `test_cloud_provider.py::test_segment_forwards_prompt` |
| Points and prompt combined | `test_cloud_provider.py::test_segment_forwards_points_and_prompt` |
| Prompt unsupported | `test_cloud_provider.py::test_segment_prompt_falls_through` |
| Mask normalization | `test_cloud_provider.py::test_segment_normalizes_mask_to_source_size` |
| Subject and background are returned | `test_cloud_provider.py::test_decompose_returns_both_layers` |
| Background repair removes the subject | `test_cloud_provider.py::test_decompose_repairs_background` |
| Composition failure fails the task | `test_cloud_provider.py::test_decompose_failure_raises` |

## Verification Notes

- Live smoke gating verified without credentials: `REAL_PROVIDER_SMOKE=1 REAL_PROVIDER_TASKS=remove_background uv run pytest tests/test_real_provider_smoke.py -q -m live` → 7 skipped. The credentialed pass path requires a configured `FAL_KEY` and was not run in this environment.
- Backend gates: `ruff check` / `ruff format --check` / `pyright` / `pytest -q` → 258 passed, 1 xfailed.
- Frontend gates: `biome check src` / `pnpm typecheck` → clean (no frontend product changes).
