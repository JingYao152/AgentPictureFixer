## MODIFIED Requirements

### Requirement: Transitive Bundle Budget Guard and E2E Stack Timeouts
`frontend/scripts/check-bundle-budget.mjs` SHALL parse all static ES import forms—including minified Rollup named (`import{a as b}from"./..."`), default, namespace, mixed, and side-effect imports—across initial JS chunks and recursively trace their transitive static ES import graph to block any `ort`/`onnxruntime`/`.wasm` leaks without flagging Vite dynamic-import metadata, and SHALL assert that entry CSS stylesheets are present and non-empty. `frontend/vite.config.ts` SHALL set `preview.strictPort: true`, and `frontend/e2e/stack.ts` SHALL bound probes with `AbortSignal.timeout`, honor `E2E_REDIS_HOST`, and tear down sockets immediately.

#### Scenario: Transitive static ONNX import or missing CSS fails bundle check
- **WHEN** an initial JS chunk transitively imports an `ort`/`onnxruntime`/`.wasm` module statically or `dist/index.html` lacks a stylesheet link
- **THEN** `check-bundle-budget.mjs` exits with a non-zero failure status

#### Scenario: Minified Rollup named transitive ONNX import fails the bundle guard
- **WHEN** an initial JS chunk contains a minified named import `import{a as b}from"./helper.js"` and `helper.js` contains `import{c}from"./ort-web.js"`
- **THEN** `pnpm check:bundle` MUST detect the transitive static ONNX leak and exit with a non-zero status code.
