## 1. 实现

- [x] 1.1 在 `NvidiaGenAIAdapter` 增加 `_validate_finish_reason(payload)`，并在 `generate` 调用 `_decode_images` 前执行；验证：`backend/tests/test_nvidia_adapter_errors.py::test_nvidia_adapter_rejects_failed_finish_reason` 通过。
- [x] 1.2 删除该用例的 `xfail(strict=True)` 标记，保留 `SERVICE_ERROR` 与 `retryable is False` 断言；验证：`cd backend && uv run pytest tests/test_nvidia_adapter_errors.py -q` 全绿。
- [x] 1.3 更新 `docs/testing/phase-a-report.md` 的已知缺陷 #4 为已修复，并记录本地 stub 验证；验证：文档不再把该缺陷列为未修复。

## 2. 验收

- [x] 2.1 后端门禁：`cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`；验证：全部通过。
