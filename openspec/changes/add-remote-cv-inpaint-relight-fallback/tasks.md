# Tasks: Remote Pure-CPU Inpaint & Relight Fallback

## 1. OpenSpec Documentation
- [x] 1.1 Write `proposal.md`, `design.md`, `tasks.md`, and `specs/provider-registry/spec.md` under `openspec/changes/add-remote-cv-inpaint-relight-fallback/`.

## 2. Remote Pure-CPU Vision Service (`scripts/remote_sam_service.py`)
- [x] 2.1 Implement pure-CPU `_extract_mask_array`, `_inpaint_sync`, and `_inpaint_b64_sync` using dilated elliptical masks, OpenCV Telea (`cv2.INPAINT_TELEA`), Gaussian-feathered seam blending, and RGBA alpha preservation.
- [x] 2.2 Implement pure-CPU `_relight_sync` and `_relight_b64_sync` supporting English/Chinese lighting direction, color temperature, and mood/contrast keywords with smooth highlight roll-off and exact dimension/alpha preservation.
- [x] 2.3 Add Pydantic schemas (`InpaintRequest`, `RelightRequest`) and authenticated routes `POST /images/edits` and `POST /images/relight` aligned with `OpenAICompatibleAdapter`, plus additive `inpaint_available` and `relight_available` flags on `GET /health`.
- [x] 2.4 Sync updated `scripts/remote_sam_service.py` to `xlpr8:~/.sam-inference-svc/server.py`, restart only the `xlpr8` remote service cleanly, and verify `0 MiB` GPU VRAM via `nvidia-smi` plus live `/health`, `/images/edits`, `/images/relight`, and composite `decompose_layers` calls.

## 3. Provider Routing & Priority (`backend/app/core/config.py`)
- [x] 3.1 Add `VisionTask.INPAINT` and `VisionTask.RELIGHT` to auto-registered `remote-sam` (`priority=15`) in `Settings.image_providers()`, keeping DashScope (`priority=5`) and FAL (`priority=10`) ahead of `remote-sam`.

## 4. Verification & Code Review
- [x] 4.1 Update `test_provider_profiles.py`, `test_config.py`, `test_provider_capabilities.py`, `test_cloud_provider.py`, and add `test_remote_sam_service.py` covering remote `/images/edits`, `/images/relight`, `8/8` `resolves_to_mock=false` without `DASHSCOPE_API_KEY` or `--extra cv`, and composite `decompose_layers` failover.
- [x] 4.2 Run `ruff format --check`, `ruff check .`, `pyright` (0 errors), full offline `pytest` (including with `backend/.env` present), and independent read-only code review (`VERDICT: ZERO_P0_P1`).
- [x] 4.3 Commit changes on `gemini/feat/remote-cv-inpaint-relight-fallback`, release all `collab_board` leases, and post structured `done` report in `post-v0.2.0-parallel-sprint`.
