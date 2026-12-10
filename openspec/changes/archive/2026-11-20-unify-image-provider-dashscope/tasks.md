## 1. DashScope 适配器

- [x] 1.1 把 `_edit` 的请求构造、状态码映射、`output.choices` 解析与结果下载抽成公共方法，新增 `generate(prompt, width, height, count)`：content 只含 `{"text": prompt}`，`parameters` 带 `{w}*{h}` size、`n=count`、`watermark=false`，解析每个 choice 并返回全部图片字节；验证：`cd backend && uv run pytest tests/test_dashscope_adapter.py -q` 新增用例覆盖「请求不含 image」「多候选全部解析」「错误分类」。
- [x] 1.2 删除 prompt 式 `upscale` 与 `_UPSCALE_PROMPT`，改为抛出安全的 `AdapterError` 占位（保持方法存在，供旧自定义配置路由回退）；验证：更新 `test_dashscope_adapter.py` 中的 upscale 用例为「声明该任务时安全失败且不发出请求」并通过。

## 2. 本地 upscale

- [x] 2.1 在 `LocalCVAdapter` 中用 pyvips 实现 `upscale`：`new_from_buffer` → 按 `scale_x=target_w/width`、`scale_y=target_h/height` 重采样 → `pngsave_buffer`，在线程池中执行，保留 alpha 与位深；验证：新增单测对小尺寸 8-bit RGBA 与 16-bit 源图各放大 2×，断言输出尺寸、alpha 通道与位深不变。
- [x] 2.2 确认 `local_cv_available()` 与 `build_adapters()` 行为不变（upscale 不新增依赖检查）；验证：`uv run pytest tests/test_provider_profiles.py tests/test_cloud_provider.py -q` 通过。

## 3. 配置与路由

- [x] 3.1 在 `Settings` 新增 `dashscope_generate_model: str = "qwen-image-2.0"`；budget profile 中 DashScope `tasks=[GENERATE, INPAINT]`、`task_models={GENERATE: dashscope_generate_model}`，local-cv `tasks` 增加 `UPSCALE`；验证：更新 `test_budget_profile_adds_local_cv_and_dashscope` 断言并在 `tests/test_provider_profiles.py` 通过。
- [x] 3.2 更新能力报告测试：budget 档下 `generate`/`inpaint` 列出 `dashscope`，`upscale` 列出 `local-cv`（本地依赖可用时），且响应不含 key；验证：`uv run pytest tests/test_provider_capabilities.py -q` 通过。

## 4. 文档

- [x] 4.1 更新 `backend/.env.example` 的 profile 注释与 `DASHSCOPE_GENERATE_MODEL`，更新 `docs/provider-profiles.md` 的任务矩阵与 budget 配置步骤（生图改为 DashScope，upscale 改为本地重采样）；验证：矩阵与 `Settings._profile_providers()` 的 tasks 集合逐项一致。

## 5. 全量验证

- [x] 5.1 运行 `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest`，全部通过。
- [x] 5.2 若本机有 `DASHSCOPE_API_KEY`，运行真实 provider smoke（`uv run pytest tests/test_real_provider_smoke.py -q` 或等价手动调用），确认一次文生图返回图片并记录使用的模型 ID；无 key 时跳过并在交付说明中注明。（已跳过：本机 `.env` 与 shell 均无 `DASHSCOPE_API_KEY`）
