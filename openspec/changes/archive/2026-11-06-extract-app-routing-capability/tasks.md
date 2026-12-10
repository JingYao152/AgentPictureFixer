## 1. Delta 规格落盘核对

- [x] 1.1 确认 delta 文件齐备：`openspec/changes/extract-app-routing-capability/specs/app-routing/spec.md` 含 `## Purpose` 与 `## ADDED Requirements`，`specs/workspace-scaffold/spec.md` 仅含 `## REMOVED Requirements`；运行 `openspec validate extract-app-routing-capability --strict` 验证通过。
- [x] 1.2 核对迁移前后行为零变化：验证 `app-routing` delta 中 3 个场景名（`Unauthenticated visitor accessing protected workspace`、`Authenticated user visiting auth center`、`Deep link direct editor navigation`）与需求正文逐字等同原 `openspec/specs/workspace-scaffold/spec.md` 中的对应块；运行 `grep -c "^#### Scenario:" openspec/changes/extract-app-routing-capability/specs/app-routing/spec.md` 结果为 3。
- [x] 1.3 确认 `REMOVED` 段同时包含 `**Reason**` 与 `**Migration**` 两条必填说明；运行 `grep -c "^\*\*\(Reason\|Migration\)\*\*" openspec/changes/extract-app-routing-capability/specs/workspace-scaffold/spec.md` 结果为 2。

## 2. 主规范同步与归档

- [x] 2.1 将 delta 同步进主规范（`/opsx:sync` 或归档流程），验证 `openspec/specs/app-routing/spec.md` 已生成且其 `Purpose` 不是 `TBD` 占位；运行 `grep -c "Multi-Page Client Routing & Route Guards" openspec/specs/app-routing/spec.md` 结果为 1。
- [x] 2.2 验证 `workspace-scaffold` 主规范已移除该需求且其余工程脚手架需求完整；运行 `grep -c "Multi-Page Client Routing" openspec/specs/workspace-scaffold/spec.md` 结果为 0，且 `grep -c "^### Requirement:" openspec/specs/workspace-scaffold/spec.md` 结果为 6。
- [x] 2.3 全量主规范校验：运行 `openspec validate --specs`，验证 9 个主规范（含新增 `app-routing`）全部通过、0 失败。
- [x] 2.4 回归确认无代码改动：运行 `cd frontend && pnpm tsc --noEmit`，验证类型检查通过，证明本次迁移未触及 `App.tsx` / `AuthGuard.tsx` / `GuestGuard.tsx` 等实现文件。
