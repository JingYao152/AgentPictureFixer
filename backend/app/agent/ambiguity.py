"""Deterministic ambiguity guard and localized clarification replies."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

_CJK_RE = re.compile(r"[一-鿿]")

_AESTHETIC_OR_ADVISORY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"好看一点"),
    re.compile(r"弄得?好看"),
    re.compile(r"改好看"),
    re.compile(r"变好看"),
    re.compile(r"修得?好看"),
    re.compile(r"调得?好看"),
    re.compile(r"漂亮一点"),
    re.compile(r"弄得?漂亮"),
    re.compile(r"改漂亮"),
    re.compile(r"变漂亮"),
    re.compile(r"美化"),
    re.compile(r"修一下"),
    re.compile(r"修一修"),
    re.compile(r"优化一下"),
    re.compile(r"调整一下"),
    re.compile(r"处理一下"),
    re.compile(r"润色一下"),
    re.compile(r"精修一下"),
    re.compile(r"怎么调"),
    re.compile(r"如何调"),
    re.compile(r"怎么修"),
    re.compile(r"如何修"),
    re.compile(r"怎么改"),
    re.compile(r"有什么建议"),
    re.compile(r"给点建议"),
    re.compile(r"怎么弄更好"),
    re.compile(
        r"make\s+(?:it|this|the\s+(?:photo|image|picture))\s+(?:look\s+)?(?:better|nicer|prettier|good)",
        re.IGNORECASE,
    ),
    re.compile(
        r"improve\s+(?:it|this|the\s+(?:photo|image|picture))",
        re.IGNORECASE,
    ),
    re.compile(
        r"fix\s+(?:it|this|the\s+(?:photo|image|picture))",
        re.IGNORECASE,
    ),
    re.compile(
        r"enhance\s+(?:it|this|the\s+(?:photo|image|picture))",
        re.IGNORECASE,
    ),
    re.compile(
        r"polish\s+(?:it|this|the\s+(?:photo|image|picture))",
        re.IGNORECASE,
    ),
    re.compile(
        r"beautify\s+(?:it|this|the\s+(?:photo|image|picture))",
        re.IGNORECASE,
    ),
    re.compile(r"how\s+should\s+i\s+edit", re.IGNORECASE),
    re.compile(r"how\s+can\s+i\s+improve", re.IGNORECASE),
    re.compile(r"what\s+adjustments", re.IGNORECASE),
    re.compile(r"what\s+would\s+you\s+suggest", re.IGNORECASE),
    re.compile(r"any\s+(?:advice|suggestions)", re.IGNORECASE),
)

_MEASURABLE_TARGET_MARKERS: tuple[str, ...] = (
    # Exposure / brightness
    "调亮",
    "提亮",
    "变亮",
    "再亮",
    "亮度",
    "曝光",
    "调暗",
    "压暗",
    "暗一点",
    "高光",
    "阴影",
    "bright",
    "brighten",
    "brightness",
    "exposure",
    "darken",
    "highlight",
    "shadow",
    # Contrast & color / temperature
    "对比度",
    "contrast",
    "调暖",
    "暖色",
    "色温",
    "变暖",
    "再暖",
    "调冷",
    "冷色",
    "色调",
    "饱和度",
    "鲜艳",
    "自然饱和度",
    "清晰度",
    "锐化",
    "暗角",
    "warm",
    "temperature",
    "tint",
    "cool",
    "saturation",
    "vibrance",
    "clarity",
    "sharpen",
    "vignette",
    "color",
    # Crop / composition
    "裁剪",
    "裁切",
    "构图",
    "扩图",
    "crop",
    "outpaint",
    "composition",
    # Size / resolution
    "缩放",
    "放大",
    "缩小",
    "尺寸",
    "大小",
    "分辨率",
    "超分",
    "超分辨率",
    "倍数",
    "scale",
    "resize",
    "upscale",
    "resolution",
    "size",
    # Specific layer / background / subject / lighting / erase
    "背景",
    "换成",
    "替换",
    "主体",
    "前景",
    "图层",
    "抠图",
    "抠出",
    "拆层",
    "打光",
    "重打光",
    "消除",
    "擦除",
    "局部重绘",
    "background",
    "subject",
    "foreground",
    "layer",
    "remove background",
    "replace",
    "relight",
    "erase",
    "inpaint",
    "decompose",
    # Text / font
    "文字",
    "标题",
    "字号",
    "字体",
    "文案",
    "text",
    "title",
    "headline",
    "font",
    # Rotation / flip / move / opacity / visibility / reorder / revert / delete
    "旋转",
    "翻转",
    "移动",
    "平移",
    "透明度",
    "不透明度",
    "隐藏",
    "显示",
    "置顶",
    "置底",
    "上移",
    "下移",
    "删除",
    "撤销",
    "恢复",
    "重置",
    "rotate",
    "flip",
    "move",
    "opacity",
    "hide",
    "show",
    "reorder",
    "delete",
    "revert",
    "undo",
    "reset",
    # Active selection
    "选区",
    "选中",
    "蒙版",
    "selection",
    "selected",
    "mask",
)

_MEASURABLE_TARGET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!漂)亮一点"),
    re.compile(r"(?<!漂)亮一些"),
    re.compile(
        r"\d+\s*(?:x|\xd7)\s*\d+|\d+(?:\.\d+)?\s*(?:倍|度|px|%)",
        re.IGNORECASE,
    ),
)

_OUT_OF_DOMAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"写一?首诗"),
    re.compile(r"写一?份?简历"),
    re.compile(r"辞职信"),
    re.compile(r"写代码"),
    re.compile(r"写程序"),
    re.compile(r"写文章"),
    re.compile(r"写小说"),
    re.compile(r"做(?:一个|个).{0,12}网站"),
    re.compile(r"建网站"),
    re.compile(r"天气"),
    re.compile(r"菜谱"),
    re.compile(r"write\s+a\s+poem", re.IGNORECASE),
    re.compile(r"write\s+a\s+resume", re.IGNORECASE),
    re.compile(r"resignation\s+letter", re.IGNORECASE),
    re.compile(r"write\s+code", re.IGNORECASE),
    re.compile(r"(?:build|create|make)\s+a\s+website", re.IGNORECASE),
    re.compile(r"\bweather\b", re.IGNORECASE),
    re.compile(r"\brecipe\b", re.IGNORECASE),
)


class ClarificationReply(BaseModel):
    """Localized clarification question and up to three concrete options."""

    model_config = ConfigDict(extra="forbid")

    reply_text: str = Field(min_length=1, description="Clarification question text")
    options: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="Up to three concrete editing options",
    )


def is_chinese_prompt(prompt: str) -> bool:
    """Return True when the prompt contains CJK characters.

    Args:
        prompt: User prompt text.

    Returns:
        True if Chinese characters are present.
    """
    return bool(_CJK_RE.search(prompt))


def has_measurable_target(prompt: str) -> bool:
    """Return True when the prompt names at least one measurable editing target.

    Args:
        prompt: Normalized user prompt text.

    Returns:
        True if a concrete editing target or numeric dimension is present.
    """
    lower = prompt.lower()
    if any(marker in lower for marker in _MEASURABLE_TARGET_MARKERS):
        return True
    return any(pattern.search(prompt) for pattern in _MEASURABLE_TARGET_PATTERNS)


def is_out_of_domain(prompt: str) -> bool:
    """Return True when the prompt matches an out-of-domain non-editing request.

    Args:
        prompt: Normalized user prompt text.

    Returns:
        True if an out-of-domain pattern matches.
    """
    return any(pattern.search(prompt) for pattern in _OUT_OF_DOMAIN_PATTERNS)


def detect_ambiguous_aesthetic(prompt: str) -> bool:
    """Detect vague aesthetic or advisory prompts lacking a measurable target.

    Args:
        prompt: Raw user prompt text.

    Returns:
        True when the prompt asks for aesthetic improvement or advice without
        naming a measurable target and is not an out-of-domain request.
    """
    normalized = " ".join(prompt.strip().split())
    if not normalized:
        return False
    if has_measurable_target(normalized):
        return False
    if is_out_of_domain(normalized):
        return False
    return any(
        pattern.search(normalized) for pattern in _AESTHETIC_OR_ADVISORY_PATTERNS
    )


def clarification_reply(prompt: str) -> ClarificationReply:
    """Build a localized clarification reply with up to three concrete options.

    Args:
        prompt: User prompt text used to select Chinese or English copy.

    Returns:
        Localized `ClarificationReply` with question text and up to 3 options.
    """
    if is_chinese_prompt(prompt):
        options = [
            "提亮画面并增强对比度",
            "整体调暖一点",
            "去掉背景",
        ]
        reply = (
            "你希望重点调整哪一方面? 可以先告诉我具体方向, 例如:\n"
            "1. 提亮画面并增强对比度\n"
            "2. 整体调暖一点\n"
            "3. 去掉背景"
        )
        return ClarificationReply(reply_text=reply, options=options)

    options = [
        "Brighten exposure slightly",
        "Warm up the color tone",
        "Remove the background",
    ]
    reply = (
        "Which aspect would you like to adjust first? For example:\n"
        "1. Brighten exposure slightly\n"
        "2. Warm up the color tone\n"
        "3. Remove the background"
    )
    return ClarificationReply(reply_text=reply, options=options)
