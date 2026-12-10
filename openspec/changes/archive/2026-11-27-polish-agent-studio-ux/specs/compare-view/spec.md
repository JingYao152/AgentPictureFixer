## MODIFIED Requirements

### Requirement: Compare the Latest Committed Edit

The editor SHALL offer a persistent left/right Split View comparing any chosen prior revision of the session on the left against the current committed revision on the right, defaulting to the immediate parent of the current committed revision and providing a quick preset for Revision 0 (original) as well as selection from session revisions or Agent trace revision chips. Both sides MUST identify their respective revision numbers. The existing hold-to-compare control SHALL continue to reveal Revision 0 while held.

#### Scenario: Open the comparison after refreshing
- **WHEN** the user commits a color adjustment, reloads the session, and opens the split view
- **THEN** the left side MUST render the parent revision and the right side MUST render the latest revision

#### Scenario: Open the comparison against original Revision 0 or parent
- **WHEN** the session has multiple committed revisions and the user opens Split View or selects Revision 0 from the comparison selector (or clicks a revision pill in an Agent trace)
- **THEN** the left side MUST render the chosen historical revision snapshot and the right side MUST render the current committed revision.

#### Scenario: No preceding revision
- **WHEN** the current revision has no parent and no earlier revision exists
- **THEN** the split comparison control MUST indicate that a preceding version is unavailable.

#### Scenario: Read failure
- **WHEN** the chosen comparison revision or its required image cannot be read
- **THEN** the editor MUST show a comparison load failure and let the user return to the current canvas.
