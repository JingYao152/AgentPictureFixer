# Delta Specification: `deployment`

## MODIFIED Requirements

### Requirement: Production web image and reverse proxy

The repository SHALL provide `frontend/Dockerfile` that builds static assets with pnpm from `frontend/pnpm-lock.yaml` and serves them through nginx. The web container SHALL serve single-page application routes with an index fallback, proxy `/api/` with prefix precedence (`^~ /api/`) to the API service, disable response buffering and gzip compression on `/api/` for server-sent events, accept upload bodies up to the application's 20 MB limit, serve `.wasm` assets with `application/wasm` MIME type, immutable static caching, and `404` on missing paths (never falling back to `index.html`), and enable gzip compression for static text and `application/wasm` assets.

#### Scenario: SPA deep link resolves

- **WHEN** a client requests a client-side route such as `/editor/<session_id>` directly
- **THEN** the web server MUST return the application's `index.html`.

#### Scenario: API requests reach the backend

- **WHEN** a client requests `/api/health` through the web port
- **THEN** the request MUST be forwarded to the API service and return its response.

#### Scenario: Event stream is not buffered

- **WHEN** a client subscribes to a session event stream through the web port with `Accept-Encoding: gzip`
- **THEN** events MUST be delivered incrementally as they are published
- **AND** the proxy MUST NOT wait for the stream to finish or apply `Content-Encoding: gzip` before forwarding.

#### Scenario: Upload boundary matches the application

- **WHEN** a client uploads an image at the application's 20 MB limit through the web port
- **THEN** the request MUST reach the API and be evaluated by the application's own size validation.

#### Scenario: ONNX Runtime WASM assets are served with wasm MIME, immutable caching, and gzip

- **WHEN** a client requests a built `.wasm` asset under `/assets/` with `Accept-Encoding: gzip`
- **THEN** nginx MUST serve the asset with `Content-Type: application/wasm`, `Content-Encoding: gzip`, `Vary: Accept-Encoding`, and `Cache-Control` containing `public` and `immutable`
- **AND** requesting a nonexistent `.wasm` path MUST return `404` rather than `index.html`.
