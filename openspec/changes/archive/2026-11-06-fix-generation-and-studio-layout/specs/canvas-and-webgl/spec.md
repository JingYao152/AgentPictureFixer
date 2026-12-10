## ADDED Requirements

### Requirement: Efficient responsive workspace
The workspace SHALL make effective use of available canvas space while keeping its existing floating tools, inspector, navigation and generation controls accessible.

#### Scenario: Fit canvas around controls
- **WHEN** the workspace opens or its dimensions change
- **THEN** the canvas fit operation MUST use the available unobscured workspace, keeping the document and essential controls visible.

#### Scenario: Smaller viewport
- **WHEN** the editor is displayed in a smaller viewport
- **THEN** essential controls MUST remain reachable without overlapping the prompt or making the canvas unusable.
