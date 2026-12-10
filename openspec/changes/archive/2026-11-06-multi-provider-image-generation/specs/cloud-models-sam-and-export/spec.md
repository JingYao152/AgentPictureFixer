## MODIFIED Requirements

### Requirement: Generation provenance is visible
The system SHALL distinguish cloud-generated results from mock fallback results in the editor without exposing credentials. Cloud results SHALL identify the provider and model that produced them.

#### Scenario: Cloud generation succeeds
- **WHEN** a configured cloud provider produces candidates
- **THEN** the editor MUST identify the results as cloud-generated and display the provider and model name.

#### Scenario: Mock fallback occurs
- **WHEN** credentials are absent or every configured provider fails and mock fallback is used
- **THEN** the editor MUST disclose that the results are simulated and communicate the reason without exposing secrets.
