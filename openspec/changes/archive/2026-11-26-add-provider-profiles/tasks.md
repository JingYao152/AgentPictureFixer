## 1. 配置与 profile 预设

- [x] 1.1 在 `backend/app/core/config.py` 增加 `provider_profile: Literal["budget", "performance", "custom"] = "custom"`；验证：`cd backend && uv run python -c "from app.core.config import Settings; print(Settings().provider_profile)"` 输出 `custom`
- [x] 1.2 增加 budget/performance 的预设 provider 列表，并在 `image_providers()` 中与 `CLOUD_PROVIDERS` 合并（同名显式条目覆盖预设，其余按 priority 排序）；验证：`PROVIDER_PROFILE=budget` 时 `image_providers()` 含 NVIDIA + DashScope + local-cv，`PROVIDER_PROFILE=performance` 时含 NVIDIA + fal，`custom` 只含 `CLOUD_PROVIDERS` + legacy
- [x] 1.3 增加 `dashscope_api_key`、`dashscope_base_url`（默认 `https://dashscope.aliyuncs.com`）、`dashscope_edit_model`（默认 `qwen-image-edit-max`）；验证：设置环境变量后 `Settings().dashscope_edit_model` 正确读取
- [x] 1.4 在 `backend/pyproject.toml` 增加可选 `cv` extra（`rembg`、`onnxruntime`、`rapidocr-onnxruntime`、`opencv-python-headless`、`Pillow`）；验证：`cd backend && uv sync --extra cv` 成功，且 `uv run python -c "import rembg, rapidocr_onnxruntime, cv2; print('ok')"` 输出 `ok`

## 2. 本地 CV 适配器

- [x] 2.1 新增 `backend/app/providers/local_cv_adapter.py`，实现 `remove_background`（rembg u2net）、`segment`（rembg SAM ONNX）、`ocr`（RapidOCR）、`decompose_layers`（rembg + OpenCV Telea + OCR）、`relight`（Pillow 调色）；验证：新增单测用合成图断言抠图输出带 alpha、分割 mask 尺寸一致、OCR 能识别文字、relight 改变像素
- [x] 2.2 在 `build_adapters()` 注册 `local-cv` 协议；依赖缺失时记录安全日志并跳过 provider，不阻塞启动；验证：安装 `cv` extra 时 provider 被构造，卸载/模拟 ImportError 时 provider 被跳过且 API 正常启动
- [x] 2.3 在 budget 预设中加入 local-cv provider（`remove_background`、`segment`、`ocr`、`decompose_layers`、`relight`）；验证：`GET /api/providers/capabilities` 中这些任务解析到 `local-cv`

## 3. DashScope 适配器

- [x] 3.1 新增 `backend/app/providers/dashscope_adapter.py`，实现 `inpaint` 与 `upscale`；请求复用 `POST {base_url}/api/v1/services/aigc/multimodal-generation/generation`，body 含 `model`、`input.messages`（base64 图片 + 文本）、`parameters`；验证：单测断言请求路径、`Authorization: Bearer`、180s 超时与结果下载
- [x] 3.2 实现 `inpaint` 的“整图编辑 + 按 mask 贴回”与 `upscale` 的“编辑后 resize 到目标尺寸（最大边 2048）”；验证：单测断言 mask 外像素保持不变、mask 内发生变化、放大输出尺寸正确
- [x] 3.3 在 `build_adapters()` 注册 `dashscope` 协议；无 `DASHSCOPE_API_KEY` 时跳过 provider；验证：未配置 Key 时 `GET /api/providers/capabilities` 的 `inpaint`/`upscale` 显示 `resolves_to_mock: true`，配置 Key 后解析到 `dashscope`

## 4. 能力报告与前端

- [x] 4.1 在 provider capability schema 与 `GET /api/providers/capabilities` 响应中增加 `profile` 字段；验证：`curl /api/providers/capabilities` 返回 `profile`，且 `tasks` 结构不变
- [x] 4.2 更新 `ProviderCapabilityBadge` 显示 profile，并在 `en.json` / `zh-CN.json` 增加 `provider.profile.budget|performance|custom`；验证：`cd frontend && pnpm test -- ProviderCapabilityBadge` 通过，`pnpm typecheck` 通过
- [x] 4.3 运行 `pnpm gen:api` 重新生成前端 SDK；验证：`frontend/src/api/generated/types.gen.ts` 包含 `profile` 字段

## 5. 测试

- [x] 5.1 新增 `backend/tests/test_provider_profiles.py`，覆盖 budget/performance/custom 的 provider 集合、同名覆盖与 priority 排序；验证：`cd backend && uv run pytest tests/test_provider_profiles.py` 通过
- [x] 5.2 新增 `backend/tests/test_local_cv_adapter.py`，覆盖 5 个本地任务与依赖缺失跳过；验证：`uv run pytest tests/test_local_cv_adapter.py` 通过
- [x] 5.3 新增 `backend/tests/test_dashscope_adapter.py`，覆盖请求形状、超时、错误映射、mask 合成与放大尺寸；验证：`uv run pytest tests/test_dashscope_adapter.py` 通过
- [x] 5.4 真实 budget 冒烟：`PROVIDER_PROFILE=budget REAL_PROVIDER_SMOKE=1 uv run pytest -m live`；验证：已配置任务通过，未配置任务以明确原因 skip
- [ ] 5.5 真实 performance 冒烟：`PROVIDER_PROFILE=performance REAL_PROVIDER_SMOKE=1 REAL_PROVIDER_TASKS=remove_background,segment,ocr,inpaint,relight,upscale,decompose_layers uv run pytest -m live`；验证：7 个非生图任务全部通过

> **5.5 条件跳过依据（2026-11-26 收口审计）**：本机未配置 `FAL_API_KEY`，fal.ai 按最低充值策略暂缓开通，`performance` profile 的 provider 因缺少凭据被 `build_adapters()` 跳过，live 冒烟无法真实执行。已覆盖的单测证据：`tests/test_provider_profiles.py::test_performance_profile_adds_fal`（profile 注入）、`tests/test_cloud_provider.py` 中 `FalAdapter` 的 OCR 归一化/空结果/注册选择用例。待 fal 凭据可用后按上方命令原样补跑即可闭环。
>
> **5.4 实测记录（2026-11-26）**：`PROVIDER_PROFILE=budget REAL_PROVIDER_SMOKE=1 uv run pytest -m live` → 19 passed, 4 skipped（4 项为 `LIVE_HEAVY` 重调用 opt-in）。其中 DashScope 承担 generate/inpaint，local-cv 承担 remove_background/segment/ocr/decompose_layers/relight/upscale；NVIDIA 512×512 安全拒绝用例保持通过。

## 6. 文档与收尾

- [x] 6.1 新增 `docs/provider-profiles.md`，包含两套 profile 的任务矩阵、环境变量、`cv` extra 安装、模型预热、成本/质量取舍与切换/回滚步骤；验证：按文档从空 `.env.example` 能分别启动 budget 与 performance
- [x] 6.2 更新 `backend/.env.example`，加入 `PROVIDER_PROFILE`、`DASHSCOPE_API_KEY`、`DASHSCOPE_BASE_URL`、`DASHSCOPE_EDIT_MODEL` 与两套 `CLOUD_PROVIDERS` 示例；验证：文件中不含真实 Key
- [x] 6.3 运行 `just verify`；验证：后端 lint/类型/单测、前端 lint/类型/单测与离线评测全部通过
- [x] 6.4 运行 `openspec validate add-provider-profiles --strict`；验证：输出 `valid` 且无 warning
