## 1. 测试基建与门控

- [x] 1.1 在 `backend/pytest.ini` 或 `pyproject.toml` 注册 `live`、`e2e` marker，并让默认 `uv run pytest` 跳过两类用例；验证：默认套件数量与当前 227 passed 基线一致。
- [x] 1.2 为 live/E2E 增加前置检查 helper：`/api/health`、Redis ping、worker 队列可用；不满足时 `skip` 并打印启动命令；验证：关停 worker 后用例被跳过而非失败。
- [x] 1.3 拆分 `backend/tests/test_real_provider_smoke.py`：`generate` 用例如实在当前配置下通过；非生图用例如无真实 provider 则 skip，并写明缺失任务；验证：`REAL_PROVIDER_SMOKE=1 uv run pytest tests/test_real_provider_smoke.py -q` 全绿。
- [x] 1.4 增加 E2E 测试数据工厂：唯一邮箱用户、唯一会话标题、清理函数；验证：用例结束删除用户并级联清理 session/asset/tool_run。
- [x] 1.5 增加 live 调用预算常量与断言：默认每轮最多 6 次生成、`count<=2`；`count=4` 等重调用用例显式 opt-in；验证：默认 live 套件调用次数不超过预算。
- [x] 1.6 在 `Justfile` 增加 `test-live`、`test-e2e`、`test-frontend-e2e` 入口；验证：三个命令可执行并正确透传环境变量。

## 2. 真实生图（live）

- [x] 2.1 `generate` 方图矩阵：512²、768²、1024² 各 1 张；验证：返回 PNG，`inspect_image_bytes` 尺寸精确匹配。
- [x] 2.2 `count=2`：断言两次上游调用/两张不同图片；验证：字节不同、记录总耗时。
- [x] 2.3 opt-in `count=4`：验证：返回 4 张、总耗时低于 worker `job_timeout=300s`，记录余量。
- [x] 2.4 opt-in 非方图 1024×768：验证：成功则尺寸精确；上游拒绝时断言错误被映射为安全 fallback reason。
- [ ] 2.5 opt-in `flux.1-schnell`：验证：真实请求成功，记录与 `flux.1-dev` 的延迟差异（步数 4 已由单测覆盖）。
- [x] 2.6 错误映射（本地 HTTP stub，不依赖真实上游）：403、404、429、超时、`finishReason != SUCCESS`、空 base64；验证：分别得到非重试/可重试/`SERVICE_ERROR` 的预期映射。
- [x] 2.7 Prompt 边界：API 空串 422；1000 字符与中文 prompt 各 live 1 次；验证：前者稳定拒绝，后两者成功或记录上游可读原因。

## 3. API / 会话 E2E

- [x] 3.1 认证 fixture：`send-code` 取 debug OTP → `register`，保存 Cookie；验证：`/api/auth/me` 返回同一用户。
- [x] 3.2 创建 16:9 会话（1920×1080）；验证：返回文档宽高与会话 id。
- [x] 3.3 `POST /generate` count=2；验证：202、`tool_run_id == job_id`、轮询至 succeeded。
- [x] 3.4 SSE 订阅：验证：收到 40 → 75 → 100 与 `step_completed`，事件会话 id 不串。
- [x] 3.5 候选资产下载：验证：`/sessions/{id}/assets/{asset_id}` 返回可解码 PNG。
- [x] 3.6 宽高比回归：请求 16:9，期望候选为对应宽高；`xfail(strict=True)` 已随 `fix-editor-ux-gaps` 修复移除；验证：候选比例符合 16:9。
- [x] 3.7 选图：验证：新 Revision 创建，画布尺寸等于资产尺寸，base layer 正确。
- [x] 3.8 导出：PNG/JPEG/WebP、scale 1/2；验证：MIME、扩展名、尺寸符合。
- [x] 3.9 批量导出：asset_ids 与 revision_numbers 各一组；验证：ZIP 可打开且条目数正确。
- [x] 3.10 鉴权：无 Cookie、他人会话、非法 UUID；验证：401 / 404 / 422 且错误信封稳定。
- [x] 3.11 删除会话；验证：再查 404，关联资产/Revision/ToolRun 被清理。

## 4. Worker / 计划 / SSE

- [x] 4.1 作业状态机：queued → running → succeeded；验证：`started_at`/`finished_at` 落库，进度单调。
- [x] 4.2 strict 模式失败：用本地 403 stub 启动独立 worker 进程（`VISION_PROVIDER_STRICT=true`）；验证：ToolRun failed + error 事件，不落 Mock。
- [x] 4.3 计划流程："去背景 -> 水平翻转"；先选一张候选建立 base revision；验证：`plan_updated`、两步完成、Mock 去背景 + 同步翻转各产生正确 Revision。
- [x] 4.4 计划取消：运行中取消；验证：状态 cancelled，后续步骤不再派发。
- [x] 4.5 并发隔离：两个会话同时 count=1 生成；验证：SSE 不串、无死锁、各自候选数正确。
- [x] 4.6 SSE 鉴权：无 Cookie 或他人会话订阅；验证：拒绝，不泄漏事件。

## 5. Mock 管线验收（不对图像质量断言）

- [x] 5.1 `remove_background`：验证：ToolRun succeeded、`result_data.source == "mock"`、新增 subject 图层。
- [x] 5.2 `decompose_layers`：验证：subject + background 两层、Revision 递增。
- [x] 5.3 `erase_selection` / `replace_selection`：先上传 mask；验证：新 Revision、base 图层更新。
- [x] 5.4 `replace_background` / `relight`：验证：新 Revision、图层结构正确。
- [x] 5.5 `outpaint_and_upscale`：验证：画布尺寸按 scale 放大，输出资产可解码。
- [x] 5.6 `segment-point`：验证：当前返回 503 `SEGMENT_PROVIDER_UNAVAILABLE`，错误信封可读。
- [x] 5.7 `GET /providers/capabilities`：验证：generate 真实、其余 6 个 `resolves_to_mock=true`，响应无凭据。
- [x] 5.8 基线准备检查：确认所有 Mock 任务用例先建立 base revision，避免 `_get_base_image_bytes` 回退触发真实生成；验证：Mock 用例 live 调用计数为 0。

## 6. 浏览器 E2E（Playwright）

- [x] 6.1 新增 `frontend/playwright.config.ts` 与冒烟目录，前置检查 5173/8000/Redis/worker；验证：服务缺失时 skip 并提示启动命令。
- [x] 6.2 认证流程：注册/登录/登出/路由守卫；验证：未登录跳 `/login`，登录后进 workspace。
- [x] 6.3 Workspace 创建：prompt + count=2；验证：跳转编辑器并出现生成进度。
- [x] 6.4 候选抽屉：等待 2 张候选、选图；验证：画布渲染、无白屏。
- [x] 6.5 SSE 进度岛：验证：状态从生成中到完成；刷新页面后仍能恢复当前会话。
- [x] 6.6 画布同步操作：裁剪/翻转/旋转/移动/透明度/撤销重做；验证：无控制台异常，状态可见变化。
- [x] 6.7 导出：打开 ExportModal，下载 PNG；验证：文件可解码，尺寸符合。
- [x] 6.8 浏览器审计：收集 console error 与失败请求；验证：除已知 segment 503 外无未预期错误。

## 7. 报告与收尾

- [x] 7.1 生成测试矩阵报告：用例、环境、真实/Mock、结果、耗时、调用次数；验证：报告文件落盘且可读。
- [x] 7.2 记录已知缺陷：`segment-point` 503、`extract_object_to_layer`/`select_region_by_prompt` 静默成功、前端缺少异步工具直接入口（`aspect_ratio` 已随 `fix-editor-ux-gaps` 修复）；验证：每条含复现步骤与期望行为。
- [x] 7.3 运行全量门禁：后端 `ruff`、`ruff format`、`pyright`、`pytest`；前端 `biome`、`typecheck`、`vitest`；验证：全绿，默认套件不访问外网。
- [x] 7.4 清理测试数据与临时图片；验证：本地库无测试用户残留，仓库无生成图片。
- [x] 7.5 Phase B 触发条件写入报告：每接入一个真实 provider，补该任务的真实质量验收并更新 capability 矩阵；验证：报告明确列出 6 个任务的待补测项。

> **2026-11-26 收口审计记录**
>
> - 生成矩阵改为按 provider priority 选择当前可用适配器（`tests/e2e/test_live_generation.py::_adapter`），NVIDIA 512×512 安全拒绝与 `flux.1-schnell` 用例仍显式使用 NVIDIA 适配器。原因：NVIDIA genai 上游现对 512/768/1024 均返回 422，而 budget profile 下 DashScope（`qwen-image-2.0`）优先级最高且可用。
> - 实测：`LIVE_HEAVY=1 PROVIDER_PROFILE=budget REAL_PROVIDER_SMOKE=1 uv run pytest tests/e2e/test_live_generation.py -m live -k "not schnell"` → 7 passed（768/1024 精确尺寸、count=2/4、1024×768 非方图、长 prompt 与中文 prompt 均通过）。
> - 2.5 条件跳过：`flux.1-schnell` 为 NVIDIA 专用模型；上游 422 期间无法执行真实请求。步数 4 逻辑已由 `tests/test_cloud_provider.py::test_nvidia_adapter_uses_schnell_steps` 覆盖，待 NVIDIA 端点恢复后以 `LIVE_HEAVY=1` 补跑。
> - 7.4 清理结果：删除 33 个 `@example.test` 用户及其 36 个会话，移除 1346 个无 DB 记录的 storage 孤儿目录；清理后 `storage/` 仅剩 1 个真实用户目录（728K），工作区无生成图片。
