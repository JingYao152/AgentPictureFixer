## ADDED Requirements

### Requirement: Verification Feedback Bubble and Suggestion Chips
The `AgentBar` conversation drawer SHALL render `verify` role messages with a distinct verification status indicator (passed, refined, or needs action) and up to 3 clickable suggestion chips derived from `meta.suggestions`. Clicking a suggestion chip SHALL submit that suggestion as the next conversational turn (or trigger revert when the chip represents undoing the change).

#### Scenario: Verification bubble displays summary and suggestion chips
- **WHEN** a `verify` message arrives with a summary and two suggestion chips
- **THEN** the conversation drawer MUST display the summary and render both chips as clickable actions without exposing internal tool names.

#### Scenario: Clicking a suggestion chip submits a follow-up turn
- **WHEN** the user clicks a suggestion chip inside a verification bubble
- **THEN** the client MUST submit the chip's action as a new turn in the active conversation thread.
