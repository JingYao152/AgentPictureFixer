# app-routing Specification

## Purpose

Defines the client-side route topology of the studio application shell and the access-control guards that govern navigation between the authentication center, project workspace, canvas editor, and account settings.

## Requirements

### Requirement: Multi-Page Client Routing & Route Guards
The frontend application SHALL implement client-side routing using `react-router` separating the application into four dedicated views:
1. `/login`, `/register`, `/reset-password`: Unified Apple-style authentication center (`AuthPage.tsx`).
2. `/workspace`: Project gallery and creation hub (`WorkspacePage.tsx`) supporting quick text-to-image prompts, local image drag-and-drop upload, and session cards management.
3. `/editor/:sessionId`: Dedicated multi-layer canvas editor (`StudioEditorPage.tsx`), loading the session by URL parameter without modal overlays or forced session recreation.
4. `/settings`: Account profile, connected SSO accounts, and security settings (`SettingsPage.tsx`).
5. `/`: Root route automatically redirecting authenticated users to `/workspace` and unauthenticated visitors to `/login`.

The system SHALL enforce access control via two route guards:
- `AuthGuard`: Verifies active session via `GET /api/auth/me`. Renders skeleton loading state during validation, redirects 401 responses to `/login?redirect=...`.
- `GuestGuard`: Redirects already authenticated users away from auth pages to `/workspace` or the redirect parameter destination.

#### Scenario: Unauthenticated visitor accessing protected workspace
- **WHEN** an unauthenticated visitor navigates to `/workspace` or `/editor/:sessionId`
- **THEN** `AuthGuard` MUST intercept the navigation and redirect the browser to `/login` preserving the return path in query parameters.

#### Scenario: Authenticated user visiting auth center
- **WHEN** an authenticated user navigates to `/login`
- **THEN** `GuestGuard` MUST redirect the user to `/workspace`.

#### Scenario: Deep link direct editor navigation
- **WHEN** an authenticated user navigates directly to `/editor/123e4567-e89b-12d3-a456-426614174000`
- **THEN** the application MUST load and mount `StudioEditorPage` with `sessionId` from route parameters without creating duplicate sessions.
