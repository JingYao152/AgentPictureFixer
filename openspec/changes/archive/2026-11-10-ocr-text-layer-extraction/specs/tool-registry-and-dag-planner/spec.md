# tool-registry-and-dag-planner Delta

## ADDED Requirements

### Requirement: Text-extracting decomposition tool contract

The `decompose_layers` `ToolSpec` SHALL expose an optional boolean `include_text` parameter defaulting to `false`. The parameter MUST affect execution: when `true`, the worker SHALL run OCR text extraction as part of decomposition; when `false` or omitted, decomposition MUST keep its current cost and behavior. The planning model SHALL receive the parameter through the bound `ToolSpec` schema. When the planning model is unavailable, the deterministic planner SHALL map explicit text-extraction instructions, including "拆层并识别文字", "拆出文字层", and "decompose layers with OCR", to `decompose_layers` with `include_text=true`.

#### Scenario: Parameter defaults to false

- **WHEN** a client or planner inspects the `decompose_layers` schema
- **THEN** `include_text` MUST be present as an optional boolean defaulting to `false`.

#### Scenario: Parameter changes execution

- **WHEN** a decomposition request sets `include_text=true`
- **THEN** the worker MUST perform OCR text extraction and insert editable text layers
- **AND** the parameter MUST NOT be accepted and ignored.

#### Scenario: Deterministic planner recognizes text extraction

- **WHEN** the planning model is unavailable and the user asks to decompose layers while extracting text
- **THEN** the deterministic planner MUST produce a `decompose_layers` step with `include_text=true`
- **AND** a plain decomposition request without text wording MUST use `include_text=false`.

#### Scenario: Text layers remain editable

- **WHEN** OCR text layers are inserted by decomposition
- **THEN** they MUST be valid targets for the existing text-layer update tool
- **AND** updating their content, font family, font size, or font color MUST persist in the document.
