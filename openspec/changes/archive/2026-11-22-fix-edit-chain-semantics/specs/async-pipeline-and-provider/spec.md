# async-pipeline-and-provider Delta

## MODIFIED Requirements

### Requirement: Task-level execution guarantees
For every asynchronous visual task, the worker SHALL record which provider produced the result, map upstream progress into the existing 0–100% progress channel, apply a configured timeout and bounded retry policy, and surface a stable error code when the task fails. A task failure MUST NOT be reported as success.

The per-tool deadline SHALL be large enough to cover the selected provider's worst-case retry budget: `timeout × (max_retries + 1)` plus retry backoff plus local processing headroom. A deadline that can expire before the provider finishes its final permitted attempt is a configuration defect and MUST be rejected by a configuration test.

#### Scenario: Provider provenance is recorded
- **WHEN** an asynchronous visual task completes
- **THEN** the tool run MUST record the provider and model that produced the result without exposing credentials.

#### Scenario: Upstream timeout
- **WHEN** a provider call exceeds the configured timeout
- **THEN** the task MUST fail with a timeout error code and the plan MUST follow its existing failure path.

#### Scenario: No silent mock success
- **WHEN** a real provider is configured for a task but the call fails and mock fallback is disabled
- **THEN** the task MUST fail rather than return a mock result.

#### Scenario: Progress reflects upstream stages
- **WHEN** a provider reports intermediate stages for a task
- **THEN** the worker MUST publish monotonically non-decreasing progress values between 0 and 100.

#### Scenario: Retry budget fits before the deadline
- **WHEN** a selection-editing task is configured with a provider timeout and retry count
- **THEN** the task's configured deadline MUST exceed the full retry budget plus backoff and local processing, so a transient upstream timeout can still complete or fail cleanly within the deadline.

#### Scenario: A transient timeout is not reported as a job deadline
- **WHEN** a provider's first attempt times out and its retry succeeds within the full retry budget
- **THEN** the task MUST complete successfully rather than fail with a job deadline error.

### Requirement: Prompt-guided and point-guided segmentation

The segmentation contract SHALL accept an optional text prompt together with zero or more positive and negative click points. A provider that supports prompt-guided segmentation MUST use the prompt to isolate the described region; a provider that does not support prompts MUST reject a prompt-only request with a safe error so the task router can try the next provider. Segmented masks MUST be returned as 8-bit alpha PNG at the source image resolution.

A mask whose alpha channel contains no non-zero pixel represents no selected region. The system MUST NOT treat such a mask as a valid selection: it MUST fail with the stable `selection.empty` error before committing the selection or calling a downstream provider. It MUST NOT convert an empty mask into a full-image selection.

#### Scenario: Prompt-guided mask

- **WHEN** segmentation is requested with a text prompt and no points
- **THEN** the provider MUST return a mask isolating the described region at source resolution.

#### Scenario: Points and prompt combined

- **WHEN** segmentation is requested with both points and a prompt
- **THEN** the provider MUST use both hints in the same request.

#### Scenario: Prompt unsupported

- **WHEN** the selected provider cannot honor a prompt
- **THEN** the request MUST fail with a safe error and MUST NOT return a placeholder mask.

#### Scenario: Mask normalization

- **WHEN** an upstream returns a mask in any supported format
- **THEN** the system MUST normalize it to an 8-bit alpha PNG matching the source dimensions.

#### Scenario: Empty mask is rejected

- **WHEN** a segmentation provider returns a mask whose alpha is zero at every pixel
- **THEN** the selection step MUST fail with `selection.empty` and MUST NOT commit the selection or enqueue the downstream edit.

## ADDED Requirements

### Requirement: Mask consumers read the alpha channel

Every component that consumes a selection mask for compositing or provider input SHALL interpret the mask through its alpha channel, not its RGB luminance. A mask encoded as white RGB with a sparse alpha channel MUST affect only the pixels where alpha is non-zero. A mask consumer MUST NOT interpret an all-zero alpha mask as "select the whole image".

#### Scenario: Alpha-encoded mask limits the composited region

- **WHEN** an inpaint provider returns a replacement image and the mask has non-zero alpha only inside a small rectangle
- **THEN** the composited output MUST keep the original pixels outside that rectangle unchanged.

#### Scenario: Empty alpha mask leaves the image unchanged

- **WHEN** the mask alpha is zero at every pixel
- **THEN** the composited output MUST equal the original image and the task MUST NOT report a successful edit.

#### Scenario: RGB white does not select the image

- **WHEN** the mask has white RGB values and an alpha channel that selects only part of the image
- **THEN** the consumer MUST use the alpha channel and MUST NOT replace the entire image.

### Requirement: Background repair blends the subject boundary

The repaired background produced by layer decomposition SHALL cover the subject region and SHALL NOT leave opaque subject pixels, dark holes, or hard seams at the subject boundary. When the subject mask is dilated or feathered for repair, the returned subject cutout and background MUST remain registered to the same source coordinates.

#### Scenario: No dark hole remains around the subject

- **WHEN** decomposition removes a subject from a textured background
- **THEN** the returned background MUST fill the subject footprint with surrounding content and MUST NOT expose a black or near-black void at the boundary.

#### Scenario: Subject and background stay aligned

- **WHEN** the repair mask is dilated before inpainting
- **THEN** the returned subject and background MUST use the original source dimensions and the same coordinate origin.
