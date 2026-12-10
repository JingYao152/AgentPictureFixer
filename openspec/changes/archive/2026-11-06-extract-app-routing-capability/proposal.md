## Why

`Multi-Page Client Routing & Route Guards` 在 Phase 2 归档时被并入了 `workspace-scaffold` 主规范，但该能力的 Purpose 是「Monorepo 目录结构、Git 规则、前后端工具链」，与客户端路由拓扑和访问控制没有共同主题。规格归属错位会让「改路由该动哪份 spec」和「改工具链该动哪份 spec」两个问题互相干扰，也让 `studio-layout`（画布空间布局）之外缺少描述应用外壳的唯一定位点。

## What Changes

- 新建 `app-routing` 能力，独立承载客户端路由拓扑与访问控制契约。
- 从 `workspace-scaffold` 主规范移除 `Multi-Page Client Routing & Route Guards` 需求，该能力回归纯工程脚手架职责。
- 路由与守卫的**行为约定本身不变**：5 条路由拓扑、`AuthGuard` / `GuestGuard` 的拦截与重定向行为、以及深链直达编辑器的场景全部原样迁移，不新增、不删减、不放宽任何可观测行为。
- 不涉及任何代码改动，仅重排 spec 归属。

## Capabilities

### New Capabilities
- `app-routing`: 客户端路由拓扑（认证中心 / 工作台 / 编辑器 / 设置 / 根重定向）与路由访问控制守卫（`AuthGuard` 拦截未认证访问并保留回跳参数，`GuestGuard` 拦截已认证用户访问认证页）。

### Modified Capabilities
- `workspace-scaffold`: 移除 `Multi-Page Client Routing & Route Guards` 需求。该需求迁至新建的 `app-routing` 能力，脚手架能力保留目录结构、Git 规则、Python/Node 工具链、本地基础设施编排与画布 CSS 偏移等工程职责。

## Impact

- 规格文件：新增 `openspec/specs/app-routing/spec.md`；`openspec/specs/workspace-scaffold/spec.md` 删除该需求后回归脚手架主题。
- 代码、API、依赖、运行时行为：**无影响**。实现侧 `frontend/src/routes/AuthGuard.tsx`、`GuestGuard.tsx`、`frontend/src/App.tsx` 路由树保持现状。
- 归档后的 delta 合并会创建一个新主规范；`workspace-scaffold` 在移除最后一个路由需求后仍有其余需求，不会被清空。
