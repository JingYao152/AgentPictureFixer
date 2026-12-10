"""Pydantic response schemas for the user-level usage and cost dashboard."""

from __future__ import annotations

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field


class UsageTotals(BaseModel):
    """Aggregate KPI metrics across the requested time window."""

    model_config = ConfigDict(extra="forbid")

    total_runs: int = Field(ge=0, description="Total asynchronous AI tool runs")
    succeeded_runs: int = Field(ge=0, description="Completed runs")
    failed_runs: int = Field(ge=0, description="Failed runs")
    success_rate: float = Field(
        ge=0.0, le=1.0, description="Fraction of terminal runs that succeeded"
    )
    total_estimated_cost: float = Field(
        ge=0.0, description="Estimated cumulative cost in USD"
    )
    avg_duration_ms: int | None = Field(
        default=None, description="Average run duration in milliseconds"
    )
    total_sessions: int = Field(ge=0, description="Total editing sessions owned")
    total_batch_jobs: int = Field(
        ge=0, description="Batch jobs created within the window"
    )
    total_batch_items_processed: int = Field(
        ge=0, description="Batch items succeeded within the window"
    )
    asset_count: int = Field(ge=0, description="Total stored assets owned")
    storage_bytes: int = Field(ge=0, description="Total bytes stored across assets")


class QuotaUsageView(BaseModel):
    """Live per-user queue quota consumption snapshot."""

    model_config = ConfigDict(extra="forbid")

    active_queued_runs: int = Field(ge=0, description="Currently queued runs")
    active_running_runs: int = Field(ge=0, description="Currently running runs")
    max_queued_runs: int = Field(ge=1, description="Configured per-user queue limit")
    utilization_ratio: float = Field(
        ge=0.0, description="Active queued runs divided by max_queued_runs"
    )


class DailyUsagePoint(BaseModel):
    """Single UTC calendar day bucket in the usage time series."""

    model_config = ConfigDict(extra="forbid")

    date: str = Field(description="ISO calendar date (YYYY-MM-DD, UTC)")
    run_count: int = Field(ge=0)
    succeeded_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    estimated_cost: float = Field(ge=0.0)


class ToolUsageBreakdown(BaseModel):
    """Aggregated run volume and estimated spend per tool name."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    run_count: int = Field(ge=0)
    succeeded_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    estimated_cost: float = Field(ge=0.0)
    avg_duration_ms: int | None = None


class SourceUsageBreakdown(BaseModel):
    """Aggregated run volume and estimated spend per provider source."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(description="Provider provenance (e.g. cloud, local, mock)")
    run_count: int = Field(ge=0)
    estimated_cost: float = Field(ge=0.0)


class RecentRunItem(BaseModel):
    """Recent tool run entry for drill-down inspection."""

    model_config = ConfigDict(extra="forbid")

    tool_run_id: uuid.UUID
    session_id: uuid.UUID
    tool_name: str
    status: str
    source: str | None = None
    estimated_cost: float = Field(ge=0.0)
    duration_ms: int | None = None
    created_at: datetime


class UsageSummaryResponse(BaseModel):
    """Complete user-level usage, quota, and estimated cost summary."""

    model_config = ConfigDict(extra="forbid")

    window_days: int = Field(description="Requested lookback window in days")
    currency: str = Field(default="USD", description="Estimated cost currency code")
    pricing_disclaimer: str = Field(
        default=(
            "Costs are estimated from configured provider unit rates, "
            "not live cloud billing invoices."
        ),
        description="Transparent disclaimer regarding estimated spend",
    )
    totals: UsageTotals
    quota: QuotaUsageView
    daily_series: list[DailyUsagePoint] = Field(default_factory=list)
    by_tool: list[ToolUsageBreakdown] = Field(default_factory=list)
    by_source: list[SourceUsageBreakdown] = Field(default_factory=list)
    recent_runs: list[RecentRunItem] = Field(default_factory=list)
