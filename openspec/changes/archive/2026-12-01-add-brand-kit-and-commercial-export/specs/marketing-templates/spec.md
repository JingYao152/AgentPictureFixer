## ADDED Requirements

### Requirement: Brand Kit Binding on Custom Marketing Templates
`user_marketing_templates` and its CRUD/apply schemas SHALL support optional `brand_kit_id` (`ON DELETE SET NULL`). `POST /api/marketing-templates/{template_id}/apply` SHALL filter stale `reference_asset_ids`, append `brand_kit.style_prompt`, apply `primary_font` and `palette[0]` to default text layers, and optionally mount `logo_asset_id`. `CustomTemplateModal` SHALL provide a localized Brand Kit selector.

#### Scenario: Apply a custom marketing template bound to a Brand Kit
- **WHEN** an authenticated user applies a custom template bound to a `BrandKit` with `primary_font="Noto Sans SC"`, `palette=["#D9232E"]`, and `style_prompt="minimalist warm studio"`
- **THEN** the created session's `resolved_prompt` MUST include `"minimalist warm studio"` and default text layers in Revision 0 MUST inherit `font_family="Noto Sans SC"` and `font_color="#D9232E"`.

#### Scenario: Deleting a Brand Kit unbinds linked templates cleanly
- **WHEN** a user deletes a `BrandKit` linked to an existing custom marketing template
- **THEN** the template MUST remain valid with `brand_kit_id=null` and continue to be listable and applicable.
