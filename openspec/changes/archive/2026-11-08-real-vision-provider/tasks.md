## 1. Provider contract and configuration

- [x] 1.1 Add `VisionTask` and `VisionAdapter` with declared `supported_tasks`; verify `cd backend && uv run pyright` passes and a unit test asserts every task maps to a protocol method.
- [x] 1.2 Extend `ProviderConfig` with `tasks`, per-task timeout, retry, and cost fields; verify config tests cover defaults and legacy `openai_*` mapping to `generate`.
- [x] 1.3 Build the task-aware registry and router; verify unit tests for priority order, task filtering, credential skipping, and mock fallback.

## 2. Real task adapters

- [x] 2.1 Move the existing generation adapter behind the new protocol; verify existing generation and provenance tests pass.
- [x] 2.2 Implement the `remove_background` adapter; verify a mocked-HTTP contract test and an env-gated real smoke test.
- [x] 2.3 Implement the `segment` adapter; verify mask normalization to 8-bit alpha PNG at source resolution.
- [x] 2.4 Implement the `decompose_layers` adapter; verify subject and background outputs are both returned.
- [x] 2.5 Implement the `inpaint` adapter; verify mask and prompt are forwarded and the result is encoded image bytes.
- [x] 2.6 Implement the `relight` adapter; verify the prompt is forwarded and the result is encoded image bytes.
- [x] 2.7 Implement the `upscale` adapter; verify the requested scale factor and output dimensions.

## 3. Worker integration

- [x] 3.1 Route worker task dispatch through the task router; verify `test_worker.py` covers every tool name and records provider provenance.
- [x] 3.2 Map provider progress, timeout, and errors to `ToolRun` status and SSE events; verify timeout and failure tests.
- [x] 3.3 Record estimated cost and fallback reason in `ToolRun.result_data`; verify serialization and redaction tests.
- [x] 3.4 Add `VISION_PROVIDER_MODE` (`mock` / `real` / `hybrid`) and strict mode; verify behavior tests for each mode.

## 4. Capability API

- [x] 4.1 Add `GET /api/providers/capabilities`; verify OpenAPI generation and a credential-free response test.
- [x] 4.2 Regenerate the frontend SDK with `cd frontend && pnpm gen:api`; verify `pnpm typecheck` passes.

## 5. Verification

- [x] 5.1 Run backend gates: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`.
- [x] 5.2 Run frontend gates: `cd frontend && npx @biomejs/biome check src && pnpm typecheck`.
- [x] 5.3 Verify each provider-registry and async-pipeline-and-provider scenario has a named test, and record the mapping in this file.

## Scenario → Test Mapping

### provider-registry

| Scenario | Test |
| --- | --- |
| Primary provider succeeds | `test_cloud_provider.py::test_task_priority_order_and_fallback` |
| Primary provider fails | `test_cloud_provider.py::test_task_priority_order_and_fallback`, `test_priority_order_and_degrades_on_failure` |
| Provider does not declare the task | `test_cloud_provider.py::test_task_routing_skips_providers_without_the_task` |
| All providers fail | `test_cloud_provider.py::test_all_providers_fail_uses_mock_with_reason` |
| Provider not configured | `test_cloud_provider.py::test_build_adapters_skips_credentialless_and_empty_providers` |
| Provider without credentials on a non-local endpoint | `test_cloud_provider.py::test_adapter_skips_remote_without_credentials`, `test_build_adapters_skips_credentialless_and_empty_providers` |
| Local endpoint without credentials | `test_cloud_provider.py::test_local_magpie_without_api_key` |
| Task omitted from provider declaration | `test_cloud_provider.py::test_task_routing_skips_providers_without_the_task` |
| Capability report | `test_provider_capabilities.py::test_capability_report_is_credential_free` |
| Credential-free report | `test_provider_capabilities.py::test_capability_report_is_credential_free`, `test_cloud_provider.py::test_capabilities_are_credential_free` |

### async-pipeline-and-provider

| Scenario | Test |
| --- | --- |
| Mock text-to-image synthesis | `test_providers.py::test_mock_provider_generate_image` |
| Mock background removal with alpha cutout | `test_providers.py::test_mock_provider_remove_background` |
| Declared operation executes against a real upstream | `test_cloud_provider.py::test_remove_background_adapter_posts_image_and_decodes_result`, `test_segment_adapter_normalizes_mask_to_alpha_png`, `test_decompose_adapter_returns_both_layers`, `test_inpaint_adapter_forwards_mask_and_prompt`, `test_relight_adapter_forwards_prompt`, `test_upscale_adapter_enforces_requested_dimensions` |
| Mock is an explicit fallback | `test_cloud_provider.py::test_all_providers_fail_uses_mock_with_reason` |
| Provider provenance is recorded | `test_worker.py::test_execute_tool_job_records_provider_provenance`, `test_cloud_provider.py::test_cost_and_provenance_are_recorded` |
| Upstream timeout | `test_cloud_provider.py::test_timeout_raises_timeout_error_in_real_mode`, `test_worker.py::test_execute_tool_job_timeout_records_timeout_code` |
| No silent mock success | `test_cloud_provider.py::test_real_mode_fails_instead_of_mock`, `test_strict_mode_disables_mock_fallback` |
| Progress reflects upstream stages | `test_worker.py::test_execute_tool_job_success` (monotonic progress assertions) |
