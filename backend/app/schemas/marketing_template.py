# ruff: file-ignore[ambiguous-unicode-character-string, line-too-long]
"""Built-in marketing scene template catalog and application schemas."""

from __future__ import annotations

from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.batch import MAX_BATCH_STEPS, BatchStepSpec

MarketingCategory = Literal[
    "ecommerce_hero",
    "lifestyle_scene",
    "model_showcase",
    "promo_poster",
]

MarketingAspectRatio = Literal["1:1", "4:5", "9:16"]

MARKETING_ASPECT_CANVAS: dict[MarketingAspectRatio, tuple[int, int]] = {
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "9:16": (1080, 1920),
}

MARKETING_GENERATION_DIMENSIONS: dict[MarketingAspectRatio, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "4:5": (896, 1152),
    "9:16": (768, 1344),
}


class TemplateTextLayerSpec(BaseModel):
    """Editable text layer preset bootstrapped onto a marketing canvas."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(description="Layer display name")
    text_en: str = Field(description="Default English text content")
    text_zh: str = Field(description="Default Simplified Chinese text content")
    x: float = Field(description="Canvas X coordinate in pixels")
    y: float = Field(description="Canvas Y coordinate in pixels")
    font_size: int = Field(ge=12, le=240, description="Font size in pixels")
    font_family: str = Field(default="Inter", description="CSS font family")
    font_color: str = Field(default="#FFFFFF", description="Hex text color")


class MarketingTemplate(BaseModel):
    """Read-only built-in marketing template definition."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(description="Stable template identifier")
    category: MarketingCategory = Field(description="Marketing deliverable category")
    name_en: str = Field(description="English display name")
    name_zh: str = Field(description="Simplified Chinese display name")
    description_en: str = Field(description="English template summary")
    description_zh: str = Field(description="Simplified Chinese template summary")
    aspect_ratio: MarketingAspectRatio = Field(description="Target delivery ratio")
    canvas_width: int = Field(gt=0, description="Canvas width in pixels")
    canvas_height: int = Field(gt=0, description="Canvas height in pixels")
    prompt_template: str = Field(
        description="Prompt template containing {subject} placeholder"
    )
    default_subject_en: str = Field(description="Default English subject example")
    default_subject_zh: str = Field(
        description="Default Simplified Chinese subject example"
    )
    recommended_tools: tuple[str, ...] = Field(
        default=(),
        description="Suggested follow-up tools for this template",
    )
    default_text_layers: tuple[TemplateTextLayerSpec, ...] = Field(
        default=(),
        description="Optional editable text layers bootstrapped onto the canvas",
    )
    batch_steps: tuple[BatchStepSpec, ...] = Field(
        default=(),
        description="Ordered batch pipeline steps applied when running in /batch",
    )
    is_custom: bool = Field(
        default=False,
        description="True for user-authored custom templates",
    )
    brand_kit_id: uuid.UUID | None = Field(
        default=None,
        description="Optional Brand Kit UUID bound to this template",
    )
    accent_gradient: str = Field(
        description="CSS gradient token for preview card presentation"
    )


class CreateMarketingTemplateRequest(BaseModel):
    """Request body for POST /api/marketing-templates."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    category: MarketingCategory = Field(default="ecommerce_hero")
    aspect_ratio: MarketingAspectRatio = Field(default="1:1")
    prompt_template: str = Field(min_length=1, max_length=1000)
    default_subject: str = Field(default="", max_length=200)
    batch_steps: list[BatchStepSpec] | None = Field(
        default=None, min_length=1, max_length=MAX_BATCH_STEPS
    )
    default_text_layers: list[TemplateTextLayerSpec] = Field(
        default_factory=list, max_length=5
    )
    accent_gradient: str = Field(
        default="linear-gradient(135deg, #0ea5e9 0%, #1e293b 100%)",
        max_length=200,
    )
    brand_kit_id: uuid.UUID | None = Field(
        default=None,
        description="Optional Brand Kit UUID bound to this template",
    )


class UpdateMarketingTemplateRequest(BaseModel):
    """Request body for PATCH /api/marketing-templates/{template_id}."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    category: MarketingCategory | None = Field(default=None)
    aspect_ratio: MarketingAspectRatio | None = Field(default=None)
    prompt_template: str | None = Field(default=None, min_length=1, max_length=1000)
    default_subject: str | None = Field(default=None, max_length=200)
    batch_steps: list[BatchStepSpec] | None = Field(
        default=None, min_length=1, max_length=MAX_BATCH_STEPS
    )
    default_text_layers: list[TemplateTextLayerSpec] | None = Field(
        default=None, max_length=5
    )
    accent_gradient: str | None = Field(default=None, max_length=200)
    brand_kit_id: uuid.UUID | None = Field(
        default=None,
        description="Optional Brand Kit UUID bound to this template",
    )


class MarketingTemplateCatalogResponse(BaseModel):
    """Catalog payload returned by GET /api/marketing-templates."""

    model_config = ConfigDict(extra="forbid")

    templates: list[MarketingTemplate] = Field(
        description="Built-in marketing templates in display order"
    )


class ApplyMarketingTemplateRequest(BaseModel):
    """Request body for instantiating a marketing template into a session."""

    model_config = ConfigDict(extra="forbid")

    subject_prompt: str | None = Field(
        default=None,
        max_length=500,
        description="Product or subject description substituted into prompt_template",
    )
    source_asset_id: uuid.UUID | None = Field(
        default=None,
        description="Optional owned image asset mounted instead of generating candidates",
    )
    title: str | None = Field(
        default=None,
        max_length=120,
        description="Optional custom session title",
    )
    candidate_count: int = Field(
        default=2,
        ge=1,
        le=4,
        description="Number of candidates to generate when source_asset_id is omitted",
    )
    include_text_overlay: bool = Field(
        default=True,
        description="Whether to include the template's editable text layers",
    )
    locale: Literal["en", "zh"] = Field(
        default="zh",
        description="Preferred locale for default text overlays and fallback subject",
    )
    brand_kit_id: uuid.UUID | None = Field(
        default=None,
        description="Optional Brand Kit override; defaults to the template's bound kit",
    )


class ApplyMarketingTemplateResponse(BaseModel):
    """Response returned after applying a marketing template."""

    model_config = ConfigDict(extra="forbid")

    session_id: uuid.UUID = Field(description="Newly created editing session UUID")
    template_id: str = Field(description="Applied marketing template identifier")
    tool_run_id: uuid.UUID | None = Field(
        default=None,
        description="Queued candidate generation ToolRun UUID, if triggered",
    )
    resolved_prompt: str = Field(description="Final prompt resolved from the template")
    canvas_width: int = Field(description="Initialized canvas width")
    canvas_height: int = Field(description="Initialized canvas height")


MARKETING_TEMPLATES: tuple[MarketingTemplate, ...] = (
    MarketingTemplate(
        id="ecommerce-hero-square",
        category="ecommerce_hero",
        name_en="Studio Hero Packshot",
        name_zh="纯净棚拍主图",
        description_en="Clean commercial studio lighting on a minimal plinth for 1:1 marketplace listings.",
        description_zh="极简几何展台与柔光棚拍质感，适配 1:1 电商主图与商品详情首图。",
        aspect_ratio="1:1",
        canvas_width=1080,
        canvas_height=1080,
        prompt_template=(
            "Commercial e-commerce hero product photography of {subject}, centered on a "
            "minimal matte stone plinth, soft diffused studio key light, subtle contact "
            "shadow, crisp detail, clean neutral backdrop, ultra sharp 8k"
        ),
        default_subject_en="matte ceramic pour-over coffee dripper",
        default_subject_zh="磨砂陶瓷手冲咖啡壶",
        recommended_tools=("remove_background", "relight", "upscale"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Headline",
                text_en="NEW ARRIVAL",
                text_zh="新品首发",
                x=72.0,
                y=72.0,
                font_size=56,
                font_color="#FFFFFF",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #1d4ed8 0%, #0f172a 100%)",
    ),
    MarketingTemplate(
        id="ecommerce-hero-portrait",
        category="ecommerce_hero",
        name_en="Luxury Contrast Showcase",
        name_zh="轻奢暗调主图",
        description_en="High-contrast dark studio rim lighting tailored for 4:5 social commerce feeds.",
        description_zh="高对比暗调轮廓光影，突出产品材质与高级感，适配 4:5 信息流主图。",
        aspect_ratio="4:5",
        canvas_width=1080,
        canvas_height=1350,
        prompt_template=(
            "Luxury studio product photography of {subject}, dramatic rim lighting, "
            "dark slate reflective surface, crisp specular highlights, editorial depth, "
            "clean 4:5 framing"
        ),
        default_subject_en="minimalist anodized aluminum wireless headphones",
        default_subject_zh="阳极氧化铝无线降噪耳机",
        recommended_tools=("relight", "adjust_color", "upscale"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Headline",
                text_en="CRAFTED PRECISION",
                text_zh="匠心工艺",
                x=80.0,
                y=96.0,
                font_size=54,
                font_color="#F8FAFC",
            ),
            TemplateTextLayerSpec(
                name="Subheadline",
                text_en="Limited Studio Edition",
                text_zh="限量臻享版",
                x=80.0,
                y=170.0,
                font_size=28,
                font_color="#CBD5E1",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #334155 0%, #09090b 100%)",
    ),
    MarketingTemplate(
        id="lifestyle-sunlit-desk",
        category="lifestyle_scene",
        name_en="Sunlit Lifestyle Scene",
        name_zh="自然日光场景图",
        description_en="Warm morning window shadows and natural props for authentic 1:1 product storytelling.",
        description_zh="清晨窗影与自然木纹桌面，营造真实生活气息，适合种草与商品场景展示。",
        aspect_ratio="1:1",
        canvas_width=1080,
        canvas_height=1080,
        prompt_template=(
            "Warm sunlit lifestyle scene featuring {subject} on a natural oak table, "
            "dappled morning window leaf shadows, linen texture, shallow depth of field, "
            "editorial Kinfolk aesthetic, natural color palette"
        ),
        default_subject_en="botanical glass skincare serum bottle",
        default_subject_zh="植萃玻璃精华护肤瓶",
        recommended_tools=("replace_background", "adjust_color"),
        default_text_layers=(),
        accent_gradient="linear-gradient(135deg, #b45309 0%, #451a03 100%)",
    ),
    MarketingTemplate(
        id="lifestyle-vertical-story",
        category="lifestyle_scene",
        name_en="Vertical Story Scene",
        name_zh="竖屏种草场景图",
        description_en="Atmospheric 9:16 lifestyle framing with breathing room for copy on Reels and Xiaohongshu.",
        description_zh="预留上下文案留白的 9:16 竖屏氛围场景，适配短视频封面与图文种草。",
        aspect_ratio="9:16",
        canvas_width=1080,
        canvas_height=1920,
        prompt_template=(
            "Vertical 9:16 editorial lifestyle photography of {subject} in a serene modern "
            "interior, soft golden hour light, clean negative space at top for typography, "
            "cinematic color grading, photorealistic"
        ),
        default_subject_en="artisan iced matcha latte in ribbed glass",
        default_subject_zh="竖纹玻璃杯冰抹茶拿铁",
        recommended_tools=("replace_background", "relight"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Story Title",
                text_en="EVERYDAY RITUAL",
                text_zh="日常灵感时刻",
                x=88.0,
                y=160.0,
                font_size=62,
                font_color="#FFFFFF",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #047857 0%, #064e3b 100%)",
    ),
    MarketingTemplate(
        id="model-editorial-lookbook",
        category="model_showcase",
        name_en="Editorial Lookbook",
        name_zh="时尚画报模特图",
        description_en="Soft-box fashion lookbook portrait in 4:5 ratio for apparel and accessory campaigns.",
        description_zh="柔光棚拍时尚画报构图，适配服饰、包袋与配饰 4:5 种草及商品展示。",
        aspect_ratio="4:5",
        canvas_width=1080,
        canvas_height=1350,
        prompt_template=(
            "High-fashion editorial lookbook portrait of a model showcasing {subject}, "
            "soft architectural concrete studio background, diffused daylight, natural skin "
            "texture, clean 4:5 composition, Vogue campaign quality"
        ),
        default_subject_en="tailored beige trench coat and structured leather tote",
        default_subject_zh="剪裁利落的米色风衣与几何皮质托特包",
        recommended_tools=("relight", "adjust_color", "upscale"),
        default_text_layers=(),
        accent_gradient="linear-gradient(135deg, #7c3aed 0%, #312e81 100%)",
    ),
    MarketingTemplate(
        id="model-street-story",
        category="model_showcase",
        name_en="Urban Streetwear Reel",
        name_zh="街头穿搭竖屏模特图",
        description_en="Dynamic 9:16 full-body street editorial framing for mobile lookbooks and short video covers.",
        description_zh="9:16 全身城市街拍视角，适合潮流服饰、鞋履与户外单品竖屏投放。",
        aspect_ratio="9:16",
        canvas_width=1080,
        canvas_height=1920,
        prompt_template=(
            "Full-body urban streetwear fashion photography of a model wearing {subject}, "
            "modern minimalist city street at golden hour, crisp natural bokeh, dynamic "
            "editorial stance, 9:16 vertical framing"
        ),
        default_subject_en="technical windbreaker jacket and minimalist running sneakers",
        default_subject_zh="机能风防风夹克与极简慢跑鞋",
        recommended_tools=("remove_background", "replace_background"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Season Tag",
                text_en="AUTUMN / WINTER",
                text_zh="秋冬型录",
                x=80.0,
                y=140.0,
                font_size=52,
                font_color="#FFFFFF",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #be185d 0%, #4c0519 100%)",
    ),
    MarketingTemplate(
        id="poster-promo-square",
        category="promo_poster",
        name_en="Campaign Sale Poster",
        name_zh="大促活动方图海报",
        description_en="Bold 1:1 promotional layout with pre-positioned editable headline and offer callout.",
        description_zh="自带可编辑大标题与折扣角标的 1:1 促销海报，快速完成大促视觉交付。",
        aspect_ratio="1:1",
        canvas_width=1080,
        canvas_height=1080,
        prompt_template=(
            "Vibrant commercial promotional poster background for {subject}, clean studio "
            "hero composition with upper and lower negative space for bold typography, "
            "polished gradient lighting, crisp commercial rendering"
        ),
        default_subject_en="flagship smart watch floating with subtle light trails",
        default_subject_zh="悬浮光影智能手表",
        recommended_tools=("adjust_color", "relight"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Campaign Title",
                text_en="SEASONAL SALE",
                text_zh="限时焕新大促",
                x=72.0,
                y=72.0,
                font_size=68,
                font_color="#FFFFFF",
            ),
            TemplateTextLayerSpec(
                name="Offer Badge",
                text_en="UP TO 30% OFF",
                text_zh="全场立减 30%",
                x=72.0,
                y=160.0,
                font_size=34,
                font_color="#FDE047",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #ea580c 0%, #7c2d12 100%)",
    ),
    MarketingTemplate(
        id="poster-vertical-launch",
        category="promo_poster",
        name_en="Vertical Launch Poster",
        name_zh="竖屏新品发布海报",
        description_en="9:16 mobile poster layout with hero subject zone and editable headline/CTA stack.",
        description_zh="专为移动端开屏与海报设计的 9:16 新品发布版式，内置可编辑主副标题。",
        aspect_ratio="9:16",
        canvas_width=1080,
        canvas_height=1920,
        prompt_template=(
            "Sleek 9:16 product launch poster visual showcasing {subject}, luminous "
            "minimalist architectural stage, clean dark top space for headline typography, "
            "studio key light, ultra crisp commercial photography"
        ),
        default_subject_en="ultra-thin titanium laptop with subtle rim glow",
        default_subject_zh="超薄钛金属轻薄本",
        recommended_tools=("relight", "upscale"),
        default_text_layers=(
            TemplateTextLayerSpec(
                name="Launch Title",
                text_en="THE NEXT ERA",
                text_zh="全新一代 · 正式发布",
                x=84.0,
                y=150.0,
                font_size=64,
                font_color="#FFFFFF",
            ),
            TemplateTextLayerSpec(
                name="Launch CTA",
                text_en="Pre-order Now",
                text_zh="立即预约体验",
                x=84.0,
                y=1720.0,
                font_size=36,
                font_color="#93C5FD",
            ),
        ),
        accent_gradient="linear-gradient(135deg, #0284c7 0%, #1e1b4b 100%)",
    ),
)


def default_batch_steps_for_template(
    aspect_ratio: MarketingAspectRatio,
    prompt_template: str,
) -> tuple[BatchStepSpec, ...]:
    """Derive a default 3-step batch pipeline from a template's ratio and prompt.

    Args:
        aspect_ratio: Target delivery aspect ratio.
        prompt_template: Template prompt string.

    Returns:
        Ordered tuple of BatchStepSpec items.
    """
    backdrop_prompt = (
        prompt_template.replace("{subject}", "the product")[:380].strip()
        or "clean commercial studio backdrop"
    )
    return (
        BatchStepSpec(step_type="remove_background"),
        BatchStepSpec(step_type="replace_background", prompt=backdrop_prompt),
        BatchStepSpec(step_type="resize_aspect", aspect_ratio=aspect_ratio),
    )


MARKETING_TEMPLATE_MAP: dict[str, MarketingTemplate] = {
    tpl.id: tpl.model_copy(
        update={
            "batch_steps": tpl.batch_steps
            or default_batch_steps_for_template(tpl.aspect_ratio, tpl.prompt_template)
        }
    )
    for tpl in MARKETING_TEMPLATES
}
MARKETING_TEMPLATES = tuple(MARKETING_TEMPLATE_MAP.values())


def resolve_template_prompt(
    template: MarketingTemplate,
    subject_prompt: str | None,
    *,
    locale: Literal["en", "zh"] = "zh",
) -> str:
    """Resolve the final generation prompt for a marketing template.

    Args:
        template: Selected built-in marketing template.
        subject_prompt: Optional user-supplied subject description.
        locale: Locale used to select the fallback subject when omitted.

    Returns:
        Prompt string ready to send to the image generation provider.
    """
    cleaned = (subject_prompt or "").strip()
    if not cleaned:
        cleaned = (
            template.default_subject_zh
            if locale == "zh"
            else template.default_subject_en
        )
    return template.prompt_template.replace("{subject}", cleaned)
