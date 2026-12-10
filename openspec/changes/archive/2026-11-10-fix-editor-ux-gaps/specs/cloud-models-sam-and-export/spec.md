## ADDED Requirements

### Requirement: Export quality and progress are honored

The export endpoint SHALL apply the requested compression quality for formats that support it. The frontend SHALL keep the export modal or an equivalent progress surface visible until the download completes, SHALL show progress or an indeterminate busy state during rendering, and SHALL report failure without silently closing.

#### Scenario: JPEG quality affects output

- **WHEN** a client exports JPEG with quality 85
- **THEN** the encoder MUST use quality 85 rather than a fixed default

#### Scenario: Export shows progress

- **WHEN** the user starts a 4x export
- **THEN** the interface MUST show an in-progress state until the file is ready or the request fails

#### Scenario: Export failure is visible

- **WHEN** the export request fails
- **THEN** the interface MUST show a localizable error and MUST NOT present the export as completed

### Requirement: Generated and mock results are visibly distinguished

The editor SHALL display whether generated candidates and selection results came from a real provider or from the mock fallback, including the provider and model when real, without exposing credentials. The distinction MUST be available wherever the result is consumed, not only in a transient message.

#### Scenario: Real generation shows provenance

- **WHEN** a configured cloud provider produces candidates
- **THEN** the candidate surface MUST show the provider and model that produced them

#### Scenario: Mock generation is labeled

- **WHEN** candidates are produced by the mock fallback
- **THEN** the candidate surface MUST label them as simulated and show the safe fallback reason
