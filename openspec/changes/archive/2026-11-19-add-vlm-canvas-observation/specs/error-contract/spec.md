## ADDED Requirements

### Requirement: Selection Required Error Code
The error catalogue SHALL declare `selection.required` for requests that invoke a selection-consuming editing tool without an explicit mask asset or an active committed selection on the current revision, and the frontend locale catalogues SHALL provide localized messages for `selection.required`.

#### Scenario: Missing selection emits selection.required
- **WHEN** a client dispatches `erase_selection` or `replace_selection` without a mask and without an active selection
- **THEN** the API MUST return HTTP 422 with `error_code: "selection.required"` and the frontend MUST resolve it to a localized message.
