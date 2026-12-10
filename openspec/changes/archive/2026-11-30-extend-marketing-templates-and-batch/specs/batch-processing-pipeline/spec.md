# Delta Specification: `batch-processing-pipeline`

## ADDED Requirements

### Requirement: Marketing Template Pipeline Preset in Batch Studio

The Batch Studio UI (`/batch`) SHALL allow users to select any built-in or custom marketing template (or arrive via `/batch?templateId=<id>`) to prefill the batch job title and ordered `BatchStepSpec` pipeline steps before submitting `POST /api/batch-jobs`.

#### Scenario: Apply marketing template preset inside Batch Studio
- **WHEN** a user selects a marketing template in `/batch` (or navigates with `?templateId=<id>`)
- **THEN** the Batch Studio MUST populate the pipeline steps and job title from the template's `batch_steps` while still allowing the user to customize steps before starting the batch
