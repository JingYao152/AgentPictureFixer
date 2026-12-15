# provider-registry Delta Specification

## ADDED Requirements

### Requirement: Remote pure-CPU inpaint and relight fallback via `remote-sam`
When `SAM_REMOTE_URL` is configured (and not overridden by an explicit `cloud_providers` entry named `remote-sam`), the auto-registered `remote-sam` provider (`priority=15`, `protocol="openai"`) SHALL declare `inpaint` and `relight` in addition to `segment`, `remove_background`, and `upscale`. Because `remote-sam` has `priority=15`, cloud providers such as DashScope (`priority=5`) and FAL (`priority=10`) MUST remain primary for `inpaint` and `relight` when configured and healthy, while `remote-sam` MUST serve as the automatic zero-cost real fallback when higher-priority providers are unconfigured, rate-limited, expired, or failing. The remote microservice SHALL expose OpenAI-compatible `POST /images/edits` (pure-CPU OpenCV Telea inpainting with dilated mask and feathered seam blending) and `POST /images/relight` (pure-CPU prompt-guided directional and color-temperature relighting returning exact input dimensions), consuming `0 MiB` GPU VRAM.

#### Scenario: DashScope remains primary when online while remote-sam stands by as fallback
- **WHEN** `PROVIDER_PROFILE=budget`, `DASHSCOPE_API_KEY` is configured, and `SAM_REMOTE_URL` is set without local `--extra cv`
- **THEN** `GET /api/providers/capabilities` MUST list `["dashscope", "remote-sam"]` for both `inpaint` and `relight` (`resolves_to_mock: false`)
- **AND** `inpaint` and `relight` MUST attempt `dashscope` first and automatically fail over to `remote-sam` (never mock) if `dashscope` returns an error or rate limit.

#### Scenario: Mac lite mode keeps 8/8 real tasks without DashScope or local CV
- **WHEN** `DASHSCOPE_API_KEY` is unset (or expired), local `--extra cv` is unavailable, `SAM_REMOTE_URL` is configured, and an explicit provider (such as NVIDIA NIM) serves `generate` and `ocr`
- **THEN** `GET /api/providers/capabilities` MUST report `resolves_to_mock: false` for all 8 visual tasks (`generate`, `remove_background`, `segment`, `decompose_layers`, `ocr`, `inpaint`, `relight`, `upscale`)
- **AND** `decompose_layers` MUST execute via composite routing (`remote-sam` cutout + `remote-sam` inpaint) without falling back to mock.

#### Scenario: Remote service handles `/images/edits` and `/images/relight` on pure CPU
- **WHEN** `POST /images/edits` receives a valid `image`, `mask` (white-RGB alpha or grayscale), and `prompt`, or `POST /images/relight` receives a valid `image` and lighting `prompt`
- **THEN** the service MUST return HTTP 200 with a base64-encoded PNG in `{"image": ...}` matching the input `(width, height)` and alpha presence without allocating GPU VRAM.
