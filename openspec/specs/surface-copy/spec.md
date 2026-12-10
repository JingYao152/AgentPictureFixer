# surface-copy Specification

## Purpose

Defines what text may appear on each studio surface: the interface speaks only where a decision, a state, or a failure needs words, and every visible string comes from the active language catalogue.

## Requirements

### Requirement: Primary surfaces carry no slogan or explanatory copy

The authentication, workspace, and settings surfaces SHALL NOT display aspirational taglines, product descriptors, or descriptive paragraphs beneath headings. A surface SHALL communicate its purpose through its controls, hierarchy, and default state instead of prose.

#### Scenario: Authentication surface

- **WHEN** an unauthenticated user opens the sign-in surface
- **THEN** the surface MUST show the product name, the form controls, and the provider actions
- **THEN** it MUST NOT show a marketing tagline or a sentence describing the product

#### Scenario: Workspace entry surfaces

- **WHEN** the workspace renders the generation and upload entries
- **THEN** each entry MUST be identifiable by its control and placeholder
- **THEN** neither entry MUST show a descriptive paragraph explaining what it does

#### Scenario: Settings groups

- **WHEN** the settings surface renders an appearance, language, profile, security, or sign-out group
- **THEN** the group MUST show its heading and control only
- **THEN** it MUST NOT show a sentence restating the heading

### Requirement: Visible copy is limited to decisions and state

Every visible string SHALL belong to one of these purposes: a control label, an input placeholder, progress or status of a changing operation, an error and its recovery action, a destructive confirmation, or an input limit. Text that only explains what the layout already makes evident SHALL be removed.

#### Scenario: Empty project list

- **WHEN** the user has no editing projects
- **THEN** the workspace MUST render the primary creation control and an empty grid
- **THEN** it MUST NOT render a paragraph instructing the user to type a prompt or drop an image

#### Scenario: No layer selected

- **WHEN** the inspector has no selected layer and no layer exists
- **THEN** the inspector MUST indicate the empty state without instructing the user to click the canvas

### Requirement: Secondary metadata stays out of the default view

The default view SHALL NOT display counts, execution-mode classifications, internal tool identifiers, raw English backend tool descriptions when a localized label exists, or layer role tags. These values MAY appear only inside a tooltip or an explicitly opened detail view.

#### Scenario: Project list heading

- **WHEN** the workspace renders the recent projects section
- **THEN** the heading MUST NOT include a project count badge

#### Scenario: Layers tab label

- **WHEN** the inspector renders the layers tab
- **THEN** the tab label MUST be a name only and MUST NOT include the layer total

#### Scenario: Plan review

- **WHEN** a pending plan is shown for confirmation
- **THEN** each step MUST show its localized human-readable action title and concise key parameter summary in the active interface language
- **THEN** the step MUST NOT show an execution-mode badge, the internal tool identifier, or an unlocalized English backend tool description in the default view

#### Scenario: Candidate drawer

- **WHEN** generated candidates are available
- **THEN** the drawer heading MUST be a name only and MUST NOT include the candidate total

### Requirement: No copy for unimplemented behavior

A control SHALL NOT advertise a shortcut, capability, or status that the application does not provide.

#### Scenario: Tool without a keyboard binding

- **WHEN** a toolbox tool has no active keyboard binding
- **THEN** its tooltip MUST show only the tool name
- **THEN** it MUST NOT show a shortcut character

### Requirement: Errors, limits, labels, and destructive confirmations are preserved

Simplification SHALL NOT remove visible input labels, error and recovery messages, upload constraints, or destructive confirmations.

#### Scenario: Upload constraints remain visible

- **WHEN** the upload entry renders
- **THEN** it MUST state the accepted image formats and the size limit before the user selects a file

#### Scenario: Destructive action still confirms

- **WHEN** the user requests deletion of a project
- **THEN** the application MUST ask for confirmation before deleting it

### Requirement: All visible copy resolves from the active catalogue

Every user-facing string, including product names, default titles, placeholders, empty states, and tooltips, SHALL resolve from the active `en` or `zh-CN` catalogue. The interface SHALL NOT render a raw catalogue key, and a reference to a key absent from the catalogues SHALL fail the frontend type check.

#### Scenario: Export scale labels

- **WHEN** the export surface renders the resolution options
- **THEN** each option MUST show its localized label
- **THEN** no option MUST show a raw catalogue key

#### Scenario: Missing key is caught before runtime

- **WHEN** a component references a catalogue key that exists in neither locale
- **THEN** the frontend type check MUST fail

### Requirement: Status copy appears only for abnormal or changing states

A healthy steady state SHALL NOT display status text. Status copy MAY appear when an operation is running, queued, degraded, or failed. When the realtime session event stream is disconnected or reconnecting, `TopNav` SHALL display a visible localized status pill rather than an unlabelled indicator alone.

#### Scenario: Healthy realtime connection

- **WHEN** the realtime event stream is connected and no task is running
- **THEN** the editor MUST NOT display a "connected" status label

#### Scenario: Degraded realtime connection

- **WHEN** the realtime event stream is disconnected
- **THEN** `TopNav` MUST display a visible localized disconnected status pill while keeping composer input non-destructive

### Requirement: Provider capability labels use static capability nouns

Provider capability disclosures SHALL name each vision task using a static capability noun (for example, "图像生成", "分割抠图", "超分放大" in `zh-CN`) rather than progressive in-flight verbs ("生成中", "抠图中", "放大中") that belong only to active running task indicators.

#### Scenario: Capability summary in Chinese locale

- **WHEN** the active locale is `zh-CN` and the user inspects provider capabilities
- **THEN** each listed task MUST use its static capability noun and MUST NOT append progressive "中" suffixes
