## 1. 适配器与配置

- [x] 1.1 新增 `ImageGenAdapter` 协议与 `OpenAICompatibleAdapter`（构造接收 `name/base_url/api_key/model`，超时 60s，支持 `b64_json` 与 `url` 两种响应），在 `backend/tests/` 加单测覆盖两种响应形状与失败分类。
- [x] 1.2 在 `config.py` 增加 `ProviderConfig` 与 `cloud_providers: list[ProviderConfig] = []`，并实现 `openai_*` → 合成 `magpie` 兜底项的兼容逻辑；用单测验证「未配置 `cloud_providers` 时仍能得到一个 magpie 项」。
- [x] 1.3 补充配置校验测试：非法 `CLOUD_PROVIDERS` JSON 在启动时抛错而非静默忽略。

## 2. 调度器

- [x] 2.1 把 `CloudAPIProvider` 改为按 `priority` 顺序调用适配器的调度器，实现跳过规则（无凭据 + 非 loopback 跳过，loopback 允许无 key），运行 `cd backend && uv run pytest tests/test_cloud_provider.py`。
- [x] 2.2 实现来源格式 `cloud:<provider>/<model>` 与 `mock`，以及「回退原因取最后一次失败分类」逻辑；测试覆盖首provider成功、中途降级、全部失败三种路径。
- [x] 2.3 加凭据泄漏回归测试：断言三条回退原因与日志输出均不含 API key 值。

## 3. 前端衔接

- [x] 3.1 将 `StudioEditorPage.tsx` 的来源判断改为前缀匹配并在云端结果中展示 provider/model，运行 `cd frontend && pnpm tsc --noEmit`。
- [x] 3.2 为来源渲染分支补前端测试（cloud 前缀、mock、历史二值 `"cloud"` 三种输入），运行 `cd frontend && pnpm test`。

## 4. 集成验证

- [x] 4.1 运行 `just check`、`just test-backend`、`cd frontend && pnpm test`，修复本次变更引入的失败。
- [x] 4.2 配置两个 provider（第一个指向不可用端点）跑一次真实生成，确认降级到第二个并返回 `cloud:<name>/<model>`；同时确认全部不可用时落到 mock 且提示文案不变。
