## ADDED Requirements

### Requirement: Brand Kit Style and Logo Consistency in Batch Processing Pipeline
`BatchJob` (migration `0015_brand_kit_and_batch_logo.py`) and batch schemas SHALL persist `brand_kit_id` (`ON DELETE SET NULL`) and `apply_brand_logo: Boolean` (`NOT NULL`, `server_default=false`). `batch_svc.run_batch_job` SHALL filter stale `reference_asset_ids`, append `brand_kit.style_prompt` to `replace_background`, and composite `logo_asset_id` when `apply_brand_logo=true`.

#### Scenario: Batch job applies Brand Kit style prompt and optional logo consistently
- **WHEN** an authenticated user submits a `BatchJob` with `brand_kit_id` (`style_prompt="Nordic pastel daylight aesthetic"`) and `apply_brand_logo=true`
- **THEN** `batch_jobs` MUST persist both `brand_kit_id` and `apply_brand_logo=true`, every processed item MUST receive the style prompt appended to `replace_background`, and succeeded outputs MUST composite the brand logo.

#### Scenario: Batch job rejects unowned Brand Kit
- **WHEN** a client submits `POST /api/batch-jobs` referencing a `brand_kit_id` that does not exist or belongs to another user
- **THEN** the API MUST reject the request with `404` and error code `brand_kit.not_found`.
