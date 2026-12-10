# Real provider testing

How to run the studio against real models, which credentials each task needs,
and the recorded results. Secrets live only in `backend/.env`; this document
uses placeholders.

## Current setup (2026-11-20)

| Task | Provider | Credential |
| --- | --- | --- |
| `generate` | DashScope Token Plan `qwen-image-3.0-pro` | `DASHSCOPE_API_KEY` (`sk-sp-...`) |
| `inpaint` | DashScope Token Plan `qwen-image-3.0-pro` | same key |
| `remove_background` | local rembg u2net | none |
| `segment` | local rembg SAM ONNX | none |
| `ocr` | local RapidOCR | none |
| `decompose_layers` | local rembg + OpenCV | none |
| `relight` | local Pillow color adjustment | none |
| `upscale` | local pyvips resampling | none |
| planner / VLM / verify | local Magpie proxy | none (`OPENAI_API_KEY` defaults to `local`) |

NVIDIA remains in `CLOUD_PROVIDERS` as a generation fallback but is no longer
the primary path. fal is not configured; the seven non-generation tasks run on
local CV until a fal key is added for the performance profile.

## Environment

```bash
PROVIDER_PROFILE=budget
DASHSCOPE_API_KEY=<your sk-sp key>
DASHSCOPE_BASE_URL=https://token-plan.cn-beijing.maas.aliyuncs.com
DASHSCOPE_GENERATE_MODEL=qwen-image-3.0-pro
DASHSCOPE_EDIT_MODEL=qwen-image-3.0-pro

OPENAI_BASE_URL=http://127.0.0.1:3425/v1
OPENAI_API_KEY=local
PLANNER_MODEL=antigravity/gemini-3.8-flash
```

Only the Token Plan key and its dedicated base URL draw down plan credits. A
regular `sk-` key pointed at this URL (or an `sk-sp-` key pointed at the regular
DashScope URL) bills pay-as-you-go instead, and the charge cannot be converted
to credits afterwards.

`qwen-image-edit-max` is not available on Token Plan endpoints. Use
`qwen-image-3.0-pro` for both generation and editing; check the live catalog
before changing models:

```bash
curl -s "$DASHSCOPE_BASE_URL/compatible-mode/v1/models" \
  -H "Authorization: Bearer $DASHSCOPE_API_KEY"
```

Local CV requires the optional dependency group and a one-time model download:

```bash
cd backend && uv sync --extra cv
cd backend && uv run python -c "from rembg import new_session; new_session('u2net'); new_session('sam', sam_quant=True)"
cd backend && uv run python -c "from rapidocr_onnxruntime import RapidOCR; RapidOCR()"
```

## Test commands

| Command | Gate | Stack | What it covers |
| --- | --- | --- | --- |
| `just test-live` | `REAL_PROVIDER_SMOKE=1` | outbound network | Every configured task; unconfigured tasks skip with a reason |
| `REAL_PROVIDER_TASKS=generate,inpaint just test-live` | same | outbound network | Narrow the run to selected tasks |
| `just test-e2e` | `E2E=1` | API, worker, Postgres, Redis | Session, SSE, revision, export flows |
| `just smoke` | `E2E=1` | same | Mock-only pipeline, no credentials needed |

`just test-live` already covers all tasks; there is no separate `test-live-all`
recipe. Start the stack for e2e with `just infra-up` when Docker is available,
otherwise `just dev-backend` plus `uv run arq app.worker.worker.WorkerSettings`.

The OTP endpoint allows 20 registrations per IP per hour. The live helpers clear
that key before registering a test user; a manual run that hits `429` should
delete `auth:otp_rate:<ip>` in Redis rather than wait an hour.

## Results

### 2026-11-20 — pay-as-you-go dedicated endpoint

Dedicated MaaS endpoint (`llm-...cn-beijing.maas.aliyuncs.com`), generation on
`qwen-image-2.0`, editing on `qwen-image-3.0`:

- `generate` smoke: passed, 6.9s.
- `inpaint` smoke: passed, 41.4s.
- local CV smoke (six tasks): passed, 50.2s.
- Note: `qwen-image-edit-max` returned `404 Model not exist`.

### 2026-11-20 — Token Plan Essential

Beijing Token Plan endpoint, `qwen-image-3.0-pro` for generation and editing:

- `REAL_PROVIDER_TASKS=generate,inpaint just test-live`: 2 passed, 132.3s.
- Full e2e (`E2E=1 uv run pytest -m e2e -q`): 29 passed, 1 skipped, 896s.
  The skipped case asserts a `503` when no real segment provider exists; the
  budget profile now serves `segment` from local CV.
- `ruff`, `pyright`: clean.

Consumption is visible in the Token Plan console under “My subscription →
usage details”. Plan credits do not roll over, and exhausted credits block
calls instead of falling back to pay-as-you-go.

### 2026-11-22 — edit-chain repair acceptance

Command (local Magpie on `:3425`, budget profile):

```bash
cd backend && REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/e2e/test_live_edit_chain.py -q -s
```

Result: 3 passed in 97.0s.

| Chain | Source | Time | Visual conclusion |
| --- | --- | --- | --- |
| Text erase (VLM bbox → SAM points → inpaint) | `cloud:local-cv/sam` + `cloud:dashscope/qwen-image-3.0-pro` | 85.6s | VLM box `(0.75, 0.75, 1.0, 1.0)` grounded the bright corner; SAM returned a non-empty mask; the edit changed that region only (mean RGB diff 3.81). |
| Background removal visibility | `cloud:local-cv/rembg` | 2.0s | Cutout added as a visible subject layer; the source base stayed in the document with `visible=false`. |
| OCR text layer style | `cloud:local-cv/rapidocr` | 3.8s | One box for the gold `GOLD` fixture; sampled color `#D7B547` from source `#D4AF37`; font size 126 from a 158 px box height. |

## Troubleshooting

| Symptom | Cause | Action |
| --- | --- | --- |
| `401` / `403` | Key and base URL from different products | Pair `sk-sp-` with the Token Plan URL, `sk-` with the regular DashScope URL |
| `404 Model not exist` | Model absent from this endpoint | List `/compatible-mode/v1/models` and override `DASHSCOPE_*_MODEL` |
| `429` during live setup | Per-IP OTP limit | Clear `auth:otp_rate:<ip>` in Redis |
| Task reports `source=mock` | No real provider declared for the task | Check `GET /api/providers/capabilities` and `PROVIDER_PROFILE` |
| `resolves_to_mock: true` in budget | Key or `cv` extra missing | Set `DASHSCOPE_API_KEY`; run `uv sync --extra cv` |
| `Session changed while the task was running` | Two tool runs committed against the same revision | Run tools serially per session |
| Live image edit times out | Token Plan edits take 40–130s | Allow at least 240s per call |

## Recording rules

Record the date, command, per-task `source`, elapsed time, and failure reason.
Never write keys, full upstream responses, or the contents of `backend/.env`
into this file or an issue.
