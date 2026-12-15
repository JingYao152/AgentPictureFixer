# Design: Remote Pure-CPU Inpaint & Relight Fallback

## Architecture & Priority Flow
`Settings.image_providers()` auto-registers `remote-sam` when `SAM_REMOTE_URL` is configured (unless an explicit `cloud_providers` entry named `remote-sam` overrides it):

| Task | Priority 5 | Priority 10 | Priority 15 | Fallback Behavior |
|---|---|---|---|---|
| `inpaint` | `dashscope` (budget) | `fal` (performance) | `remote-sam` | Cloud primary -> `remote-sam` CPU Telea -> Mock (hybrid only) |
| `relight` | `dashscope` (budget) | `local-cv` (if installed) / `fal` | `remote-sam` | Cloud/local primary -> `remote-sam` CPU directional relight -> Mock (hybrid only) |
| `decompose_layers` | — | `local-cv` / `fal` | composite(`remove_background` + `inpaint`) | `remote-sam` cutout + `dashscope` inpaint (online) -> `remote-sam` cutout + `remote-sam` inpaint (DashScope absent/failed) |

Because `OpenAICompatibleAdapter` already maps:
- `VisionTask.INPAINT` -> `POST /images/edits` with JSON `{"image", "mask", "prompt", "model"}` and decodes `preferred=("image", "output")`
- `VisionTask.RELIGHT` -> `POST /images/relight` with JSON `{"image", "prompt", "model"}` and decodes `preferred=("image", "output")`
- `multi_reference_tasks = frozenset()` (ensuring multi-reference requests are never silently downgraded to `remote-sam`)

no wire-protocol changes to `OpenAICompatibleAdapter` are required.

## Pure-CPU Algorithms (`scripts/remote_sam_service.py`)

### 1. Mask Extraction & Telea Inpainting (`POST /images/edits`)
- **Decompression & Size Safety**: Both `image` and `mask` are decoded via `_decode_image_input` (25 MiB cap) and opened under `MAX_IMAGE_PIXELS` (`64M`).
- **Dual Mask Format Compatibility**:
  - `normalize_mask_bytes` and browser canvas masks use white RGB `(255, 255, 255)` with selection weights in the alpha channel.
  - Grayscale (`L`) or opaque `RGB`/`RGBA` masks carry selection weights in luminance.
  - `_extract_mask_array` inspects whether the mask has an alpha band with non-uniform/non-opaque values (`min < 255`); if so, it reads the alpha channel; otherwise it converts to `"L"`.
- **Dilated Telea + Feathered Blend**:
  - Binary threshold (`> 16` -> `255`); empty masks short-circuit and return the source PNG unchanged.
  - Elliptical dilation (`kernel_size = max(3, min(31, (min(w, h) // 100) * 2 + 1))`, `iterations=2`) eliminates cutout fringe halos.
  - For images with `long_edge > 1024` or mask coverage `> 25%`, downscale to `[0.25, 1.0]` before `cv2.inpaint(..., radius=5, flags=cv2.INPAINT_TELEA)` and upscale linearly to keep CPU latency bounded (`< 1s`).
  - Blend repaired pixels back over the original image using a Gaussian-blurred dilated mask (`sigmaX = max(2.0, min(w, h) / 200.0)`), preserving RGBA alpha when the input has transparency.

### 2. Keyword-Driven Directional Relighting (`POST /images/relight`)
- **Normalized Spatial Field**: Construct `xx, yy` in `[-1, 1]` matching `(orig_h, orig_w)`.
- **Prompt Parsing (EN + ZH)**:
  - **Direction**: `left`/`左`, `right`/`右`, `top`/`overhead`/`顶`/`上方`, `bottom`/`under`/`底`/`下方`, `rim`/`backlit`/`逆光`/`轮廓光`, `spot`/`center`/`studio`/`聚光`/`棚拍`; default is a subtle upper-left 3/4 key light `(-0.65, -0.55)`.
  - **Color Temperature & Tint**: warm/golden/sunset (`暖`/`黄昏`/`日落`/`金色`), cool/moonlight/blue (`冷`/`月光`/`蓝`/`青`), neon/cyberpunk (`霓虹`/`赛博`/`紫`).
  - **Mood / Contrast**: bright/soft (`亮`/`柔光`) vs. dark/moody/dramatic/cinematic (`暗`/`戏剧`/`电影`/`高对比`).
- **Tone Pipeline**:
  - Operate in `float32` `[0, 1]` on RGB channels.
  - Apply spatial gain modulation + subtle highlight-weighted temperature tint (warm highlights / cool shadows or vice versa) + gentle S-curve contrast around `0.5` so highlights roll off smoothly without harsh clipping.
  - Reattach original alpha channel if present and encode PNG at exact `(orig_w, orig_h)`.

## GPU Zero-VRAM Guarantee
- Neither `/images/edits` nor `/images/relight` imports PyTorch, CUDA, or GPU execution providers; all work executes on `_inference_executor` (`ThreadPoolExecutor(max_workers=MAX_CONCURRENCY)`) using OpenCV (`cv2`), NumPy, and Pillow.
- Deployment verification explicitly checks `nvidia-smi` on `xlpr8` to confirm the `uvicorn` process consumes `0 MiB` GPU VRAM.
