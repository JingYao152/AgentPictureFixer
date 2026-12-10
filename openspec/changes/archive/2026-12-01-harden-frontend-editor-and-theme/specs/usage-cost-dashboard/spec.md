## ADDED Requirements

### Requirement: Localized Usage Chart Tooltip Labels
`UsageDailyChart.tsx` SHALL localize all chart tooltip and SVG `<title>` copy (including run counts) through `react-i18next` across EN and ZH locales with no hardcoded English words.

#### Scenario: Chinese locale renders localized daily chart SVG title
- **WHEN** the active locale is `zh` and `UsageDailyChart` renders daily run bars
- **THEN** each bar's SVG `<title>` MUST render localized Chinese run-count text instead of hardcoded English `"runs"`.
