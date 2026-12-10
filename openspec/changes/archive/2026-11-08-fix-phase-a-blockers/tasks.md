## 1. 修复

- [x] 1.1 `worker.py` 的 `generate_image` 从 `input_params` 读取 `width` / `height`（默认 1024）并传入 `provider.run_task`；验证：新增单元测试断言 run_task 收到明确宽高。
- [x] 1.2 `MockVisionProvider` 的 inpaint / relight 按输入 band 数应用线性系数（1/3/4 band）；验证：RGBA 输入可完成两种操作并返回可解码 PNG。

## 2. 验证

- [x] 2.1 运行后端门禁：`ruff`、`ruff format`、`pyright`、`pytest`；验证：全绿。
- [x] 2.2 重启 worker 后重跑 `tests/e2e/test_mock_pipeline.py`；验证：8 个用例全绿。
- [x] 2.3 重跑 `tests/e2e/test_api_e2e.py` 与 `tests/e2e/test_worker_e2e.py`；验证：真实生成、SSE、选图、导出、计划与并发的预期结果成立或只保留已记录的 xfail。
- [x] 2.4 更新 `docs/testing/phase-a-report.md`：把 P0/P1 标记为已修复，并记录修复后的矩阵结果。
