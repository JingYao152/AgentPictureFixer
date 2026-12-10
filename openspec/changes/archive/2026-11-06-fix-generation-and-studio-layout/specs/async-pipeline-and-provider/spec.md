## ADDED Requirements

### Requirement: Editor generation uses the active session
The editor SHALL submit nonempty prompts to the active authenticated session's generation endpoint, show actual task status and display persisted generated assets as candidates.

#### Scenario: Submit a prompt
- **WHEN** a user submits a prompt in an active session
- **THEN** the editor MUST enqueue generation for that session and show real task progress and resulting candidate assets.

#### Scenario: Task failure
- **WHEN** session creation, generation submission or the background task fails
- **THEN** the editor MUST show an actionable error and allow retry without presenting fabricated candidates.

#### Scenario: Select a candidate
- **WHEN** the user selects a generated candidate
- **THEN** the editor MUST apply the actual candidate to the session canvas and persist the selection.
