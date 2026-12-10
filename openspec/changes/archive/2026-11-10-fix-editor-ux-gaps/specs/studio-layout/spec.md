## ADDED Requirements

### Requirement: Plan card dismissal matches plan state

The plan review card SHALL offer a close action that dismisses a completed, failed, or cancelled plan without calling the cancel endpoint. The cancel action SHALL be available only for active plans (`pending_confirm`, `queued`, or `running`). Dismissing a terminal plan MUST NOT produce a cancel error.

#### Scenario: Close a completed plan

- **WHEN** the user closes a plan card whose plan is completed
- **THEN** the card MUST disappear without sending a cancel request and without showing an error

#### Scenario: Cancel an active plan

- **WHEN** the user cancels a plan that is pending confirmation or running
- **THEN** the cancel action MUST be available and MUST report the resulting plan state

#### Scenario: Terminal plan cannot be cancelled

- **WHEN** a plan has already failed or completed
- **THEN** no cancel action that produces an error MUST be presented

### Requirement: Empty states and dialogs follow the design system

Workspace empty states SHALL explain the next action and offer a primary control instead of rendering an empty grid. Destructive confirmations and alerts SHALL use the project's in-app dialog components rather than browser `alert` or `window.confirm`.

#### Scenario: Empty workspace guides the user

- **WHEN** the user has no sessions
- **THEN** the workspace MUST show an explanatory empty state with a create/upload action

#### Scenario: Delete confirmation uses in-app dialog

- **WHEN** the user deletes a session
- **THEN** the confirmation MUST use the in-app dialog styled with the design system, not `window.confirm`

#### Scenario: Error uses in-app surface

- **WHEN** an operation fails in the workspace
- **THEN** the error MUST be shown in the product's error surface rather than a browser `alert`
