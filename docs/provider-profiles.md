# Provider profiles: budget vs performance

The studio can run two complete provider sets behind one switch. Both keep the same tools, API routes, SSE events, and `LayerDocument` structure; only the provider behind each visual task changes.

## Choose a profile

```bash
# Cheap and adequate: DashScope generation and edits + local CV
PROVIDER_PROFILE=budget

# Paid and high-performance: NVIDIA generation + fal for every non-generation task
PROVIDER_PROFILE=performance

# Default: use only what CLOUD_PROVIDERS declares (pre-profile behavior)
PROVIDER_PROFILE=custom
```

`PROVIDER_PROFILE` is read at process start. Restart the API and worker after changing it.

## Task matrix

| Task | budget | performance |
| --- | --- | --- |
| `generate` | DashScope `qwen-image-2.0` (`DASHSCOPE_GENERATE_MODEL`) | NVIDIA (`CLOUD_PROVIDERS`) |
| `remove_background` | local rembg u2net | fal BiRefNet |
| `segment` | local rembg SAM ONNX | fal SAM 3 |
| `ocr` | local RapidOCR | fal Florence-2 OCR |
| `inpaint` | DashScope `qwen-image-edit-max` + mask composite | fal FLUX Fill |
| `relight` | local Pillow color adjustment | fal IC-Light |
| `upscale` | local pyvips resampling (no model) | fal ESRGAN |
| `decompose_layers` | local rembg + OpenCV Telea | fal BiRefNet + FLUX Fill |
| planner | local Magpie (`OPENAI_*`) | local Magpie (`OPENAI_*`) |

## Budget setup

1. Add DashScope and select the profile:

   ```bash
   PROVIDER_PROFILE=budget
   DASHSCOPE_API_KEY=<YOUR_DASHSCOPE_KEY>
   DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com
   DASHSCOPE_GENERATE_MODEL=qwen-image-2.0
   DASHSCOPE_EDIT_MODEL=qwen-image-edit-max
   ```

   The preset serves both `generate` and `inpaint` from this key. Any NVIDIA or Magpie entry in `CLOUD_PROVIDERS` remains a generation fallback after DashScope.

2. Install the optional local-CV dependencies:

   ```bash
   cd backend && uv sync --extra cv
   ```

3. Pre-download the local models once (the first call otherwise downloads them):

   ```bash
   cd backend && uv run python -c "from rembg import new_session; new_session('u2net'); new_session('sam', sam_quant=True)"
   cd backend && uv run python -c "from rapidocr_onnxruntime import RapidOCR; RapidOCR()"
   ```

4. Restart the API and worker, then check capabilities:

   ```bash
   curl -s http://localhost:8000/api/providers/capabilities -H "Cookie: access_token=<token>"
   ```

   `profile` should be `budget`; `generate` and `inpaint` should list `dashscope`; `remove_background`, `segment`, `ocr`, `decompose_layers`, `relight`, and `upscale` should list `local-cv`.

If `DASHSCOPE_API_KEY` is missing, `generate` and `inpaint` resolve to mock in `hybrid` mode and the service still starts. If the `cv` extra is missing, the local-CV tasks (including `upscale`) resolve to mock the same way.

## Performance setup

1. Keep NVIDIA generation in `CLOUD_PROVIDERS` as above.
2. Add fal and select the profile:

   ```bash
   PROVIDER_PROFILE=performance
   FAL_API_KEY=<YOUR_FAL_KEY>
   ```

   The preset points at `https://fal.run` and declares every non-generation task; no `CLOUD_PROVIDERS` entry is required.

3. Restart the API and worker. `GET /api/providers/capabilities` should report `profile: "performance"` and list `fal` for the seven non-generation tasks.

## Cost and quality

- **Budget**: local cutout, segmentation, OCR, decomposition, and upscaling are free after the model download. DashScope charges per generated or edited image. Relighting is a local color adjustment, not an AI relight; upscaling is deterministic resampling, so it enlarges pixels without recovering detail; inpainting is a full-image edit composited back through the mask.
- **Performance**: fal charges per call (BiRefNet is free or near-free; SAM 3 is about $0.005/request; FLUX Fill and IC-Light are the main costs). It provides true relighting, ESRGAN upscaling, mask-based FLUX Fill inpainting, and stronger cutout/segmentation quality.

## Fidelity boundaries of local OCR and background repair

- **OCR text layers** keep the detected box position. The text color is sampled from the source box (contrast-weighted dominant color, falling back to black or white on a low-contrast crop), and `font_size` is estimated as `0.8 × box height`, clamped to 10–1000 px. OCR cannot identify the typeface, so every OCR layer uses the documented fallback font `Inter`; edit the family manually when the source uses a display face.
- **Local background repair** in `decompose_layers` (budget profile) dilates the subject mask, inpaints the subject footprint with OpenCV Telea — downscaling to a 1024 px edge, and another 0.5× when the subject covers more than 25% of the frame — then feathers the seam. This removes dark holes cheaply but does not invent detail: large or complex occlusions may smear. The performance profile uses FLUX Fill for a generative background repair with higher fidelity.

## Switch and roll back

- Switch by changing `PROVIDER_PROFILE` and restarting both processes.
- Roll back to the pre-profile behavior with `PROVIDER_PROFILE=custom` (or remove the variable) and restart.
- An explicit provider in `CLOUD_PROVIDERS` with the same `name` as a preset overrides that preset; other explicit providers continue to participate by priority.

## Troubleshooting

| Symptom | Cause | Action |
| --- | --- | --- |
| `generate`/`inpaint` show `resolves_to_mock: true` in budget | `DASHSCOPE_API_KEY` missing or rejected | Set the key; check the DashScope account/region |
| Local-CV tasks show `resolves_to_mock: true` | `cv` extra not installed or model download failed | Run `uv sync --extra cv`; pre-download u2net/SAM/RapidOCR |
| First local task is very slow | Models are downloading | Pre-download as shown above |
| `429` from DashScope or fal | Provider rate limit | Retry later; the router backs off automatically |
| Budget upscale looks soft | Deterministic resampling does not recover detail | Use performance profile for ESRGAN upscaling |
