"""API routers and endpoints."""

from app.api.agent import router as agent_router
from app.api.assets import router as assets_router
from app.api.auth import router as auth_router
from app.api.batch import router as batch_router
from app.api.brand_kits import router as brand_kits_router
from app.api.events import router as events_router
from app.api.execution_trace import router as execution_trace_router
from app.api.export import export_presets_router, router as export_router
from app.api.marketing_templates import router as marketing_templates_router
from app.api.plans import router as plans_router
from app.api.providers import router as providers_router
from app.api.segmentation import router as segmentation_router
from app.api.selection import router as selection_router
from app.api.sessions import router as sessions_router
from app.api.style_presets import router as style_presets_router
from app.api.tool_runs import router as tool_runs_router
from app.api.usage import router as usage_router

__all__ = [
    "agent_router",
    "assets_router",
    "auth_router",
    "batch_router",
    "brand_kits_router",
    "events_router",
    "execution_trace_router",
    "export_presets_router",
    "export_router",
    "marketing_templates_router",
    "plans_router",
    "providers_router",
    "segmentation_router",
    "selection_router",
    "sessions_router",
    "style_presets_router",
    "tool_runs_router",
    "usage_router",
]
