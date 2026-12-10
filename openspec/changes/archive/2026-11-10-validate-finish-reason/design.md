## Context

`NvidiaGenAIAdapter.generate` 调用 `_decode_images`，后者从 `artifacts[].base64` 收集图片并解码。`finishReason` 字段被忽略，即使上游标记为 `CONTENT_FILTERED` 也会返回图片。现有测试已用本地 HTTP stub 复现该行为，并以 strict xfail 记录。

## Goals / Non-Goals

**Goals:**

- 非 `SUCCESS` 的 artifact 不得作为成功图片返回。
- 保持现有成功响应和缺失 `finishReason` 的兼容性。
- 用本地 stub 验证，不依赖真实 NVIDIA API。

**Non-Goals:**

- 不引入新的错误码或重试策略。
- 不改变 `_decode_images` 对其他 provider 的行为。
- 不检查其他 NVIDIA 字段（如 seed、timings）。

## Decisions

1. **在 `NvidiaGenAIAdapter.generate` 内校验，而不是改通用 `_decode_images`。**
   - `finishReason` 是 NVIDIA genai 的 artifact 字段，fal/OpenAI 响应没有该语义；放进通用解码器会让其他协议误判。
   - 校验在 `_request` 成功后、`_decode_images` 前执行，失败即抛错，不再读取图片。

2. **非 `SUCCESS` 一律视为不可用，使用非重试 `SERVICE_ERROR`。**
   - 内容过滤、安全拒绝等状态不会因重试而改变；重试只会浪费配额。
   - 缺失字段时保持兼容，继续解码；这与现有成功路径一致。

3. **只删除 xfail，不新增测试文件。**
   - 现有 `bad-reason` stub 已覆盖失败路径；成功路径由 `test_nvidia_adapter_posts_genai_path_and_body` 的 `SUCCESS` artifact 覆盖。

## Risks / Trade-offs

- [上游新增合法状态值] → 只有 `SUCCESS` 视为成功；未知状态按失败处理更安全，出现新语义时再扩展。
- [某些上游不返回 `finishReason`] → 保持兼容，继续解码；这类响应无法校验，但仍会经过图片解码失败检查。

## Migration Plan

无需迁移。合入后失败行为变为显式错误；成功响应不变。回滚只需移除校验调用。
