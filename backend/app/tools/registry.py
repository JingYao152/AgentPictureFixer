"""Centralized tool registry housing typed ToolSpec contracts and validators."""

from __future__ import annotations

import logging
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

ToolExecutionMode = Literal["SYNC_DOCUMENT", "ASYNC_WORKER"]
ToolCategory = Literal[
    "geometry", "color", "layer", "segmentation", "inpaint", "generate", "text"
]


class ToolSpec(BaseModel):
    """Specification contract for an editing tool."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    name: str = Field(description="Unique tool identifier")
    category: ToolCategory = Field(description="Functional category")
    execution_mode: ToolExecutionMode = Field(
        description="Sync in-memory or async worker execution mode"
    )
    description: str = Field(description="Human readable tool capability summary")
    params_schema: type[BaseModel] = Field(
        description="Pydantic schema class validating input arguments"
    )

    def validate_params(self, params: dict[str, Any]) -> BaseModel:
        """Validate an input dictionary against the tool's parameter schema.

        Args:
            params: Dictionary of input keyword arguments.

        Returns:
            Validated Pydantic model instance.
        """
        return self.params_schema.model_validate(params)


class ToolRegistry:
    """Singleton registry managing all 28 unified editing tools."""

    def __init__(self) -> None:
        """Initialize empty tool mapping."""
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        """Register a new ToolSpec in the catalog.

        Args:
            spec: ToolSpec definition.
        """
        if spec.name in self._tools:
            logger.warning("Overwriting existing tool registration: %s", spec.name)
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        """Retrieve a ToolSpec by name or None if absent.

        Args:
            name: Tool identifier string.

        Returns:
            Matching ToolSpec or None.
        """
        return self._tools.get(name)

    def get_required(self, name: str) -> ToolSpec:
        """Retrieve a ToolSpec by name or raise KeyError if missing.

        Args:
            name: Tool identifier string.

        Returns:
            Matching ToolSpec.

        Raises:
            KeyError: If tool is not registered.
        """
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' is not registered in ToolRegistry")
        return self._tools[name]

    def list_all(self) -> list[ToolSpec]:
        """List all registered tools in insertion order.

        Returns:
            List of all ToolSpec definitions.
        """
        return list(self._tools.values())

    def list_by_mode(self, mode: ToolExecutionMode) -> list[ToolSpec]:
        """Filter registered tools by execution mode.

        Args:
            mode: 'SYNC_DOCUMENT' or 'ASYNC_WORKER'.

        Returns:
            Filtered list of ToolSpec definitions.
        """
        return [t for t in self._tools.values() if t.execution_mode == mode]

    def clear(self) -> None:
        """Clear all registered tools (primarily used in testing)."""
        self._tools.clear()


tool_registry = ToolRegistry()
