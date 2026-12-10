## MODIFIED Requirements

### Requirement: Status copy appears only for abnormal or changing states

A healthy steady state SHALL NOT display status text. Status copy MAY appear when an operation is running, queued, degraded, or failed. When the realtime session event stream is disconnected or reconnecting, `TopNav` SHALL display a visible localized status pill rather than an unlabelled indicator alone.

#### Scenario: Healthy realtime connection

- **WHEN** the realtime event stream is connected and no task is running
- **THEN** the editor MUST NOT display a "connected" status label

#### Scenario: Degraded realtime connection

- **WHEN** the realtime event stream is disconnected
- **THEN** `TopNav` MUST display a visible localized disconnected status pill while keeping composer input non-destructive
