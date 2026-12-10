# Delta Specification: `batch-processing-pipeline`

## ADDED Requirements

### Requirement: Modular Pipeline Configuration and Layout-Decoupled Progress Panel

Batch Studio SHALL encapsulate pipeline configuration in `BatchPipelineConfigSection` and keep `BatchProgressPanel` free of hardcoded parent grid column classes (`lg:col-span-5`), delegating grid layout sizing to `BatchStudioPage`.

#### Scenario: Mount BatchProgressPanel inside parent grid
- **WHEN** `BatchProgressPanel` is rendered without an explicit `className`
- **THEN** its root element MUST NOT hardcode `lg:col-span-5`, allowing the parent layout to control column span via `className`

### Requirement: Accessible Localized Thumbnail Removal in Batch Upload

The per-image remove button in `BatchUploadSection` SHALL use a localized `aria-label` (`batch.removeImage`) and become visible on keyboard focus (`focus-visible:opacity-100`).

#### Scenario: Focus thumbnail remove button with keyboard
- **WHEN** a user focuses a thumbnail remove button in `BatchUploadSection`
- **THEN** the button MUST display at full opacity (`focus-visible:opacity-100`) and expose a localized `aria-label` containing the file name
