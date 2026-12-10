# Delta Specification: `workspace-scaffold`

## ADDED Requirements

### Requirement: Generic Showcase Sample Selection Without Secondary Lookup

`WorkspaceShowcaseSection` SHALL accept a generic item type `<T extends ShowcaseSampleItem>` and pass the exact `T` instance to `onLaunchSample`, eliminating secondary array lookups in `WorkspacePage`.

#### Scenario: Launch curated showcase sample
- **WHEN** a user clicks a sample card in `WorkspaceShowcaseSection`
- **THEN** `onLaunchSample` MUST receive the exact typed sample object from `samples` directly
