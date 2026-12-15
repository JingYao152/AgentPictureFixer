# Provider profiles: budget vs performance

The studio can run two complete provider sets behind one switch. Both keep the same tools, API routes, SSE events, and `LayerDocument` structure; only the provider behind each visual task changes.

## Choose a profile

```bash
# Cheap and adequate: DashScope generation/edits/relight + local CV or remote-sam ONNX
PROVIDER_PROFILE=budget

# Paid and high-performance: NVIDIA NIM generation + fal for every non-generation task
PROVIDER_PROFILE=performance

# Default: use only what CLOUD_PROVIDERS declares (pre-profile behavior)
PROVIDER_PROFILE=custom
```

`PROVIDER_PROFILE` is read at process start. Restart the API and worker after changing it.

## Task matrix

| Task | budget | performance |
| --- | --- | --- |
| `generate` | DashScope `qwen-image-2.0` (`DASHSCOPE_GENERATE_MODEL`, or `qwen-image-3.0-pro` on Token Plan) | NVIDIA NIM `black-forest-labs/flux.2-klein-4b` / `flux-3-image-klein` (`CLOUD_PROVIDERS`) |
| `remove_background` | local rembg u2net (`local-cv`) or `remote-sam` (`SAM_REMOTE_URL`, priority 15) | fal BiRefNet |
| `segment` | local rembg SAM ONNX (`local-cv`) or `remote-sam` (`SAM_REMOTE_URL`, priority 15) | fal SAM 3 |
| `ocr` | local RapidOCR (`local-cv`) or NVIDIA NIM `/cv/nvidia/nemotron-ocr-v1` / `baidu/paddleocr` (`CLOUD_PROVIDERS`) | fal `florence-2-large/ocr-with-region` |
| `inpaint` | DashScope `qwen-image-edit-max` (`qwen-image-3.0-pro` on Token Plan) + mask composite | fal FLUX Fill |
| `relight` | DashScope `qwen-image-edit-max` / `qwen-image-3.0-pro` (`priority=5`), fallback to local Pillow color adjustment (`priority=10`) | fal IC-Light |
| `upscale` | local pyvips resampling (`local-cv`) or `remote-sam` tiled Real-ESRGAN ONNX (`realesr-general-x4v3.onnx`, `SAM_REMOTE_URL`, priority 15) | fal ESRGAN |
| `decompose_layers` | local rembg + OpenCV Telea (`local-cv`), or cross-provider composite (`remote-sam` `remove_background` + DashScope `inpaint`) | fal BiRefNet + FLUX Fill |
| planner / VLM | OpenAI-compatible LLM/VLM (`OPENAI_*`, `PLANNER_MODEL`, `VLM_MODEL`) | OpenAI-compatible LLM/VLM (`OPENAI_*`, `PLANNER_MODEL`, `VLM_MODEL`) |

## Budget setup

1. Add DashScope and select the profile:

   ```bash
   PROVIDER_PROFILE=budget
   DASHSCOPE_API_KEY=<your-dashscope-key>
   DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com
   DASHSCOPE_GENERATE_MODEL=qwen-image-2.0
   DASHSCOPE_EDIT_MODEL=qwen-image-edit-max
   ```

   The preset serves `generate`, `inpaint`, and `relight` (`priority=5`) from this key, including multi-reference conditioning (`reference_images`) on `generate` and `inpaint`. Any NVIDIA or Magpie entry in `CLOUD_PROVIDERS` remains a generation fallback after DashScope.

2. Choose either local CV dependencies **or** remote ONNX offloading (`SAM_REMOTE_URL`):

   - **Local CV** (in-process ONNX):

     ```bash
     cd backend && uv sync --extra cv
     cd backend && uv run python -c "from rembg import new_session; new_session('u2net'); new_session('sam', sam_quant=True)"
     cd backend && uv run python -c "from rapidocr_onnxruntime import RapidOCR; RapidOCR()"
     ```

   - **Lite mode + remote ONNX offloading** (no `--extra cv` required on the API/worker host):

     ```bash
     SAM_REMOTE_URL=http://<sam-host>:18791
     SAM_REMOTE_API_KEY=<optional-bearer-token>
     SAM_REMOTE_TIMEOUT_SECONDS=60.0
     ```

     When `SAM_REMOTE_URL` is configured and no explicit `remote-sam` entry exists in `CLOUD_PROVIDERS`, the backend automatically registers `remote-sam` (`priority=15`, `protocol="openai"`) covering `segment`, `remove_background`, and pure-CPU tiled Real-ESRGAN ONNX `upscale` (`realesr-general-x4v3.onnx`), and `CloudAPIProvider` automatically composes `decompose_layers` across `remote-sam` (`remove_background`) + `dashscope` (`inpaint`).

3. Optional NVIDIA NIM (`CLOUD_PROVIDERS`) for FLUX.2 / FLUX-3 generation and hosted CV OCR:

   ```bash
   CLOUD_PROVIDERS='[{"name":"nvidia","base_url":"https://ai.api.nvidia.com/v1","model":"black-forest-labs/flux.2-klein-4b","api_key":"<your-nvidia-nim-key>","priority":10,"tasks":["generate","ocr"],"task_models":{"ocr":"nvidia/nemotron-ocr-v1"},"protocol":"nvidia-genai","timeout_seconds":120}]'
   ```

   `nvidia-genai` supports `black-forest-labs/flux.2-klein-4b` and `black-forest-labs/flux-3-image-klein` (omitting upstream-forbidden `seed`/`steps` fields) alongside hosted `/cv/nvidia/nemotron-ocr-v1` and `baidu/paddleocr` OCR. Combined with `PROVIDER_PROFILE=budget` and `SAM_REMOTE_URL`, all 8 visual tasks resolve to real providers (`resolves_to_mock: false`) without installing `--extra cv`.

4. Restart the API and worker, then check capabilities:

   ```bash
   curl -s http://localhost:8000/api/providers/capabilities -H "Authorization: Bearer <token>"
   ```

   `profile` should be `budget`; `generate`, `inpaint`, and `relight` should list `dashscope`; `segment`, `remove_background`, and `upscale` should list `local-cv` (when `--extra cv` is installed) and/or `remote-sam` (when `SAM_REMOTE_URL` is configured); `ocr` should list `local-cv` and/or `nvidia`.

If `DASHSCOPE_API_KEY` is missing, `generate`, `inpaint`, and `relight` fall back to the next configured provider or mock in `hybrid` mode and the service still starts. If neither `--extra cv` nor `SAM_REMOTE_URL` is configured, local-CV tasks resolve to mock the same way.

## Performance setup

1. Keep NVIDIA NIM generation (`black-forest-labs/flux.2-klein-4b` or `flux-3-image-klein`) in `CLOUD_PROVIDERS` as above.
2. Add fal and select the profile:

   ```bash
   PROVIDER_PROFILE=performance
   FAL_API_KEY=<your-fal-key>
   ```

   The preset points at `https://fal.run` and declares every non-generation task (using `fal-ai/florence-2-large/ocr-with-region` as the default `ocr` endpoint); no `CLOUD_PROVIDERS` entry is required.

3. Restart the API and worker. `GET /api/providers/capabilities` should report `profile: "performance"` and list `fal` for the seven non-generation tasks.

## Cost and quality

- **Budget**: local cutout, segmentation, OCR, decomposition, and upscaling (or remote pure-CPU ONNX via `SAM_REMOTE_URL`) are free after the model download. DashScope serves generative `generate`, `inpaint` (full-image edit composited back through the mask), and `relight` (with local Pillow color adjustment as fallback). When `SAM_REMOTE_URL` is enabled, `upscale` uses tiled Real-ESRGAN ONNX (`realesr-general-x4v3.onnx`) rather than deterministic resampling, and `decompose_layers` composes remote cutout + DashScope generative background repair.
- **Performance**: fal charges per call (BiRefNet is free or near-free; SAM 3 is about $0.005/request; FLUX Fill and IC-Light are the main costs). It provides true relighting, ESRGAN upscaling, mask-based FLUX Fill inpainting, Florence-2 region OCR, and stronger cutout/segmentation quality.

## Fidelity boundaries of local OCR and background repair

- **OCR text layers** keep the detected box position. The text color is sampled from the source box (contrast-weighted dominant color, falling back to black or white on a low-contrast crop), and `font_size` is estimated as `0.8 × box height`, clamped to 10–1000 px. OCR cannot identify the typeface, so every OCR layer uses the documented fallback font `Inter`; edit the family manually when the source uses a display face.
- **Local background repair** in `decompose_layers` (budget profile) dilates the subject mask, inpaints the subject footprint with OpenCV Telea — downscaling to a 1024 px edge, and another 0.5× when the subject covers more than 25% of the frame — then feathers the seam. This removes dark holes cheaply but does not invent detail: large or complex occlusions may smear. Cross-provider composite (`remote-sam` + DashScope `inpaint`) or the `performance` profile (`fal` FLUX Fill) uses generative background repair with higher fidelity.

## Switch and roll back

- Switch by changing `PROVIDER_PROFILE` and restarting both processes.
- Roll back to the pre-profile behavior with `PROVIDER_PROFILE=custom` (or remove the variable) and restart.
- An explicit provider in `CLOUD_PROVIDERS` with the same `name` as a preset overrides that preset; other explicit providers continue to participate by priority.

## Troubleshooting

| Symptom | Cause | Action |
| --- | --- | --- |
| `generate`/`inpaint`/`relight` show `resolves_to_mock: true` in budget | `DASHSCOPE_API_KEY` missing or rejected | Set the key; check the DashScope account/region |
| Local-CV tasks show `resolves_to_mock: true` | Neither `--extra cv` nor `SAM_REMOTE_URL` is configured | Configure `SAM_REMOTE_URL` or run `uv sync --extra cv` and pre-download models |
| First local task is very slow | Models are downloading | Pre-download as shown above |
| `429` from DashScope or fal | Provider rate limit | Retry later; the router backs off automatically |
| Budget upscale looks soft | Local `pyvips` resampling does not recover detail | Configure `SAM_REMOTE_URL` for tiled Real-ESRGAN ONNX or switch to `performance` for fal ESRGAN |
