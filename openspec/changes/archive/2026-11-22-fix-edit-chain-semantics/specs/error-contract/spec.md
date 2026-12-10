# error-contract Delta

## ADDED Requirements

### Requirement: Selection quality failures carry stable codes

The system SHALL declare and emit two stable error codes for selection failures:

- `selection.empty`: a selection mask was produced or resolved but contains no non-zero alpha pixel.
- `selection.grounding_failed`: the configured vision-language model could not localize the described target, so a point-only segmenter could not be invoked.

Both codes SHALL be part of the error catalogue, SHALL carry structured parameters (at minimum the tool name; `selection.grounding_failed` SHALL also carry the original prompt), and SHALL be resolvable to localized frontend text.

#### Scenario: Empty mask surfaces as selection.empty
- **WHEN** a selection step produces an all-zero alpha mask
- **THEN** the tool run and plan MUST fail with `selection.empty` and the plan card MUST display a localized reason.

#### Scenario: Grounding failure surfaces as selection.grounding_failed
- **WHEN** the vision-language model cannot localize the described target
- **THEN** the tool run and plan MUST fail with `selection.grounding_failed` and include the original prompt in `params`.

#### Scenario: New codes are localized
- **WHEN** the resolved locale is `zh-CN` or `en`
- **THEN** both codes MUST render a localized message that tells the user to select the object manually or rephrase the request.
