# byok-provider-settings Specification

## Purpose

Allows authenticated users to configure their own vision and planner API keys (BYOK) and select provider routing profiles in Settings, with encrypted storage at rest and masked readback.

## Requirements

### Requirement: Encrypted Per-User Provider Credentials and Profile
The system SHALL provide `GET /api/providers/settings` and `PUT /api/providers/settings` allowing each authenticated user to select a preferred `profile` (`budget`, `performance`, `custom`) and store per-provider credentials (`dashscope`, `fal`, `nvidia`, `openai`) encrypted at rest using a key derived from the server secret.

#### Scenario: Save encrypted BYOK credentials
- **WHEN** an authenticated user submits a DashScope API key and `profile="budget"` to `PUT /api/providers/settings`
- **THEN** the backend MUST encrypt the key before persisting to PostgreSQL and MUST NOT store or log the plaintext secret.

### Requirement: Credential Masking and Connectivity Verification
`GET /api/providers/settings` SHALL never return plaintext API keys, returning only `has_key` booleans and masked suffixes (e.g., `sk-****1234`). The system SHALL provide `POST /api/providers/settings/test` to verify connectivity for a configured provider without exposing stored secrets.

#### Scenario: Read back masked provider settings
- **WHEN** a user with a saved key requests `GET /api/providers/settings`
- **THEN** the response MUST return `has_key: true` and a masked preview while omitting the full secret.

### Requirement: Settings UI for BYOK and MCP Tokens
`SettingsPage` SHALL render an **AI Providers & BYOK** section (profile selector, masked key inputs, clear/save actions, and connectivity test) and an **MCP Access Tokens** section (create token with one-time copy, list active tokens, revoke token, and copy ready-to-use MCP client JSON config).

#### Scenario: Create and copy MCP configuration in Settings
- **WHEN** a user creates a new MCP Personal Access Token in `SettingsPage`
- **THEN** the UI MUST display the plaintext token once for copying alongside a pre-filled MCP client configuration snippet.
