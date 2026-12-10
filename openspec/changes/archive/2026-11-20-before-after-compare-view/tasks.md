## 1. 版本快照

- [x] 1.1 实现按会话读取单个历史版本的接口，返回版本摘要、文档和素材元数据。运行 `just gen-api` 更新 SDK。运行 `cd backend && uv run pytest tests/test_sessions.py -q`，覆盖历史独有素材、会话和版本不匹配、非所有者请求及读取后版本不变。

## 2. 分屏交互与验收

- [x] 2.1 在原有 Compare 浮岛增加分屏入口。复用视口与图层渲染，支持指针和键盘调整分割线，处理父版本缺失、加载失败及外部提交。运行 `cd frontend && pnpm typecheck && pnpm test src/pages/editor/__tests__/StudioEditorPage.test.tsx`，覆盖首版不可分屏和版本切换。
- [x] 2.2 在 `e2e/studio.spec.ts` 验证保存调色或裁剪后刷新并打开分屏。对照两侧版本号，检查拖动、平移缩放、按住看原图及分屏操作不写入版本。启动本地应用后运行 `cd frontend && pnpm exec playwright test e2e/studio.spec.ts -g 'before and after'`。
