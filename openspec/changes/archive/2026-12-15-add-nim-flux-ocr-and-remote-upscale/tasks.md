# Tasks: NVIDIA NIM FLUX.2 + Nemotron OCR & Remote Real-ESRGAN ONNX Upscaling

- [x] 1. Extend `ocr_svc.extract_text_boxes` for NVIDIA NIM `text_detections` (`text_prediction` + `bounding_box.points[{x,y}]`) and FAL Florence-2 `quad_boxes` (`{x, y, w, h, label}`), and update `DEFAULT_FAL_TASK_MODELS[VisionTask.OCR]`.
  - Verification: `/Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest backend/tests/test_ocr_svc.py backend/tests/test_cloud_provider.py -q`
- [x] 2. Upgrade `NvidiaGenAIAdapter` (`backend/app/providers/adapters.py`) for `flux.2-klein-4b` / `flux-3-image-klein` generation + `cv/{model}` (`nvidia/nemotron-ocr-v1` default) OCR, and update `provider_settings_svc.py` BYOK defaults & probe target.
  - Verification: `/Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest backend/tests/test_nvidia_adapter_errors.py backend/tests/test_provider_settings.py -q`
- [x] 3. Add tiled CPU `realesr-general-x4v3.onnx` `POST /images/upscale` to `scripts/remote_sam_service.py`, register `VisionTask.UPSCALE` on `remote-sam` in `backend/app/core/config.py`, and deploy `server.py` to `xlpr8:18791` (verifying `0 MiB` GPU VRAM).
  - Verification: `/Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest backend/tests/test_config.py backend/tests/test_provider_capabilities.py -q`
- [x] 4. Update `backend/tests/e2e/test_live_generation.py` for `flux.2-klein-4b` / `flux-3-image-klein` size & fast-model assertions, run full offline gates (`ruff`, `pyright`, `pytest`), and pass independent read-only review (`ZERO_P0_P1`).
  - Verification: `cd backend && /Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/ruff check . && /Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pyright && /Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest -q`
- [x] 5. Sync active Magpie NVIDIA NIM credentials to local `.env` / `backend/.env` (`chmod 600`), restart local API + Worker, and run full 8/8 `test_real_provider_smoke.py`, `test_live_edit_chain.py`, `test_live_generation.py`, and `E2E=1 test_live_ocr_layers.py`.
  - Verification: `REAL_PROVIDER_SMOKE=1 /Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest -m live tests/test_real_provider_smoke.py tests/e2e/test_live_edit_chain.py -v` and `E2E=1 /Volumes/数据/10-projects/AgentPictureFixer/backend/.venv/bin/pytest tests/e2e/test_live_ocr_layers.py -v`
