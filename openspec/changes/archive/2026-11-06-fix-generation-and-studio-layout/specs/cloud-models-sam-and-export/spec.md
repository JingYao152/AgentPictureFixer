## ADDED Requirements

### Requirement: Generation provenance is visible
The system SHALL distinguish cloud-generated results from mock fallback results in the editor without exposing credentials.

#### Scenario: Cloud generation succeeds
- **WHEN** the configured cloud provider produces candidates
- **THEN** the editor MUST identify the results as cloud-generated.

#### Scenario: Mock fallback occurs
- **WHEN** credentials are absent or the cloud request fails and mock fallback is used
- **THEN** the editor MUST disclose that the results are simulated and communicate the reason without exposing secrets.
