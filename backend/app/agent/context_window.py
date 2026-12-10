"""Resolve follow-up references against committed edits and the current document."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Any, Literal, cast
import uuid

from app.agent.ambiguity import is_chinese_prompt
from app.tools import tool_registry

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.models.agent_message import AgentMessage
    from app.models.plan import ExecutionPlan
    from app.schemas.layer_doc import LayerDocument, LayerNode

MAX_REFERENCE_CANDIDATES = 8

ReferenceBlock = Literal[
    "no_target",
    "missing_layer",
    "ambiguous",
    "locked",
    "selection_unavailable",
]
TargetAction = Literal["not_applicable", "filled", "matched", "conflict"]

_STRONG_BACK_REFERENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"它(?!们)"),
    re.compile(r"(?<!其)[他她](?!们)"),
    re.compile(r"(?:这个|那个|这|那)(?:层|图层|对象|人物|人)"),
    re.compile(r"刚才(?:那个|的)?(?:图层|对象|人物|人|调整|编辑)"),
    re.compile(r"刚刚(?:那个|的)?(?:图层|对象|人物|人|调整|编辑)"),
    re.compile(r"同一(?:个)?(?:图层|对象|人|层)"),
    re.compile(
        r"\b(?:that|this|the\s+same|the\s+previous)\s+"
        r"(?:layer|one|object|person)\b",
        re.IGNORECASE,
    ),
)
_WEAK_BACK_REFERENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bit\b", re.IGNORECASE),
)
_SELECTION_REFERENCE_RE = re.compile(
    r"(?:刚才|刚刚|那个|这个|它|同一(?:个)?)\s*(?:的|那个|这个)?\s*"
    r"(?:选区|选中区域|蒙版)"
    r"|只(?:改|调整|调|用)?\s*(?:这个|那个)?\s*(?:选区|蒙版)"
    r"|\b(?:that|this|the\s+same|the|only\s+the)\s+(?:selection|mask)\b"
    r"|\b(?:only|just)\s+(?:the\s+)?(?:selection|mask)\b",
    re.IGNORECASE,
)
_LOCKED_MUTATION_RE = re.compile(
    r"删除|删掉|去掉\s*(?:这个|那个)?\s*图层|隐藏|取消隐藏"
    r"|显示\s*(?:这个|那个|它|图层)|透明度|不透明度|置顶|置底|上移|下移"
    r"|\bdelete\b|\bhide\b|\bshow\s+(?:this|that|it|the\s+layer)\b"
    r"|\bopacity\b|\breorder\b"
    r"|\bmove\s+(?:up|down|to\s+the\s+top|to\s+the\s+bottom)\b",
    re.IGNORECASE,
)
_BACKGROUND_OPERATION_RE = re.compile(
    r"(?:去掉|移除|删除|更换|替换|换|优化|处理|修改)\s*"
    r"(?:这个|那个|当前的)?\s*背景"
    r"|(?:remove|replace|change|edit)\s+(?:the\s+)?background",
    re.IGNORECASE,
)
_TEXT_OPERATION_RE = re.compile(
    r"(?:拆出|提取|识别|去掉|删除|移除)\s*(?:图片中的)?\s*文字"
    r"|(?:extract|recognize|remove)\s+(?:the\s+)?text",
    re.IGNORECASE,
)

# keyword group -> (prompt keywords, layer roles)
_ROLE_KEYWORDS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "person",
        ("人物", "人像", "主角", "模特", "portrait", "person", "subject"),
        ("subject",),
    ),
    ("background", ("背景", "background"), ("background",)),
    ("text", ("文字", "文本", "标题", "text", "title", "headline"), ("text",)),
    ("object", ("物体", "对象", "object"), ("object",)),
)


@dataclass(frozen=True)
class EditCandidate:
    """One committed layer edit eligible as a reference candidate."""

    layer_id: str
    tool_name: str
    revision_id: uuid.UUID | None
    revision_number: int | None
    source: Literal["react", "plan"]


@dataclass(frozen=True)
class ReferenceResolution:
    """Resolved follow-up target or the reason the reference is unusable."""

    target_layer_id: str | None = None
    target_name: str | None = None
    selection_mask_id: uuid.UUID | None = None
    blocked: ReferenceBlock | None = None


def _targeting_tools() -> frozenset[str]:
    """Return tools whose parameter schema accepts a layer_id.

    Returns:
        Names of tools that address an existing layer.
    """
    return frozenset(
        spec.name
        for spec in tool_registry.list_all()
        if "layer_id" in spec.params_schema.model_fields
    )


def _as_uuid(value: object) -> uuid.UUID | None:
    """Parse an optional UUID value.

    Args:
        value: Raw persisted value.

    Returns:
        Parsed UUID, or None when absent or malformed.
    """
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str) and value:
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None


def _as_int(value: object) -> int | None:
    """Parse an optional integer value.

    Args:
        value: Raw persisted value.

    Returns:
        Integer value, or None when absent or malformed.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _concrete_layer_id(raw: object) -> str | None:
    """Return a concrete layer id, ignoring symbolic active-layer targets.

    Args:
        raw: Raw layer_id value from a persisted trace or plan.

    Returns:
        Concrete layer id string, or None.
    """
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or value == "active_layer":
        return None
    return value


def collect_edit_candidates(
    messages: Sequence[AgentMessage],
    plans_by_id: Mapping[uuid.UUID, ExecutionPlan],
) -> list[EditCandidate]:
    """Collect up to eight recent committed layer edits from a message window.

    Args:
        messages: Chronological messages in the current conversation window.
        plans_by_id: Execution plans referenced by those messages.

    Returns:
        Oldest-first committed edit candidates, capped to the most recent eight.
    """
    targeting = _targeting_tools()
    candidates: list[EditCandidate] = []

    for message in messages:
        if message.role != "assistant":
            continue
        meta = message.meta if isinstance(message.meta, dict) else {}
        raw_trace = meta.get("react_trace")
        if isinstance(raw_trace, list):
            for raw_entry in cast("list[object]", list(raw_trace)):
                if not isinstance(raw_entry, dict):
                    continue
                entry = cast("dict[str, Any]", raw_entry)
                tool_name = str(entry.get("tool") or "")
                if entry.get("status") != "succeeded" or tool_name not in targeting:
                    continue
                raw_params = entry.get("params_summary")
                params = (
                    cast("dict[str, Any]", raw_params)
                    if isinstance(raw_params, dict)
                    else {}
                )
                layer_id = _concrete_layer_id(params.get("layer_id"))
                if layer_id is None:
                    continue
                candidates.append(
                    EditCandidate(
                        layer_id=layer_id,
                        tool_name=tool_name,
                        revision_id=_as_uuid(entry.get("revision_id")),
                        revision_number=_as_int(entry.get("revision_number")),
                        source="react",
                    )
                )

        plan = plans_by_id.get(message.plan_id) if message.plan_id else None
        if plan is None or plan.status != "completed":
            continue
        for raw_step in plan.dag_steps or []:
            if not isinstance(raw_step, dict):
                continue
            step = cast("dict[str, Any]", raw_step)
            tool_name = str(step.get("tool_name") or "")
            if step.get("status") != "succeeded" or tool_name not in targeting:
                continue
            raw_params = step.get("input_params")
            params = (
                cast("dict[str, Any]", raw_params)
                if isinstance(raw_params, dict)
                else {}
            )
            layer_id = _concrete_layer_id(params.get("layer_id"))
            if layer_id is None:
                continue
            candidates.append(
                EditCandidate(
                    layer_id=layer_id,
                    tool_name=tool_name,
                    revision_id=_as_uuid(plan.completed_revision_id)
                    or _as_uuid(message.revision_id),
                    revision_number=None,
                    source="plan",
                )
            )

    return candidates[-MAX_REFERENCE_CANDIDATES:]


def _find_layer(document: LayerDocument, layer_id: str) -> LayerNode | None:
    """Return the current layer with the given id.

    Args:
        document: Current layer document.
        layer_id: Layer identifier.

    Returns:
        Matching layer, or None when the layer no longer exists.
    """
    return next((layer for layer in document.layers if layer.id == layer_id), None)


def _is_background_layer(layer: LayerNode) -> bool:
    """Return whether a layer represents the background.

    Args:
        layer: Layer to inspect.

    Returns:
        True for background-role layers or layers named like a background.
    """
    return (
        layer.role == "background"
        or "背景" in layer.name
        or ("background" in layer.name.casefold())
    )


def _is_text_layer(layer: LayerNode) -> bool:
    """Return whether a layer represents editable text.

    Args:
        layer: Layer to inspect.

    Returns:
        True for text layers or text-role layers.
    """
    return layer.kind == "text" or layer.role == "text"


def _mentions(prompt_folded: str, keyword: str) -> bool:
    """Return whether a keyword occurs as a word in the folded prompt.

    Args:
        prompt_folded: Casefolded user follow-up text.
        keyword: Casefolded layer name or role keyword.

    Returns:
        True when the keyword occurs; ASCII keywords require word boundaries so
        that "text" does not match "texture" or "person" not "personal".
    """
    if not keyword.isascii():
        return keyword in prompt_folded
    return bool(
        re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", prompt_folded)
    )


def _mentions_unprefixed(prompt_folded: str, name: str) -> bool:
    """Return whether a layer name occurs without an `@` mention prefix.

    Args:
        prompt_folded: Casefolded user prompt.
        name: Casefolded layer name.

    Returns:
        True when at least one occurrence is a plain edit target rather than
        a reference mention.
    """
    start = 0
    while True:
        index = prompt_folded.find(name, start)
        if index < 0:
            return False
        if index == 0 or prompt_folded[index - 1] != "@":
            return True
        start = index + len(name)


def resolve_layer_mentions(prompt: str, document: LayerDocument) -> list[str]:
    """Resolve `@layer_name` mentions into layer ids in prompt order.

    Args:
        prompt: User prompt that may contain `@` mentions.
        document: Current layer document.

    Returns:
        Unique mentioned layer ids, capped at four, ordered by first mention.
    """
    folded = prompt.casefold()
    candidates: list[tuple[int, int, str]] = []
    for layer in document.layers:
        name = layer.name.strip().casefold()
        if not name:
            continue
        index = folded.find(f"@{name}")
        if index >= 0:
            candidates.append((index, -len(name), layer.id))
    candidates.sort()

    mentions: list[str] = []
    covered_until = 0
    for index, negative_length, layer_id in candidates:
        if index < covered_until:
            continue
        mentions.append(layer_id)
        covered_until = index + -negative_length
        if len(mentions) == 4:
            break
    return mentions


def apply_reference_layers(
    tool_name: str,
    params: dict[str, Any],
    reference_layer_ids: Sequence[str],
) -> bool:
    """Bind resolved `@` mentions to a tool's `reference_layer_ids` parameter.

    Args:
        tool_name: Registered tool name.
        params: Raw tool parameters, mutated when the tool accepts references.
        reference_layer_ids: Layer ids resolved from prompt mentions.

    Returns:
        True when the tool accepts reference layers and parameters were updated.
    """
    spec = tool_registry.get(tool_name)
    if (
        spec is None
        or "reference_layer_ids" not in spec.params_schema.model_fields
        or not reference_layer_ids
    ):
        return False
    raw_existing = params.get("reference_layer_ids")
    merged: list[str] = (
        [str(item) for item in raw_existing] if isinstance(raw_existing, list) else []
    )
    for layer_id in reference_layer_ids:
        if layer_id not in merged:
            merged.append(layer_id)
    params["reference_layer_ids"] = merged[:4]
    return True


def _explicit_layer_ids(prompt: str, document: LayerDocument) -> list[str]:
    """Return current layer ids explicitly named or described by role.

    Args:
        prompt: User follow-up text.
        document: Current layer document.

    Returns:
        Unique matching layer ids in document order.
    """
    folded = prompt.casefold()
    background_operation = bool(_BACKGROUND_OPERATION_RE.search(prompt))
    text_operation = bool(_TEXT_OPERATION_RE.search(prompt))
    matches: dict[str, None] = {}

    for layer in document.layers:
        name = layer.name.strip().casefold()
        if (
            len(name) < 2
            or not _mentions(folded, name)
            or not _mentions_unprefixed(folded, name)
        ):
            continue
        if background_operation and _is_background_layer(layer):
            continue
        if text_operation and _is_text_layer(layer):
            continue
        matches[layer.id] = None
    if matches:
        return list(matches)

    for key, keywords, roles in _ROLE_KEYWORDS:
        if key == "background" and background_operation:
            continue
        if key == "text" and text_operation:
            continue
        if not any(_mentions(folded, keyword) for keyword in keywords):
            continue
        for layer in document.layers:
            if layer.role in roles or (key == "text" and layer.kind == "text"):
                matches[layer.id] = None
    return list(matches)


def _has_strong_back_reference(prompt: str) -> bool:
    """Return whether the prompt contains an explicit back-reference.

    Args:
        prompt: User follow-up text.

    Returns:
        True when a strong pronoun or deictic phrase is present.
    """
    return any(pattern.search(prompt) for pattern in _STRONG_BACK_REFERENCE_PATTERNS)


def _has_back_reference(prompt: str) -> bool:
    """Return whether the prompt refers back to prior work.

    Args:
        prompt: User follow-up text.

    Returns:
        True for strong or weak back-references.
    """
    return _has_strong_back_reference(prompt) or any(
        pattern.search(prompt) for pattern in _WEAK_BACK_REFERENCE_PATTERNS
    )


def _is_selection_reference(prompt: str) -> bool:
    """Return whether the prompt refers to a selection.

    Args:
        prompt: User follow-up text.

    Returns:
        True when the prompt explicitly references the selection.
    """
    return bool(_SELECTION_REFERENCE_RE.search(prompt))


def is_locked_mutation_prompt(prompt: str) -> bool:
    """Return whether the prompt requests a mutation that locked layers reject.

    Args:
        prompt: User follow-up text.

    Returns:
        True for delete, visibility, opacity, or reorder requests.
    """
    return bool(_LOCKED_MUTATION_RE.search(prompt))


def _finalize_target(
    prompt: str,
    document: LayerDocument,
    layer_id: str,
) -> ReferenceResolution:
    """Validate a resolved layer against the current document and locks.

    Args:
        prompt: User follow-up text.
        document: Current layer document.
        layer_id: Resolved layer identifier.

    Returns:
        Resolved reference or a blocked resolution.
    """
    layer = _find_layer(document, layer_id)
    if layer is None:
        return ReferenceResolution(blocked="missing_layer")
    if layer.locked and is_locked_mutation_prompt(prompt):
        return ReferenceResolution(
            target_layer_id=layer.id,
            target_name=layer.name,
            blocked="locked",
        )
    return ReferenceResolution(target_layer_id=layer.id, target_name=layer.name)


def resolve_reference(
    prompt: str,
    document: LayerDocument | None,
    candidates: Sequence[EditCandidate],
    *,
    include_selection: bool,
    active_mask_id: uuid.UUID | None,
) -> ReferenceResolution | None:
    """Resolve a follow-up reference to a current layer or the active selection.

    Returns None when the prompt contains no supported reference or names
    several distinct layers, so ordinary instructions keep their existing
    behavior.

    Args:
        prompt: User follow-up text.
        document: Current layer document, or None when unavailable.
        candidates: Committed edits from the conversation window, oldest first.
        include_selection: Whether this turn allows selection context.
        active_mask_id: Active selection mask for the current revision, if any.

    Returns:
        Resolved reference, a blocked resolution, or None.
    """
    if not prompt.strip():
        return None

    if _is_selection_reference(prompt):
        if include_selection and active_mask_id is not None:
            return ReferenceResolution(selection_mask_id=active_mask_id)
        return ReferenceResolution(blocked="selection_unavailable")

    if document is None:
        return (
            ReferenceResolution(blocked="no_target")
            if _has_back_reference(prompt)
            else None
        )

    explicit_ids = _explicit_layer_ids(prompt, document)
    if len(explicit_ids) > 1:
        names = {
            layer.name
            for layer_id in explicit_ids
            if (layer := _find_layer(document, layer_id)) is not None
        }
        if len(names) == 1:
            return ReferenceResolution(blocked="ambiguous")
        # Distinct named targets form a compound instruction; the planner edits
        # them together, so this is not a reference ambiguity.
        return None
    if explicit_ids:
        return _finalize_target(prompt, document, explicit_ids[0])

    if not _has_back_reference(prompt):
        return None
    if not candidates:
        if _has_strong_back_reference(prompt):
            return ReferenceResolution(blocked="no_target")
        return None

    return _finalize_target(prompt, document, candidates[-1].layer_id)


def format_reference_context(
    document: LayerDocument,
    resolution: ReferenceResolution | None,
) -> str | None:
    """Format a model-facing line describing the resolved reference target.

    Args:
        document: Current layer document.
        resolution: Resolved reference.

    Returns:
        Compact reference description, or None when no layer target resolved.
    """
    if resolution is None or resolution.target_layer_id is None:
        return None
    layer = _find_layer(document, resolution.target_layer_id)
    if layer is None:
        return None
    transform = layer.transform
    details = [
        f"pos=({transform.x:.0f},{transform.y:.0f})",
        f"scale=({transform.scale_x:.2f},{transform.scale_y:.2f})",
    ]
    if abs(transform.rotation) > 1e-6:
        details.append(f"rot={transform.rotation:.1f}")
    adjustments = [
        f"{key}:{value:+.2f}"
        for key, value in layer.adjustments.model_dump().items()
        if isinstance(value, int | float) and abs(value) > 1e-6
    ]
    if adjustments:
        details.append(f"adj={{{', '.join(adjustments)}}}")
    if layer.locked:
        details.append("locked")
    return (
        f"reference target: {layer.id}={layer.name}({layer.role}) "
        f"{' '.join(details)}; use layer_id={layer.id} for the referenced edit"
    )


def reference_question(
    prompt: str,
    resolution: ReferenceResolution,
    document: LayerDocument | None,
) -> tuple[str, list[str]]:
    """Build a localized targeted question for an unusable reference.

    Args:
        prompt: User follow-up text.
        resolution: Blocked resolution.
        document: Current layer document, if available.

    Returns:
        Tuple of reply text and up to three layer-name options.
    """
    zh = is_chinese_prompt(prompt)
    options = (
        [layer.name for layer in document.layers][:3] if document is not None else []
    )
    if resolution.blocked == "selection_unavailable":
        if zh:
            return "当前没有可用于本轮的选区。请先框选区域, 或说明要调整的图层。", []
        return (
            "There is no active selection available for this turn. "
            "Select a region first or name the layer to edit.",
            [],
        )
    if resolution.blocked == "locked":
        name = resolution.target_name or resolution.target_layer_id or ""
        if zh:
            return (
                f"图层「{name}」已锁定, 无法执行这个修改。请先解锁或选择其他图层。",
                [],
            )
        return (
            f"Layer '{name}' is locked, so this edit cannot run. "
            "Unlock it or pick another layer.",
            [],
        )
    if resolution.blocked == "ambiguous":
        if zh:
            return "有多个图层都可能对应这个指代。请指定具体图层。", options
        return (
            "More than one layer matches that reference. Please name the layer.",
            options,
        )
    if resolution.blocked == "missing_layer":
        if zh:
            return (
                "「它」指向的图层在当前画布中已不存在。请重新指定要调整的图层。",
                options,
            )
        return (
            "The layer that reference points to is no longer on the canvas. "
            "Name the layer to edit.",
            options,
        )
    if zh:
        return "我没找到「它」对应的最近编辑。请说明要调整哪个图层。", options
    return (
        "I could not find a recent edit for that reference. "
        "Please name the layer to edit.",
        options,
    )


def apply_reference_target(
    tool_name: str,
    params: dict[str, Any],
    target_layer_id: str,
) -> TargetAction:
    """Fill or validate a tool's layer target against a resolved reference.

    Args:
        tool_name: Registered tool name.
        params: Raw tool parameters, mutated when a default target is filled.
        target_layer_id: Layer id resolved from the follow-up reference.

    Returns:
        `filled` when a default target was replaced, `matched` when the tool
        already targets the resolved layer, `conflict` when it targets another
        layer, or `not_applicable` when the tool does not address a layer.
    """
    spec = tool_registry.get(tool_name)
    if spec is None or "layer_id" not in spec.params_schema.model_fields:
        return "not_applicable"
    raw_target = params.get("layer_id")
    if raw_target is None or raw_target == "active_layer":
        params["layer_id"] = target_layer_id
        return "filled"
    return "matched" if raw_target == target_layer_id else "conflict"
