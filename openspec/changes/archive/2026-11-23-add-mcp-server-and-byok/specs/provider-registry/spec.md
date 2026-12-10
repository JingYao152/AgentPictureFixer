# provider-registry Specification — Delta

## ADDED Requirements

### Requirement: Per-User BYOK Provider Resolution
When resolving providers for a user's visual task or capability query (`GET /api/providers/capabilities`), `CloudAPIProvider` SHALL apply that user's saved BYOK profile and credentials first, falling back to global environment configuration only for fields the user has not overridden. One user's BYOK credentials MUST NEVER be used for another user's requests.

#### Scenario: User BYOK overrides global mock fallback
- **WHEN** the server has no global `FAL_API_KEY` configured, and User A saves a valid `fal` key with `profile="performance"`
- **THEN** `GET /api/providers/capabilities` and worker tasks for User A MUST resolve non-generation tasks to `fal`, while User B continues to see the global fallback.
