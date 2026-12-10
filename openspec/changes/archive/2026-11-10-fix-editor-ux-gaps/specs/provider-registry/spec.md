## ADDED Requirements

### Requirement: Provider capabilities are visible in the editor

The editor SHALL consume the provider capability report and show, before the user starts a task, which visual tasks resolve to a real provider and which resolve only to the mock fallback. The display MUST NOT expose credentials and MUST remain available after the task starts.

#### Scenario: Mock-only tasks are disclosed before execution

- **WHEN** the editor loads and a visual task has no real provider configured
- **THEN** the interface MUST indicate that the task will use simulated output

#### Scenario: Real task is not mislabeled

- **WHEN** a task is served by a configured real provider
- **THEN** the interface MUST indicate that it is served by a real provider and MAY show the provider name

#### Scenario: Capability failure degrades safely

- **WHEN** the capability report cannot be fetched
- **THEN** the editor MUST continue to work and MUST NOT claim that mock results are real
