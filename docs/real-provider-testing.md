# Real provider testing

How to run the studio against real models, which credentials each task needs,
and the recorded results. Secrets live only in `backend/.env`; this document
uses placeholders.

## Current setup (2026-12-15)

| Task | Provider | Credential |
| --- | --- | --- |
| `generate` | DashScope Token Plan `qwen-image-3.0-pro` (`priority=5`), fallback NVIDIA NIM `black-forest-labs/flux.2-klein-4b` / `flux-3-image-klein` (`priority=10`) | `DASHSCOPE_API_KEY` (`sk-sp-...`) / NVIDIA NIM key in `CLOUD_PROVIDERS` |
| `inpaint` | DashScope Token Plan `qwen-image-3.0-pro` | `DASHSCOPE_API_KEY` |
| `relight` | DashScope Token Plan `qwen-image-3.0-pro` | `DASHSCOPE_API_KEY` |
| `remove_background` | `remote-sam` (`SAM_REMOTE_URL`, pure-CPU `u2net.onnx`, `priority=15`) or local `rembg` | optional `SAM_REMOTE_API_KEY` |
| `segment` | `remote-sam` (`SAM_REMOTE_URL`, pure-CPU SAM ONNX, `priority=15`) or local `rembg` | optional `SAM_REMOTE_API_KEY` |
| `upscale` | `remote-sam` (`SAM_REMOTE_URL`, pure-CPU tiled `realesr-general-x4v3.onnx`, `priority=15`) or local `pyvips` | optional `SAM_REMOTE_API_KEY` |
| `ocr` | NVIDIA NIM hosted `/cv/nvidia/nemotron-ocr-v1` (or `baidu/paddleocr`) via `CLOUD_PROVIDERS`, or local RapidOCR | NVIDIA NIM key in `CLOUD_PROVIDERS` |
| `decompose_layers` | Cross-provider composite (`remote-sam` `remove_background` + DashScope `inpaint`) or local `rembg` + OpenCV | same keys |
| planner / VLM / verify | OpenAI-compatible LLM/VLM gateway (`qwen-token-plan/qwen3.8-flash` + `codex/gpt-6-luna`) | `OPENAI_API_KEY` |

In Mac lite mode (`uv sync` without `--extra cv`), combining `PROVIDER_PROFILE=budget` with `SAM_REMOTE_URL` and NVIDIA NIM `CLOUD_PROVIDERS` achieves **8/8 real vision tasks (`resolves_to_mock=false`)** with zero local ONNX/GPU memory overhead on the API/worker host.

## Environment

```bash
PROVIDER_PROFILE=budget
DASHSCOPE_API_KEY=<your-dashscope-sk-sp-key>
DASHSCOPE_BASE_URL=https://token-plan.cn-beijing.maas.aliyuncs.com
DASHSCOPE_GENERATE_MODEL=qwen-image-3.0-pro
DASHSCOPE_EDIT_MODEL=qwen-image-3.0-pro

# Remote pure-CPU ONNX service (segment + remove_background + Real-ESRGAN upscale)
SAM_REMOTE_URL=http://<sam-host>:18791
SAM_REMOTE_API_KEY=<optional-bearer-token>
SAM_REMOTE_TIMEOUT_SECONDS=60.0

# NVIDIA NIM FLUX.2 generation fallback + hosted Nemotron OCR
CLOUD_PROVIDERS='[{"name":"nvidia","base_url":"https://ai.api.nvidia.com/v1","model":"black-forest-labs/flux.2-klein-4b","api_key":"<your-nvidia-nim-key>","priority":10,"tasks":["generate","ocr"],"task_models":{"ocr":"nvidia/nemotron-ocr-v1"},"protocol":"nvidia-genai","timeout_seconds":120}]'

OPENAI_BASE_URL=http://127.0.0.1:3425/v1
OPENAI_API_KEY=local
PLANNER_MODEL=qwen-token-plan/qwen3.8-flash
VLM_MODEL=codex/gpt-6-luna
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

### 2026-12-15 — Mac lite mode 8/8 real vision (NVIDIA NIM FLUX.2 / Nemotron OCR + remote-sam Real-ESRGAN)

Verified in Mac lite mode (`--no-extra cv`) with remote pure-CPU ONNX (`SAM_REMOTE_URL`) and NVIDIA NIM (`black-forest-labs/flux.2-klein-4b` + `/cv/nvidia/nemotron-ocr-v1`):

- `/api/providers/capabilities`: **8/8 visual tasks `resolves_to_mock=false`**.
- `REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/test_real_provider_smoke.py -v`: **8/8 passed** (0 skipped).
- `REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/e2e/test_live_edit_chain.py -v`: **3/3 passed** (including NIM Nemotron OCR gold text sampling `#D6B341`).
- `REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/e2e/test_live_generation.py -k nvidia -v`: **2/2 passed** (`flux.2-klein-4b` generation & dimension alignment).
- `E2E=1 uv run pytest -m e2e tests/e2e/test_live_ocr_layers.py -v`: **passed** (decompose + NIM OCR text extraction + background text erase + editable text layers + PNG export), plus Worker `upscale` (`remote-sam` tiled Real-ESRGAN ONNX, 407 ms) and Planner + PNG export end-to-end.

### 2026-12-15 — DashScope multi-reference & 4-step complex edit chains

Command:

```bash
cd backend && REAL_PROVIDER_SMOKE=1 uv run pytest -m live tests/e2e/test_live_qwen_complex_chains.py tests/e2e/test_live_generation.py -v
```

Results:

- `tests/e2e/test_live_qwen_complex_chains.py`: **3/3 passed**:
  - Dual-reference non-square poster `GENERATE` (`768x1024`) + `<512` clamped resize `GENERATE` (`384x384`) aligned cleanly to requested dimensions.
  - Reference-conditioned non-square `INPAINT` (`640x480`, `center_diff=113.01`, `corner_diff=0.000`).
  - Worker 4-step stateful chain: `select_region_by_prompt` (`remote-sam` `PromptUnsupportedError` -> VLM `codex/gpt-6-luna` -> remote SAM points, 3.0s) -> `replace_selection` (Redis active selection + hidden `reference_layer_ids`, `replace_diff=107.81`) -> `relight` (`relight_diff=83.91`) -> `decompose_layers` (`remote-sam` cutout + `qwen-image-3.0-pro` background repair, 4 revisions persisted).
- `tests/e2e/test_live_generation.py`: **4/4 passed** within the 6-call `LiveBudget`.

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
