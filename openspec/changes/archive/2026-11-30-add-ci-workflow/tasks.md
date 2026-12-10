# Tasks: GitHub Actions CI Quality Gate

## 1. Workflow Implementation

- [x] 1.1 Create `.github/workflows/ci.yml` with `backend-verify`, `frontend-verify`, and `docker-validate` jobs, and verify YAML syntax:
  `cd backend && uv run python -c "import yaml; data = yaml.safe_load(open('../.github/workflows/ci.yml')); assert set(data['jobs']) == {'backend-verify', 'frontend-verify', 'docker-validate'}"`

## 2. Local Verification

- [x] 2.1 Run the exact backend OpenAPI drift check locally:
  `cd backend && uv run python -c "import json; from app.main import app; open('/tmp/openapi.generated.json', 'w').write(json.dumps(app.openapi(), indent=2))" && diff -u openapi.json /tmp/openapi.generated.json`
- [x] 2.2 Validate Compose configuration, frontend build, full local checks, and OpenSpec:
  `docker compose --profile app config --quiet && just check && cd frontend && pnpm build && cd .. && openspec validate add-ci-workflow`
