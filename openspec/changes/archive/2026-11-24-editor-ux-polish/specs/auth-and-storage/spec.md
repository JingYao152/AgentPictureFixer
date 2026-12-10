# auth-and-storage Delta

## ADDED Requirements

### Requirement: Immutable Asset Binary Caching

Asset binaries SHALL be treated as immutable after upload because they are addressed by a generated asset id and never rewritten. Binary responses SHALL carry `Cache-Control: private, max-age=31536000, immutable` and a strong `ETag` derived from the stored bytes. Authorization SHALL still be enforced on every request, and a conditional request whose `If-None-Match` matches SHALL return 304 without reading or transferring the binary again.

#### Scenario: First read returns cache headers

- **WHEN** an authorized client requests an asset binary for the first time
- **THEN** the response MUST include the immutable `Cache-Control` directive and a strong `ETag`.

#### Scenario: Repeat read is validated cheaply

- **WHEN** the client repeats the request with the returned `ETag` in `If-None-Match`
- **THEN** the server MUST respond with 304 and MUST NOT retransmit the binary.

#### Scenario: Caching never bypasses ownership

- **WHEN** a client requests an asset owned by another user
- **THEN** the request MUST still be rejected regardless of cache headers or validators.
