## 1. Fix the SSO response typing

- [x] 1.1 Import `SsoAuthorizeResponse` and `SsoProvidersResponse` from `../../api/generated/types.gen` in `frontend/src/pages/auth/SSOButtons.tsx` and type `ssoData` as `SsoProvidersResponse | undefined` so `providers` resolves to `string[]` and the `providers.map((p) => ...)` callback is no longer implicitly `any`; verify `./node_modules/.bin/tsc -p tsconfig.app.json --noEmit` reports no error at line 26 or 64
- [x] 1.2 Type the authorize response as `SsoAuthorizeResponse | undefined` before reading `authorize_url`, matching the cast pattern already used in `frontend/src/pages/settings/SettingsPage.tsx`; verify `tsc` reports no error at lines 39 and 42

## 2. Verification

- [x] 2.1 Run `pnpm build` (`tsc -b && vite build`) and confirm it exits 0 with no TypeScript errors
- [x] 2.2 Run `./node_modules/.bin/biome check --write .` and `pnpm test` and confirm both pass
