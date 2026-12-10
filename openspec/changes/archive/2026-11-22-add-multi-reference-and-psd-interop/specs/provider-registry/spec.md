# provider-registry Specification — Delta

## ADDED Requirements

### Requirement: Multi-Reference Image Conditioning Capability
`BaseVisionProvider` and task adapters SHALL declare whether each task supports `reference_images` (`supports_multi_reference`). `CloudAPIProvider` SHALL route requests carrying `reference_images` only to adapters declaring multi-reference support for that task, and `GET /api/providers/capabilities` SHALL expose `supports_multi_reference` per task.

#### Scenario: Capability report exposes multi-reference support
- **WHEN** a client queries `GET /api/providers/capabilities` with DashScope configured for `generate` and `inpaint`
- **THEN** the capability rows for `generate` and `inpaint` MUST report `supports_multi_reference: true`.
