# deployment Delta

## Purpose

Provide a reproducible, single-command deployment of the API, asynchronous worker, and web client on any Docker host, without requiring a local Python or Node toolchain, while preserving the existing development workflow and keeping credentials out of images.

## ADDED Requirements

### Requirement: Production backend image

The repository SHALL provide `backend/Dockerfile` that builds a runnable API and worker image from `backend/pyproject.toml` and `backend/uv.lock` on Python 3.13. The image SHALL include the libvips runtime required by `pyvips` and CJK fonts required by text export, SHALL run the application as a non-root user, and SHALL expose port 8000. The same image SHALL support both the API server command and the ARQ worker command.

#### Scenario: Runtime dependencies are present

- **WHEN** the backend image is built and started
- **THEN** `python -c "import pyvips"` MUST succeed inside the container
- **AND** `fc-list :lang=zh` MUST list at least one installed font.

#### Scenario: Application runs as non-root

- **WHEN** the backend image is inspected at runtime
- **THEN** the effective user ID MUST NOT be `0`.

#### Scenario: One image serves both processes

- **WHEN** the stack starts
- **THEN** the API and worker containers MUST use the same backend image with different commands
- **AND** both MUST become healthy.

#### Scenario: Build context excludes local state

- **WHEN** the backend image is built
- **THEN** the image MUST NOT contain a `.env` file, a local `.venv`, local `storage/` contents, or test caches.

### Requirement: Production web image and reverse proxy

The repository SHALL provide `frontend/Dockerfile` that builds static assets with pnpm from `frontend/pnpm-lock.yaml` and serves them through nginx. The web container SHALL serve single-page application routes with an index fallback, proxy `/api/` to the API service, disable response buffering and extend the read timeout for server-sent events, and accept upload bodies up to the application's 20 MB limit.

#### Scenario: SPA deep link resolves

- **WHEN** a client requests a client-side route such as `/editor/<session_id>` directly
- **THEN** the web server MUST return the application's `index.html`.

#### Scenario: API requests reach the backend

- **WHEN** a client requests `/api/health` through the web port
- **THEN** the request MUST be forwarded to the API service and return its response.

#### Scenario: Event stream is not buffered

- **WHEN** a client subscribes to a session event stream through the web port
- **THEN** events MUST be delivered incrementally as they are published
- **AND** the proxy MUST NOT wait for the stream to finish before forwarding.

#### Scenario: Upload boundary matches the application

- **WHEN** a client uploads an image at the application's 20 MB limit through the web port
- **THEN** the request MUST reach the API and be evaluated by the application's own size validation.

### Requirement: Full-stack compose profile

`docker-compose.yml` SHALL include an `app` profile containing `migrate`, `api`, `worker`, and `web` services in addition to the existing infrastructure services. Running `docker compose --profile app up -d` SHALL start the complete stack, while running `docker compose up -d` without a profile SHALL continue to start only infrastructure.

#### Scenario: Complete stack starts with the app profile

- **WHEN** an operator runs `docker compose --profile app up -d`
- **THEN** Postgres, Redis, migration, API, worker, and web services MUST start
- **AND** the application MUST be reachable through the web port.

#### Scenario: Infrastructure-only workflow is unchanged

- **WHEN** an operator runs `docker compose up -d` without a profile
- **THEN** only Postgres, Redis, and the storage service MUST start
- **AND** no API, worker, migration, or web container MUST be created.

#### Scenario: Migration gates application startup

- **WHEN** the migration service has not completed successfully
- **THEN** the API and worker MUST NOT start.

### Requirement: Configuration and secret handling

Deployment configuration SHALL be supplied through environment variables documented in a root `.env.example`. Container images SHALL NOT contain environment files or provider credentials. When `ENV=production`, the application SHALL refuse to start if `SECRET_KEY` equals the built-in default value, and authentication cookies SHALL be marked `Secure`.

#### Scenario: Production rejects the default secret

- **WHEN** `ENV=production` and `SECRET_KEY` is left at the built-in default
- **THEN** the API and worker MUST fail to start with a readable error naming `SECRET_KEY`.

#### Scenario: Production accepts an explicit secret

- **WHEN** `ENV=production` and `SECRET_KEY` is set to a non-default value
- **THEN** the API and worker MUST start normally.

#### Scenario: Production cookies are secure

- **WHEN** a user authenticates through a production deployment
- **THEN** the authentication cookie MUST be `HttpOnly`, `SameSite=Lax`, and `Secure`.

#### Scenario: Credentials enter at runtime

- **WHEN** the images are built
- **THEN** no provider API key, database password, or JWT secret MUST be present in the image content.

### Requirement: Persistent data volumes

Postgres data, Redis append-only data, and local object storage SHALL be stored in named volumes so that container recreation and `docker compose down` preserve users, sessions, revisions, and assets. Removing volumes SHALL require the explicit destructive command `docker compose down -v`, which the deployment documentation identifies as a full reset.

#### Scenario: Restart preserves application data

- **WHEN** the API, worker, and web containers are recreated without removing volumes
- **THEN** previously registered users, sessions, revisions, and assets MUST remain accessible.

#### Scenario: Down and up preserves application data

- **WHEN** the stack is stopped with `docker compose --profile app down` and started again
- **THEN** application data MUST remain accessible.

#### Scenario: Volume removal resets the stack

- **WHEN** the operator runs `docker compose --profile app down -v`
- **THEN** the next start MUST begin with an empty database and empty local storage.

### Requirement: Health checks and schema migration

The stack SHALL provide health checks for the API at `/api/health`, for the worker through `arq --check`, and for the web server at `/`. The worker SHALL publish a health heartbeat at an interval no longer than 60 seconds. A one-shot migration service SHALL apply `alembic upgrade head` before the API and worker start, and re-running the stack SHALL be idempotent.

#### Scenario: All application services report healthy

- **WHEN** the app profile has finished starting
- **THEN** `docker compose --profile app ps` MUST report the API, worker, and web services as healthy.

#### Scenario: Fresh database is migrated

- **WHEN** the stack starts against an empty database volume
- **THEN** the migration service MUST create the current schema before the API accepts traffic
- **AND** user registration MUST succeed.

#### Scenario: Repeated startup is idempotent

- **WHEN** the stack is restarted against an already migrated database
- **THEN** the migration service MUST exit successfully without duplicating schema changes.

#### Scenario: Worker health is observable

- **WHEN** the worker has been running for at least 60 seconds
- **THEN** `arq --check app.worker.worker.WorkerSettings` MUST return a successful exit status.

### Requirement: Deployment documentation

The repository SHALL provide `docs/deployment.md` covering prerequisites, quickstart, required environment variables, health and log commands, migration and rollback, destructive volume reset, the HTTPS requirement for non-localhost production, and the fact that vision models are cloud-hosted and require no GPU or model volume. The document SHALL be sufficient for an operator to go from a fresh clone to a working login page on localhost.

#### Scenario: Fresh operator reaches a running stack

- **WHEN** an operator with Docker and Docker Compose follows the deployment document on a fresh clone
- **THEN** they MUST reach the login page through the documented web URL
- **AND** they MUST be able to register and create a session.

#### Scenario: Production TLS requirement is stated

- **WHEN** an operator plans a non-localhost deployment with `ENV=production`
- **THEN** the documentation MUST state that HTTPS is required for secure-cookie authentication to work.

### Requirement: Development workflow preservation

Existing development recipes and local services SHALL remain available and unchanged in behavior. The full-stack deployment commands SHALL be additive.

#### Scenario: Existing recipes remain available

- **WHEN** an operator runs `just --list`
- **THEN** `dev-backend`, `dev-frontend`, `infra-up`, and the existing test recipes MUST still be listed
- **AND** the new `up`, `down`, `logs`, and `ps` recipes MUST also be listed.

#### Scenario: Infrastructure recipe starts only infrastructure

- **WHEN** an operator runs `just infra-up`
- **THEN** only the infrastructure services MUST start
- **AND** the local development servers MUST remain the operator's responsibility.
