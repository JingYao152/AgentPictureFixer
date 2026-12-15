"""Live Streamable HTTP `/mcp` full-stack studio workflow acceptance tests.

Run against an active local stack (`:8000` API + `apf-worker-lite` + PostgreSQL
+ Redis + remote CV / NIM / DashScope):

    E2E=1 pytest tests/e2e/test_live_mcp_workflow.py -v -s
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
from typing import TYPE_CHECKING, Any, cast

import httpx
import pytest
import pyvips

from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.image_svc import inspect_image_bytes
from app.services.plan_svc import apply_sync_tool_to_document
from app.tools.registry import tool_registry
from tests.e2e.helpers import (
    API_BASE_URL,
    STORAGE_ROOT,
    create_session,
    purge_live_user,
    register_live_user,
    upload_png,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.e2e.helpers import LiveBudget, LiveUser

MCP_ENDPOINT_URL = "http://127.0.0.1:8000/mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_HELPER_TOOL_NAMES = frozenset(
    {
        "list_sessions",
        "get_session_canvas",
        "get_selection",
        "wait_for_run",
        "export_session",
    }
)
MAX_WORKFLOW_GENERATIONS = 2

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run live Streamable HTTP MCP E2E tests",
    ),
]


def _parse_mcp_response(response: httpx.Response) -> dict[str, Any]:
    """Decode a Streamable HTTP MCP response from JSON or SSE `data:` framing.

    Args:
        response: Raw HTTP response from `POST /mcp`.

    Returns:
        Parsed JSON-RPC response object.

    Raises:
        AssertionError: When the response cannot be parsed as JSON-RPC.
    """
    content_type = response.headers.get("content-type", "")
    if "application/json" in content_type:
        return cast("dict[str, Any]", response.json())
    for line in response.text.splitlines():
        if line.startswith("data: "):
            return cast("dict[str, Any]", json.loads(line[len("data: ") :]))
    raise AssertionError(
        f"Unexpected Streamable HTTP MCP response ({response.status_code}, "
        f"{content_type}): {response.text[:400]}"
    )


class _StreamableMCPClient:
    """Minimal Streamable HTTP JSON-RPC client for live `/mcp` verification."""

    def __init__(self, token: str, endpoint: str = MCP_ENDPOINT_URL) -> None:
        self._endpoint = endpoint
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._next_id = 1

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 120.0,
    ) -> tuple[dict[str, Any], float]:
        """Send one JSON-RPC request to the Streamable HTTP endpoint.

        Args:
            method: JSON-RPC method name.
            params: Optional JSON-RPC params mapping.
            timeout: HTTP request timeout in seconds.

        Returns:
            Tuple of decoded JSON-RPC payload and elapsed latency in ms.
        """
        req_id = self._next_id
        self._next_id += 1
        started = time.perf_counter()
        response = httpx.post(
            self._endpoint,
            headers=self._headers,
            json={
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            },
            timeout=timeout,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert response.status_code == 200, (
            f"MCP {method} returned HTTP {response.status_code}: {response.text[:400]}"
        )
        payload = _parse_mcp_response(response)
        assert "error" not in payload, f"JSON-RPC error on {method}: {payload}"
        return payload, elapsed_ms

    def notify(self, method: str, params: dict[str, Any] | None = None) -> int:
        """Send one JSON-RPC notification without an `id`.

        Args:
            method: JSON-RPC notification method name.
            params: Optional JSON-RPC params mapping.

        Returns:
            HTTP response status code.
        """
        response = httpx.post(
            self._endpoint,
            headers=self._headers,
            json={"jsonrpc": "2.0", "method": method, "params": params or {}},
            timeout=15.0,
        )
        return response.status_code

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout: float = 120.0,
    ) -> tuple[dict[str, Any], bool, float]:
        """Invoke an MCP tool over Streamable HTTP.

        Args:
            name: MCP tool name.
            arguments: Tool argument dictionary.
            timeout: HTTP request timeout in seconds.

        Returns:
            Tuple of `(structured_content, is_error, elapsed_ms)`.
        """
        payload, elapsed_ms = self.request(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=timeout,
        )
        result = cast("dict[str, Any]", payload["result"])
        is_error = bool(result.get("isError", False))
        structured = cast("dict[str, Any]", result.get("structuredContent") or {})
        if not structured:
            content = cast("list[dict[str, Any]]", result.get("content") or [])
            if content and isinstance(content[0].get("text"), str):
                structured = cast("dict[str, Any]", json.loads(content[0]["text"]))
        return structured, is_error, elapsed_ms


def _build_ecommerce_poster_png() -> bytes:
    """Synthesize a crisp e-commerce product poster with headline text and subject.

    Returns:
        768x768 PNG bytes containing a high-contrast studio product bottle and
        readable `"SUMMER SALE"` headline text.
    """
    bg = pyvips.Image.black(768, 768).new_from_image([245, 240, 232]).cast("uchar")
    bottle_body = (
        pyvips.Image.black(220, 320).new_from_image([28, 54, 92]).cast("uchar")
    )
    bottle_cap = pyvips.Image.black(90, 60).new_from_image([196, 152, 68]).cast("uchar")
    bottle_label = (
        pyvips.Image.black(160, 120).new_from_image([255, 255, 255]).cast("uchar")
    )
    canvas = (
        bg.insert(bottle_body, 274, 340)
        .insert(bottle_cap, 339, 280)
        .insert(bottle_label, 304, 410)
    )
    glyphs = pyvips.Image.text(
        "SUMMER SALE", font="sans bold 64", width=660, align="centre"
    )
    text_patch = (glyphs > 128).ifthenelse([20, 20, 20], [245, 240, 232]).cast("uchar")
    canvas = canvas.insert(text_patch, 54, 70)
    return bytes(canvas.write_to_buffer(".png"))


def _cleanup_export_dirs(user_id: str) -> None:
    """Remove local export directories created by `export_session` for a test user."""
    candidates = [STORAGE_ROOT / "exports" / user_id]
    repo_root = Path(__file__).resolve().parents[3]
    dot_git = repo_root / ".git"
    if dot_git.is_file():
        raw = dot_git.read_text(encoding="utf-8").strip()
        if raw.startswith("gitdir:"):
            gitdir = (repo_root / raw.removeprefix("gitdir:").strip()).resolve()
            if len(gitdir.parents) >= 3 and gitdir.parents[1].name == ".git":
                main_storage = gitdir.parents[2] / "backend" / "storage"
                if main_storage.exists():
                    candidates.append(main_storage / "exports" / user_id)
    for path in candidates:
        shutil.rmtree(path, ignore_errors=True)


def _live_real_decompose_ready(user: LiveUser) -> bool:
    """Check whether the live stack exposes real non-mock decompose + OCR providers.

    Args:
        user: Authenticated live test user.

    Returns:
        True when both `decompose_layers` and `ocr` resolve to non-mock providers.
    """
    response = user.client.get("/providers/capabilities")
    assert response.status_code == 200, response.text
    tasks = {
        str(row["task"]): row
        for row in cast("list[dict[str, Any]]", response.json()["tasks"])
    }
    decompose = tasks.get("decompose_layers") or {}
    ocr = tasks.get("ocr") or {}
    return bool(
        decompose.get("providers")
        and not decompose.get("resolves_to_mock")
        and ocr.get("providers")
        and not ocr.get("resolves_to_mock")
    )


@pytest.fixture
def mcp_live_user(e2e_services: None) -> Iterator[LiveUser]:
    """Provide a disposable live user and purge DB rows + storage exports after.

    Yields:
        Authenticated live user for the test function.
    """
    del e2e_services
    user = register_live_user()
    try:
        yield user
    finally:
        _cleanup_export_dirs(user.user_id)
        purge_live_user(user)


def test_live_mcp_streamable_http_full_studio_workflow(
    mcp_live_user: LiveUser,
    live_budget: LiveBudget,
) -> None:
    """Drive PAT auth, 29-tool discovery, sync/async MCP edits, and PNG+PSD export."""
    if not _live_real_decompose_ready(mcp_live_user):
        pytest.skip("Live stack does not declare non-mock decompose_layers + ocr")

    # 1. PAT security gates: missing token -> 401, invalid token -> 401.
    unauth = httpx.post(
        MCP_ENDPOINT_URL,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        timeout=15.0,
    )
    assert unauth.status_code == 401
    assert unauth.json()["error_code"] == "auth.required"

    invalid = httpx.post(
        MCP_ENDPOINT_URL,
        headers={
            "Authorization": "Bearer ast_invalid_live_test_token",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        timeout=15.0,
    )
    assert invalid.status_code == 401
    assert invalid.json()["error_code"] == "auth.invalid_token"

    # Issue and immediately revoke a throwaway PAT to verify DB revocation -> 401.
    rev_issue = mcp_live_user.client.post(
        "/auth/tokens", json={"name": "live-mcp-revoke-check"}
    )
    assert rev_issue.status_code == 201, rev_issue.text
    rev_body = rev_issue.json()
    rev_delete = mcp_live_user.client.delete(f"/auth/tokens/{rev_body['id']}")
    assert rev_delete.status_code == 200, rev_delete.text
    rev_probe = httpx.post(
        MCP_ENDPOINT_URL,
        headers={
            "Authorization": f"Bearer {rev_body['token']}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        timeout=15.0,
    )
    assert rev_probe.status_code == 401
    assert rev_probe.json()["error_code"] == "auth.invalid_token"

    # 2. Issue active PAT and perform Streamable HTTP JSON-RPC handshake.
    pat_resp = mcp_live_user.client.post(
        "/auth/tokens", json={"name": "live-mcp-workflow"}
    )
    assert pat_resp.status_code == 201, pat_resp.text
    pat_data = pat_resp.json()
    pat_token = str(pat_data["token"])
    pat_id = str(pat_data["id"])
    assert pat_token.startswith("ast_")

    mcp = _StreamableMCPClient(pat_token)
    try:
        init_payload, init_ms = mcp.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "apf-live-mcp-e2e", "version": "0.2.0"},
            },
        )
        init_result = cast("dict[str, Any]", init_payload["result"])
        assert init_result["serverInfo"]["name"] == "ai-photo-studio"
        notify_status = mcp.notify("notifications/initialized")
        assert notify_status in {200, 202, 204}

        tools_payload, list_ms = mcp.request("tools/list", {})
        tools = cast("list[dict[str, Any]]", tools_payload["result"]["tools"])
        tool_map = {str(tool["name"]): tool for tool in tools}
        registry_names = {spec.name for spec in tool_registry.list_all()}
        assert len(registry_names) == 29
        assert registry_names <= set(tool_map)
        assert set(tool_map) >= MCP_HELPER_TOOL_NAMES
        assert len(tool_map) == len(registry_names) + len(MCP_HELPER_TOOL_NAMES)

        for name in registry_names:
            schema = cast("dict[str, Any]", tool_map[name]["inputSchema"])
            props = cast("dict[str, Any]", schema["properties"])
            required = set(cast("list[str]", schema.get("required", [])))
            assert "session_id" in props and "session_id" in required
            assert "base_revision_id" in props

        # 3. Upload synthetic e-commerce poster & create session.
        poster_bytes = _build_ecommerce_poster_png()
        asset_id = upload_png(mcp_live_user, poster_bytes, "ecommerce-poster.png")
        session_id = create_session(
            mcp_live_user,
            title="Live MCP E-Commerce Poster",
            asset_id=asset_id,
            width=768,
            height=768,
        )

        sessions_sc, is_err, _ = mcp.call_tool("list_sessions", {"limit": 10})
        assert not is_err, sessions_sc
        assert any(
            s["id"] == session_id
            for s in cast("list[dict[str, Any]]", sessions_sc["sessions"])
        )

        canvas0, is_err, _ = mcp.call_tool(
            "get_session_canvas", {"session_id": session_id}
        )
        assert not is_err, canvas0
        rev0 = str(canvas0["current_revision_id"])
        base_layer_id = str(cast("list[dict[str, Any]]", canvas0["layers"])[0]["id"])

        # 4a. Verify <20ms in-process LayerDocument mutation speed.
        sample_doc = LayerDocument(
            canvas_width=768,
            canvas_height=768,
            active_layer_id=base_layer_id,
            layers=[LayerNode(id=base_layer_id, name="Base")],
        )
        t_doc = time.perf_counter()
        mutated_doc = apply_sync_tool_to_document(
            sample_doc,
            "adjust_color",
            {"layer_id": base_layer_id, "exposure": 0.15, "contrast": 0.1},
        )
        doc_mutation_ms = (time.perf_counter() - t_doc) * 1000.0
        assert doc_mutation_ms < 20.0, (
            f"LayerDocument sync mutation took {doc_mutation_ms:.2f}ms (>=20ms)"
        )
        assert mutated_doc.layers[0].adjustments.exposure == pytest.approx(0.15)

        # 4b. Sync MCP tool advancing base_revision_id + stale rejection.
        sync_sc, is_err, sync_ms = mcp.call_tool(
            "adjust_color",
            {
                "session_id": session_id,
                "base_revision_id": rev0,
                "layer_id": base_layer_id,
                "exposure": 0.15,
                "contrast": 0.1,
            },
        )
        assert not is_err, sync_sc
        rev1 = str(sync_sc["revision_id"])
        assert rev1 != rev0
        assert int(sync_sc["revision_number"]) == 1

        stale_sc, stale_err, _ = mcp.call_tool(
            "adjust_color",
            {
                "session_id": session_id,
                "base_revision_id": rev0,
                "layer_id": base_layer_id,
                "exposure": 0.25,
            },
        )
        assert stale_err is True
        assert stale_sc["error_code"] == "session.revision_conflict"
        assert stale_sc["current_revision_id"] == rev1

        # 5. Async vision tool: real decompose_layers(include_text=True).
        # Cap real generation calls at <= 2 (decompose uses <= 2 inpaint steps).
        live_budget.charge(2)
        assert live_budget.used <= MAX_WORKFLOW_GENERATIONS

        enqueue_sc, is_err, enqueue_ms = mcp.call_tool(
            "decompose_layers",
            {
                "session_id": session_id,
                "base_revision_id": rev1,
                "include_text": True,
            },
        )
        assert not is_err, enqueue_sc
        assert enqueue_sc["status"] == "queued"
        run_id = str(enqueue_sc["tool_run_id"])

        wait_sc, is_err, wait_ms = mcp.call_tool(
            "wait_for_run",
            {"run_id": run_id, "timeout_seconds": 240},
            timeout=260.0,
        )
        assert not is_err, wait_sc
        assert wait_sc["status"] == "succeeded", wait_sc
        assert wait_sc["timed_out"] is False

        # Assert non-mock real provider provenance.
        run_result = cast("dict[str, Any]", wait_sc["result"])
        trace = cast("dict[str, Any]", run_result["trace"])
        sources = cast("list[str]", trace.get("sources") or [])
        attempts = cast("list[dict[str, Any]]", trace.get("attempts") or [])
        assert sources, f"Expected real provider provenance sources, got: {trace}"
        assert all("mock" not in src.lower() for src in sources), sources
        assert any(
            a.get("outcome") == "succeeded" and a.get("provider") != "mock"
            for a in attempts
        ), attempts

        # Assert editable OCR text layer and independent subject + background layers.
        canvas_after, is_err, _ = mcp.call_tool(
            "get_session_canvas", {"session_id": session_id}
        )
        assert not is_err, canvas_after
        rev2 = str(canvas_after["current_revision_id"])
        assert rev2 != rev1
        layers = cast("list[dict[str, Any]]", canvas_after["layers"])
        roles = {str(layer["role"]) for layer in layers}
        assert {"background", "subject", "text"} <= roles, layers
        subject_layers = [layer for layer in layers if layer["role"] == "subject"]
        assert any(bool(layer["has_asset"]) for layer in subject_layers), subject_layers
        text_layers = [layer for layer in layers if layer["role"] == "text"]
        assert any(
            "SUMMER" in str(layer.get("text") or "").upper() for layer in text_layers
        ), text_layers

        # 6. Export composite PNG and layered PSD via MCP and verify persisted bytes.
        png_sc, is_err, png_ms = mcp.call_tool(
            "export_session",
            {"session_id": session_id, "format": "png", "scale": 1.0},
        )
        assert not is_err, png_sc
        assert png_sc["format"] == "png"
        assert (int(png_sc["width"]), int(png_sc["height"])) == (768, 768)
        assert int(png_sc["file_size"]) > 0

        psd_sc, is_err, psd_ms = mcp.call_tool(
            "export_session",
            {"session_id": session_id, "format": "psd", "scale": 1.0},
        )
        assert not is_err, psd_sc
        assert psd_sc["format"] == "psd"
        assert psd_sc["mime_type"] == "image/vnd.adobe.photoshop"
        assert int(psd_sc["file_size"]) > 0

        # Download both exported artifacts via GET /api/assets/{asset_id}
        # and validate binary headers/dimensions.
        assert png_sc.get("download_url")
        assert psd_sc.get("download_url")
        png_download = mcp_live_user.client.get(f"/assets/{png_sc['asset_id']}")
        assert png_download.status_code == 200, (
            f"{API_BASE_URL}/assets/{png_sc['asset_id']}"
        )
        png_meta, _ = inspect_image_bytes(png_download.content)
        assert (png_meta.width, png_meta.height) == (768, 768)

        psd_download = mcp_live_user.client.get(f"/assets/{psd_sc['asset_id']}")
        assert psd_download.status_code == 200, (
            f"{API_BASE_URL}/assets/{psd_sc['asset_id']}"
        )
        assert psd_download.content[:4] == b"8BPS", "Invalid PSD magic header"
        assert len(psd_download.content) == int(psd_sc["file_size"])

        print(
            f"\n[LIVE-MCP-METRICS] init={init_ms:.1f}ms tools_list={list_ms:.1f}ms "
            f"tools={len(tool_map)} (29 editing + 5 helper) "
            f"doc_mut={doc_mutation_ms:.2f}ms sync_http={sync_ms:.1f}ms "
            f"enqueue={enqueue_ms:.1f}ms decompose_wait={wait_ms:.1f}ms "
            f"export_png={png_ms:.1f}ms ({png_sc['file_size']}B) "
            f"export_psd={psd_ms:.1f}ms ({psd_sc['file_size']}B) "
            f"sources={sources}"
        )
    finally:
        mcp_live_user.client.delete(f"/auth/tokens/{pat_id}")
