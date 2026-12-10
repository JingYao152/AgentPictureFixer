## 1. 掩码语义

- [x] 1.1 在 `backend/app/services/image_svc.py` 增加掩码读取辅助函数：按 alpha 通道取出选区并对齐到目标尺寸，同时提供“是否存在非零选区”的判断。验证：`cd backend && uv run pytest tests/test_image_svc.py -q`（新增 alpha 掩码与 RGB 掩码两类用例）。
- [x] 1.2 修改 `backend/app/providers/dashscope_adapter.py` 的 `inpaint`，改用 alpha 掩码合成，删除对 RGBA 掩码调用 `convert("L")` 的路径。验证：`cd backend && uv run pytest tests/test_dashscope_adapter.py -q`（新增“alpha 掩码只改选区内像素、空 alpha 保持原图”用例）。
- [x] 1.3 在 worker 调用重绘 provider 前校验选区：alpha 全零时抛 `SelectionEmptyError` 并映射为 `selection.empty`，不得调用 provider。验证：`cd backend && uv run pytest tests/test_selection.py tests/test_worker.py -q`（断言 provider 调用次数为 0）。

## 2. 文本选区

- [x] 2.1 让 `local_cv_adapter.segment` 在“只有 prompt、没有 points”时抛 `PromptUnsupportedError`，不再返回空掩码；保持点在先的 click 选区行为不变。验证：`cd backend && uv run pytest tests/test_local_cv_adapter.py tests/test_segmentation.py -q`。
- [x] 2.2 新增 VLM grounding 服务：输入源图与文本，输出并校验归一化 bbox（数值有限、顺序正确、面积非退化），解析失败返回 `None`。验证：`cd backend && uv run pytest tests/test_region_grounding.py -q`（新增合法框、越界框、空响应、非 JSON 响应用例）。
- [x] 2.3 改造 `select_region_by_prompt` 的执行链：先带 prompt 调分割 provider；收到 `PromptUnsupportedError` 后走 VLM bbox → SAM 正/负点，再生成掩码；grounding 失败映射 `selection.grounding_failed`，空掩码映射 `selection.empty`。验证：`cd backend && uv run pytest tests/test_selection.py tests/test_worker_e2e.py -q`。
- [x] 2.4 新增集成用例：mock VLM 返回固定 bbox、local SAM 返回非空点选掩码，下游 `erase_selection` 消费同一 mask。验证：`cd backend && E2E=1 uv run pytest -m e2e tests/e2e/test_mock_pipeline.py -q -s`（新用例打印 mask id 与下游 run id）。

## 3. 指令透传

- [x] 3.1 `EraseSelectionParams` 增加可选 `prompt: str | None`，并确认 OpenAPI/TS SDK 重新生成后包含该字段。验证：`cd backend && uv run pytest tests/test_tools.py -q && pnpm --dir frontend gen:api`。
- [x] 3.2 规划器指令与计划组装：用户描述目标时，`erase_selection.prompt` 必须包含该目标或移除意图；`replace_selection.prompt` 仍为必填。验证：`cd backend && uv run pytest tests/test_planner.py tests/test_plan_assembly.py tests/test_agent.py -q`（新增“去掉左侧绿衣女士”断言）。
- [x] 3.3 worker 的 `_run_inpaint` 使用步骤 prompt；缺省时使用中性 removal 指令，删除 `"seamless inpaint"` 默认值。验证：`cd backend && uv run pytest tests/test_worker_e2e.py tests/test_selection.py -q`。

## 4. 去背景可见性

- [x] 4.1 `_run_remove_background` 在调用 provider 前检查源层 locked（失败为 `layer.locked`），成功后在同一 revision 把源 base 层置为 `visible=false` 并添加抠图层。验证：`cd backend && uv run pytest tests/test_worker_e2e.py tests/test_sync_document_tools.py -q`（新增 locked base 与 visible 断言）。
- [x] 4.2 导出合成只渲染 `visible=true` 的图层；新增“隐藏 base + 可见抠图”导出用例，断言导出图不含原背景。验证：`cd backend && uv run pytest tests/test_export.py tests/test_export_fidelity.py -q`。
- [x] 4.3 端到端断言：对真实图片执行 `remove_background` 后，导出图与源图的平均像素差超过阈值，且文档保留隐藏的 base。验证：`cd backend && E2E=1 uv run pytest -m e2e tests/e2e/test_worker_e2e.py -q`（新增用例）。

## 5. 超时预算

- [x] 5.1 将 `erase_selection`、`replace_selection`、`inpaint` 的 deadline 调整到覆盖 `timeout × (max_retries + 1) + backoff + headroom`（budget DashScope 下为 420s）。验证：`cd backend && uv run pytest tests/test_config.py -q`（新增预算公式用例）。
- [x] 5.2 新增配置测试：每个异步工具的 deadline 必须小于 ARQ `job_timeout`，且对每个已配置 provider 满足重试预算。验证：`cd backend && uv run pytest tests/test_config.py tests/test_provider_profiles.py -q`。

## 6. OCR / 拆层保真

- [x] 6.1 OCR 文字层采样源文字颜色（按框内对比度选主色）并按 bbox 高度估算字号，保留框位置；字体无法识别时使用文档化 fallback。验证：`cd backend && uv run pytest tests/test_ocr_svc.py tests/test_worker_e2e.py -q`（新增金色标题断言）。
- [x] 6.2 拆层背景修复对主体掩码膨胀、对小图降采样 inpaint 后回采，并对接缝羽化；断言背景层在主体足迹内不存在近黑空洞。验证：`cd backend && uv run pytest tests/test_local_cv_adapter.py -q`（新增合成图断言）。
- [x] 6.3 更新文档说明 fallback 字体与本地背景修复的能力边界；验证：`rg -n "fallback font|背景修复|background repair" docs backend/README.md` 命中，并运行 `cd backend && uv run pytest tests/test_export_fidelity.py -q`。

## 7. 错误码与前端

- [x] 7.1 在 `ErrorCode` 增加 `SELECTION_EMPTY` 与 `SELECTION_GROUNDING_FAILED`，在 worker 映射异常并携带 `params`（tool、prompt）。验证：`cd backend && uv run pytest tests/test_error_codes.py tests/test_worker.py -q`（新增码覆盖与参数断言）。
- [x] 7.2 前端语言包增加两个错误码的 `zh-CN`/`en` 文案，提示“手动框选或改写描述”。验证：`cd frontend && pnpm test`（新增 i18n 文案用例）。
- [x] 7.3 计划卡展示失败步骤与本地化原因，刷新后仍可见。验证：`cd frontend && pnpm test -- PlanReviewCard` 与 `cd frontend && pnpm exec playwright test`（若本地栈可用）。

## 8. 验收

- [x] 8.1 新增 gated live 用例覆盖三条链路：文本去物（bbox→SAM→erase）、去背景可见性、OCR 文字层颜色/字号。验证：`cd backend && REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/e2e/test_live_edit_chain.py -q`。
- [x] 8.2 运行全套质量门禁。验证：`just verify`（或分别运行 `cd backend && uv run ruff check . && uv run pyright && uv run pytest`、`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`）。
- [x] 8.3 把真实链路结果（日期、命令、每条链路的 source、耗时、视觉结论）记录到 `docs/real-provider-testing.md`。验证：`git diff --check` 且文档包含命令、耗时与“文本去物/去背景/OCR”三行结果。
