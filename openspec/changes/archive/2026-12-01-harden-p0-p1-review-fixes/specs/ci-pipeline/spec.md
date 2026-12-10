## ADDED Requirements

### Requirement: Transitive Bundle Budget Guard and E2E Stack Timeouts
The bundle budget script SHALL trace transitive static ES imports from initial JS chunks with a scoped import regex and fail if no CSS stylesheet is found; Vite preview SHALL enforce `strictPort: true`; E2E stack checks SHALL apply request timeouts, support `E2E_REDIS_HOST`, and destroy Redis probe sockets immediately after receiving the first packet.

#### Scenario: Transitive static ONNX import or missing CSS fails bundle check
- **WHEN** an initial JS chunk transitively imports an `ort`/`onnxruntime`/`.wasm` module statically or `dist/index.html` lacks a stylesheet link
- **THEN** `check-bundle-budget.mjs` exits with a non-zero failure status
