# localization Specification

## Purpose

Lets users read and operate every surface of the studio in Simplified Chinese or English, with their choice remembered on the device so the interface opens in the language they left it in.

## Requirements

### Requirement: Supported locales and catalogue coverage

The system SHALL support exactly two locales, `zh-CN` and `en`. Every user-facing string in the authentication, workspace, editor, and settings surfaces SHALL resolve from the active locale catalogue. No component SHALL contain literal user-facing copy.

#### Scenario: Switching locale updates the interface

- **WHEN** the user switches the language from `en` to `zh-CN` while the editor is open
- **THEN** every visible label, placeholder, heading, empty state, and button text MUST render in Simplified Chinese without a page reload
- **THEN** the canvas layers, selection, and undo history MUST be preserved

#### Scenario: No untranslated copy remains

- **WHEN** the interface is rendered in either supported locale
- **THEN** no user-facing string from the authentication, workspace, editor, or settings surfaces MUST appear in the other language

### Requirement: Language selection persists locally

The settings page SHALL expose a control offering `zh-CN` and `en`. An explicit choice SHALL persist across reloads and navigation, and SHALL be stored on the device only.

#### Scenario: Explicit choice survives reload

- **WHEN** the user selects `zh-CN` and reloads the page
- **THEN** the studio MUST render in Simplified Chinese

#### Scenario: Preference stays on the device

- **WHEN** the user changes the language
- **THEN** no API request MUST carry the language preference to the backend
- **WHEN** the same user signs in from a different browser
- **THEN** that browser MUST resolve its language from its own browser settings rather than the first browser's choice

### Requirement: Initial language detection

When no explicit choice has been stored, the system SHALL detect the initial language from the browser: a preferred language beginning with `zh` SHALL resolve to `zh-CN`, and any other preference SHALL resolve to `en`. A stored explicit choice SHALL take precedence over browser detection.

#### Scenario: Chinese browser defaults to Simplified Chinese

- **WHEN** a first-time visitor's preferred browser language is `zh-CN` or `zh-TW`
- **THEN** the studio MUST render in Simplified Chinese

#### Scenario: Other browsers default to English

- **WHEN** a first-time visitor's preferred browser language is `en-US`, `fr-FR`, or any non-Chinese locale
- **THEN** the studio MUST render in English

#### Scenario: Stored choice overrides the browser

- **WHEN** the stored preference is `en` and the browser prefers `zh-CN`
- **THEN** the studio MUST render in English

### Requirement: Flash-free initial render

The resolved language SHALL be applied before the first paint of the application. A user whose resolved language is Simplified Chinese MUST NOT observe English copy during startup.

#### Scenario: No English flash for a Chinese user

- **WHEN** a user with resolved language `zh-CN` loads the editor
- **THEN** the first painted frame MUST already show Simplified Chinese copy

### Requirement: Document language metadata

The document's `lang` attribute SHALL reflect the resolved locale, and SHALL update when the locale changes.

#### Scenario: Document language follows the locale

- **WHEN** the resolved locale is `zh-CN`
- **THEN** the root document element's `lang` attribute MUST be `zh-CN`
- **WHEN** the user switches to `en`
- **THEN** the attribute MUST become `en`
