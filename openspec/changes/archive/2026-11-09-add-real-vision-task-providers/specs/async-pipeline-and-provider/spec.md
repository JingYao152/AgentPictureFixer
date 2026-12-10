# async-pipeline-and-provider Delta

## ADDED Requirements

### Requirement: Prompt-guided and point-guided segmentation

The segmentation contract SHALL accept an optional text prompt together with zero or more positive and negative click points. A provider that supports prompt-guided segmentation MUST use the prompt to isolate the described region; a provider that does not support prompts MUST reject a prompt-only request with a safe error so the task router can try the next provider. Segmented masks MUST be returned as 8-bit alpha PNG at the source image resolution.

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

### Requirement: Composed layer decomposition

The `decompose_layers` operation SHALL return both a subject cutout and a repaired background image at the source resolution. A provider that implements decomposition by composition MUST execute each component operation against its real upstreams and MUST NOT return mock-synthesized layers. The repaired background MUST NOT retain opaque pixels covered by the subject mask.

#### Scenario: Subject and background are returned

- **WHEN** decomposition is requested for an image
- **THEN** the result MUST contain both `subject` and `background` image byte payloads.

#### Scenario: Background repair removes the subject

- **WHEN** the subject cutout covers a region of the source image
- **THEN** the returned background MUST fill that region from surrounding pixels rather than leave the subject visible.

#### Scenario: Composition failure fails the task

- **WHEN** either the cutout or the background repair fails
- **THEN** the decomposition MUST fail rather than return a partial or mock result.
