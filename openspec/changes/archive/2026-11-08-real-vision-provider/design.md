## Context

See `proposal.md` for motivation. Current constraints:

- `BaseVisionProvider` already defines seven async operations, and the worker, plan engine, SSE progress, and revision commit paths all depend on that interface.
- `CloudAPIProvider` only routes `generate_image` through `ImageGenAdapter`; every other method delegates to `MockVisionProvider`.
- `ProviderConfig` currently carries `name`, `base_url`, `model`, `api_key`, and `priority` — no task capability.
- The worker dispatches by `tool_name` and expects provider methods to return raw image bytes.

## Goals / Non-Goals

**Goals:**

- Real upstream execution for every declared visual task with task-level routing and fallback.
- Preserve the existing worker, plan, SSE, and revision contracts.
- Keep `MockVisionProvider` as an explicit development mode and final safety net.
- Make provider provenance and fallback reasons observable without leaking credentials.

**Non-Goals:**

- Model training, fine-tuning, or GPU cluster orchestration.
- A billing or credit-purchase UI; only cost metadata is recorded.
- Replacing the ARQ queue or the plan engine.

## Decisions

### 1. Task-oriented adapter protocol

Introduce a `VisionTask` enum (`generate`, `remove_background`, `segment`, `decompose_layers`, `inpaint`, `relight`, `upscale`) and a `VisionAdapter` protocol with `supported_tasks` plus per-task methods. A provider declares its tasks; the router never infers capability from the class name.

- **Alternative:** one adapter class per task. Rejected: too many objects and duplicated HTTP plumbing.
- **Alternative:** keep a single provider class with `if tool_name == ...`. Rejected: it hides capability and is exactly the current failure mode.

### 2. Task-aware registry and routing

`ProviderConfig` gains `tasks: list[VisionTask]`. The registry builds a `task -> [providers sorted by priority]` map at startup and filters out providers without credentials on non-loopback endpoints. Legacy `openai_*` config defaults to `tasks: ["generate"]` so existing deployments keep working.

Routing is per task: try each declaring provider in priority order, then the mock provider when allowed. A provider that does not declare a task is never called for it.

### 3. Upstream integration strategy

Use hosted task APIs (Replicate / fal.ai or an equivalent OpenAI-compatible endpoint) for the first implementation, behind the same adapter protocol. Self-hosted GPU endpoints can be added later as another adapter without touching the worker.

- **Alternative:** self-host all models now. Rejected: GPU operations and cold-start latency are out of scope for this change.
- **Alternative:** direct vendor SDKs per task. Rejected: lock-in and inconsistent error handling.

### 4. Result normalization

Every task returns encoded image bytes plus optional metadata. Masks are normalized to 8-bit alpha PNG at the source layer resolution. The worker continues to save bytes through `StorageService` and commit revisions unchanged.

### 5. Timeout, retry, and cost

Each task gets a configured timeout shorter than the ARQ job timeout, a bounded retry count for transient failures only, and a cost estimate recorded in `ToolRun.result_data`. No database migration in this change; persistent billing can consume the metadata later.

### 6. Capability discovery

Add a read-only `GET /api/providers/capabilities` returning, per task, the ordered provider names and whether the task currently resolves to mock. It never returns keys or credential-bearing URLs.

## Risks / Trade-offs

- **Provider API drift** → adapter contract tests plus the mock provider keep the worker path testable.
- **Long-running tasks exceed ARQ limits** → per-task timeout, progress heartbeats, and explicit timeout error codes.
- **Cost runaway** → per-task cost ceiling in config; record estimated cost on every run; quota enforcement is a follow-up.
- **Mask format differences across providers** → normalize to alpha PNG before persistence.
- **Silent mock fallback hides misconfiguration** → capability endpoint and provenance fields make fallback visible; add a strict mode that fails instead of falling back.

## Migration Plan

1. Add new config fields with defaults; legacy configs map to `generate` only.
2. Introduce `VISION_PROVIDER_MODE` (`mock`, `real`, `hybrid`) with `hybrid` as the default.
3. Deploy adapters and capability endpoint; verify with one task at a time.
4. Rollback by setting `VISION_PROVIDER_MODE=mock`.

## Open Questions

- Which hosted vendor is the default for each task? This is a config choice and does not change the adapter contract.
- Should cost ceilings be per user or per session? Deferred to the billing follow-up.
