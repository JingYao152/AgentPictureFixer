## Why

`pnpm build` fails: `tsc -b` reports four errors in `frontend/src/pages/auth/SSOButtons.tsx`. The file is the only remaining blocker for a production build — `vite build` alone succeeds. The cause is a type-level mismatch between the generated SDK and the hey-api fetch client, not a runtime defect.

## What Changes

- Type the SSO provider list and authorization response in `SSOButtons.tsx` at the call site, using the same `as unknown as <GeneratedType>` pattern already used by `SettingsPage.tsx`, `WorkspacePage.tsx`, and `StudioEditorPage.tsx`.
- No runtime behavior changes: the response payloads are already the declared objects at runtime; only the compile-time view of `res.data` is wrong.
- No changes to generated API code, backend schemas, or dependencies.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. This is a type-only correction with no spec-level behavior change; the change declares `skip_specs: true`.

## Impact

- `frontend/src/pages/auth/SSOButtons.tsx` — two response values get explicit types.
- Unblocks `pnpm build` (`tsc -b && vite build`) for the frontend.
- Known systemic issue left in place: `@hey-api/client-fetch@0.13` re-unwraps an already-unwrapped response type (`TData extends Record<string, unknown> ? TData[keyof TData] : TData`), so single-field response models collapse to their field type and multi-field models collapse to a union. Every other call site already works around it with a cast. Fixing that properly means upgrading `@hey-api/openapi-ts` and `@hey-api/client-fetch` and regenerating the SDK, which is out of scope here.
