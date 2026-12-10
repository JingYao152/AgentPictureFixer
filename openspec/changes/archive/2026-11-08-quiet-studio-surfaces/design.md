## Context

See `proposal.md` — Why. The change touches four frontend surfaces and the i18n layer only. Two constraints shape the approach:

- The localization contract already requires every visible string to resolve from a catalogue (`openspec/specs/localization/spec.md`), but nothing enforces it statically; seven referenced keys are missing today, so raw keys render at runtime.
- `pnpm tsc --noEmit` is already part of the required verification path, which makes typed translation keys the cheapest guard.

## Goals / Non-Goals

**Goals:**

- Delete copy that does not belong to a decision, a state, or a failure, without restructuring layout.
- Make catalogue completeness a compile-time guarantee.
- Leave one obvious place to edit any remaining string.

**Non-Goals:**

- Workspace single-entry composer, single bottom command surface, or any layout change (layer B).
- Backend contract changes such as `DAGStep.execution_mode` or SSE step descriptions (layer C).
- Removing accessibility labels, error copy, limits, or destructive confirmations.

## Decisions

### 1. Typed catalogue via `react-i18next` module augmentation

Add a declaration that narrows `CustomTypeOptions` to `typeof en`. Missing keys then fail `pnpm tsc --noEmit`; `en` remains the single source of truth and `zh-CN` is checked for parity by the existing test.

Alternatives considered:

- **Runtime key-scan test** — catches missing keys only after tests run, and still cannot type-check dynamic lookups.
- **Codegen for keys** — adds a build step and a generated file for a problem the type system already solves.

Dynamic lookups need three small adjustments:

- Key-bearing constant arrays (`Toolbox`, `ThemeToggle`, `ExportModal`) get literal key types (`ParseKeys`) or `as const` so `t(variable)` type-checks.
- `resolveErrorMessage` validates the key with `i18n.exists()` before calling `i18n.t()`, so the one unavoidable cast is guarded at runtime.
- Literal-key ternaries in `Inspector` need no change.

### 2. Delete first; only migrate what survives

Every removed sentence is removed from both catalogues in the same change, so the type check and the parity test fail together if a reference is left behind. The surviving strings are split into two groups:

- **Control labels and placeholders** stay in the catalogue (for example `Name`, `Sign in`, `Save`, `Download`, `Describe an edit…`).
- **Brand and default values** move into the catalogue as `app.*` keys and existing default-title keys, so no visible literal remains in a component.

### 3. Numeric scale labels replace prose

The export resolution options become `1× / 2× / 4×`. This removes the three missing `exportModal.scale.*` keys instead of inventing copy for them, and the numbers need no translation.

### 4. Keep tooltips that explain a non-obvious gesture

`compareHint` is shortened to "Hold to compare" rather than removed. The gesture is not evident from the control, so this is state/affordance copy, not a slogan. Toolbox tooltips lose the shortcut suffix because no binding exists.

### 5. Delete the execution-mode badge rather than repair the heuristic

`PlanReviewCard` currently infers `SYNC` / `AI Async` from substrings, mislabeling at least six `ASYNC_WORKER` tools. The badge is secondary metadata, so the copy layer deletes it. If the signal is wanted later, layer C adds `execution_mode` to the `DAGStep` contract; the frontend must not guess.

### 6. Tests assert behavior, not English prose

`StudioEditorPage.test.tsx` currently queries `/Prompt AI/` and exact English status strings. Those assertions move to roles and `i18n.t(...)` so future copy edits do not break behavior tests. Catalogue parity and placeholder-alignment tests stay unchanged.

## Risks / Trade-offs

- **Typed keys expose latent dynamic lookups** → Type key-bearing constants explicitly; keep the single guarded cast in `resolveErrorMessage`. If a third-party type or the `i18next` instance resists augmentation, scope the cast to that module only.
- **Deleting copy reveals unlabeled controls** → That is the intended outcome. Record the gap for layer B instead of reintroducing prose; the spec forbids using copy to compensate for layout.
- **Short labels lose nuance** (for example `Download` vs `Download Master`) → Accept it. The surface context supplies the nuance; jargon was the ambiguity.
- **Server `detail` strings remain English** → Unchanged behavior: the error contract treats them as a developer fallback, and the localized `error_code` path is preferred.
- **One large deletion diff is hard to review** → Keep the change copy-only; any layout edit is rejected from this change.

## Migration Plan

No data, API, or dependency migration. One frontend change set:

1. Add the typed-resource declaration and make dynamic lookups type-safe.
2. Delete copy and its catalogue keys; migrate the surviving literals in the same change set so `tsc` proves consistency.
3. Update copy-sensitive tests to assert roles and catalogue values.
4. Run the standard verification commands; revert by reverting the commit.

## Open Questions

- Whether the Chinese catalogue should localize the product name, or keep the same brand string in both locales. Safe to defer: both catalogues ship the same value initially, and changing it later is a catalogue-only edit.
