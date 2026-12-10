# auth-and-storage Specification — Delta

## ADDED Requirements

### Requirement: Personal Access Tokens for External Clients
The system SHALL provide `POST /api/auth/tokens`, `GET /api/auth/tokens`, and `DELETE /api/auth/tokens/{token_id}` allowing authenticated users to issue, list (prefix and metadata only), and revoke Personal Access Tokens (PATs). Tokens SHALL be stored as cryptographic hashes, returned in plaintext only once upon creation, and accepted via `Authorization: Bearer <token>` on API and MCP HTTP endpoints.

#### Scenario: Issue and authenticate with a Personal Access Token
- **WHEN** a user creates a PAT via `POST /api/auth/tokens` and sends `Authorization: Bearer <token>` to `GET /api/sessions`
- **THEN** the request MUST authenticate as that user, and revoking the token via `DELETE /api/auth/tokens/{token_id}` MUST immediately reject subsequent requests with HTTP 401.
