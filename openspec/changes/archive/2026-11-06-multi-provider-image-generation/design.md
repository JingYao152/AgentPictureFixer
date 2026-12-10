## Context

见 `proposal.md` 的 Why。实现前需注意的现状约束：

- `BaseVisionProvider` 的 6 个方法签名被 `worker.py` 与 `ToolSpec` 依赖，不能改。
- `generate_image_with_provenance` 是唯一返回来源的入口；其余 5 个方法当前直接委托 mock。
- `cloud_provider.py` 在方法内部读 `settings.openai_*`，实例属性对其无效。
- 现有 localhost 免密钥判断是为本地 Magpie 代理定的。
- 前端 `StudioEditorPage.tsx` 的 `onCompleted` 依赖 `source` 二值渲染。

## Goals / Non-Goals

**Goals:**
- 让多个 OpenAI 兼容端点可同时配置，按优先级降级。
- 生成结果能追溯到具体 provider/model。
- 保持 `BaseVisionProvider` 签名与三条回退原因文案不变。

**Non-Goals:**
- 异步提交 + 轮询型 API（DashScope、Replicate、Stability）。
- ComfyUI 自托管。
- 按能力（抠图 / 重绘 / 超分）绑定不同 provider —— 本期这 5 个方法仍走 mock。
- 单 provider 内的重试、退避或熔断。

## Decisions

### 适配器协议独立于 `BaseVisionProvider`

新增一个窄协议，只描述「文生图」这一件事：

```python
class ImageGenAdapter(Protocol):
    name: str
    model: str
    async def generate(self, prompt: str, width: int, height: int, count: int) -> list[bytes]: ...
```

`CloudAPIProvider` 实现 `BaseVisionProvider`，内部持有 `list[ImageGenAdapter]`。这样上层签名零改动，后续接 B/C 档时只是新增一个 `ImageGenAdapter` 实现。

替代方案：直接给 `BaseVisionProvider` 增加 provider 概念 —— 会破坏 worker 与工具契约，否决。

### 适配器构造时接收配置，不读全局 settings

`OpenAICompatibleAdapter(name, base_url, api_key, model)`。这直接消除「调用时才读 settings，实例赋值无效」的坑。HTTP 客户端复用 `httpx.AsyncClient`，单次请求超时 60s（与现状一致）。

### 配置形态：单个 JSON 环境变量

`config.py` 增加：

```python
class ProviderConfig(BaseModel):
    name: str
    base_url: str
    api_key: str | None = None
    model: str
    priority: int = 100

cloud_providers: list[ProviderConfig] = []
```

以 `CLOUD_PROVIDERS='[{"name":"siliconflow",...}]'` 注入。替代方案是每个 provider 一组前缀环境变量 —— 需要额外解析与命名约定，信息量相同却更啰嗦，否决。

**兼容**：`openai_*` 三项若可用（有 key，或 base_url 是 loopback），自动合成一个 `priority=1000` 的 `magpie` 配置追加到末尾。用户不配置 `cloud_providers` 时行为与现状完全一致。

### 降级顺序与跳过规则

按 `priority` 升序，同优先级保持配置顺序。单个 provider 跳过条件：

1. 非 loopback 且无 `api_key` → 跳过（不发请求）。
2. loopback → 允许无 key（保留本地代理场景）。

所有 provider 失败后生成 mock 结果，`source="mock"`。

### 来源格式

- 云端：`cloud:<provider>/<model>`，例如 `cloud:siliconflow/black-forest-labs/FLUX.1-dev`。
- mock：保持 `"mock"` 不变。

前端只改判断与前缀展示，`"mock"` 分支原样保留。

### 回退原因取最后一次失败

每个适配器失败时返回一个映射到固定文案的分类：未配置凭据 → `Cloud credentials are not configured`；网络/超时 → `Cloud generation request failed`；返回非 200 或空图 → `Cloud service returned an error or no images`。最终 `fallback_reason` 用最后一个实际尝试的 provider 的分类。理由：多 provider 下逐条拼接会让前端文案膨胀，且旧文案是已承诺的契约。

## Risks / Trade-offs

- **凭据可能被写进日志或回退原因** → 适配器只在请求头使用 key，`logger.warning` 只记录 provider 名与状态码；回退原因不含任何请求细节。
- **优先级配置错误导致慢上游拖长请求** → 每个 provider 60s 超时；保守配置下最坏耗时 = provider 数 × 60s。暂不加全局预算，配置项少时可控。
- **不同兼容端点对 `response_format` / `size` 支持不一** → 只依赖 OpenAI 最小公共子集；某个端点拒绝时该 provider 失败并降级，不影响其他。
- **`cloud_providers` 用 JSON 字符串注入，易写错** → 启动时 Pydantic 校验失败即报错，不静默忽略。

## Migration Plan

1. 部署代码，`cloud_providers` 默认空 → 行为不变（自动合成的 `magpie` 项兜底）。
2. 在 `.env` 增加 `CLOUD_PROVIDERS`，把 SiliconFlow 设为 priority 10，其余按需。
3. 前端发布后 `"cloud"` 前缀判断生效；旧数据里历史 `source` 值仍在 DB，展示时前缀不匹配则按「已生成」通用文案处理。
4. 回滚：清空 `CLOUD_PROVIDERS` 即回到单端点行为。
