## REMOVED Requirements

### Requirement: Multi-Page Client Routing & Route Guards
**Reason**: 该需求描述的是客户端路由拓扑与访问控制，与 `workspace-scaffold` 的工程脚手架主题（Monorepo 目录结构、Git 规则、前后端工具链、本地基础设施编排）无共同主题，属于 Phase 2 归档时的归属错位。

**Migration**: 移除 `workspace-scaffold` 中的该需求后，其全部内容（5 条路由拓扑、`AuthGuard` / `GuestGuard` 行为、3 个场景）在同一个 change 中原样迁入新建的 `app-routing` 能力主规范。前端实现无需改动。
