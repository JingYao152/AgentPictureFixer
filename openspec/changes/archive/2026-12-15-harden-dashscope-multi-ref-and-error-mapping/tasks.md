# Tasks: Harden DashScope Multi-Reference Dimension Alignment & Error Mapping

- [x] 1.1 Create OpenSpec change `openspec/changes/harden-dashscope-multi-ref-and-error-mapping` (`proposal.md`, `design.md`, `tasks.md`, `specs/provider-registry/spec.md`)
- [x] 1.2 Harden `DashScopeAdapter` (`backend/app/providers/dashscope_adapter.py`) for `generate()` output dimension alignment, non-empty `code` / `Throttling*` rate-limit classification across `_request`, `submit_async`, and `poll_async`, and `_download()` transient retryability
- [x] 1.3 Add unit test coverage in `backend/tests/test_dashscope_adapter.py`
- [x] 1.4 Add live multi-reference and 4-step Worker complex edit-chain stress tests in `backend/tests/e2e/test_live_qwen_complex_chains.py`
- [x] 1.5 Verify `ruff`, `pyright`, full offline `pytest`, `REAL_PROVIDER_SMOKE=1` live suites (`test_live_qwen_complex_chains.py` + `test_live_generation.py`), independent read-only review (`ZERO_P0_P1`), and 5-job CI parity checks
