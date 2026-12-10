## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Provider capability labels use static capability nouns
Provider capability disclosures SHALL name each vision task using a static capability noun (for example, "图像生成", "分割抠图", "超分放大" in `zh-CN`) rather than progressive in-flight verbs ("生成中", "抠图中", "放大中") that belong only to active running task indicators.

#### Scenario: Capability summary in Chinese locale
- **WHEN** the active locale is `zh-CN` and the user inspects provider capabilities
- **THEN** each listed task MUST use its static capability noun and MUST NOT append progressive "中" suffixes
