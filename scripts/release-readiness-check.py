#!/usr/bin/env python3
"""Zero-secret release readiness verification CLI for AI Photo Studio.

Uses only the Python standard library. Verifies API/SPA health, provider
capabilities, SAM2 .onnx/.wasm serving & strict CORS preflight headers,
object storage readiness, and Alembic migration head + ARQ worker heartbeat.
"""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import asdict, dataclass, field
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

CORE_PROVIDER_TASKS = ("generate", "remove_background", "inpaint")
SPLIT_WORKER_QUEUES: tuple[tuple[str, str], ...] = (
    ("q:io_cloud", "q:io_cloud:health-check"),
    ("q:local_cv", "q:local_cv:health-check"),
    ("q:batch_item", "q:batch_item:health-check"),
    ("q:control", "q:control:health-check"),
)
UNIFIED_WORKER_QUEUE = "arq:queue"
UNIFIED_WORKER_HEARTBEAT_KEY = f"{UNIFIED_WORKER_QUEUE}:health-check"
WORKER_TOPOLOGY_CHOICES: tuple[str, ...] = ("auto", "split", "unified")
_MAX_RESP_LINE_BYTES = 65536
_HTTP_ERRORS = (URLError, TimeoutError, http.client.HTTPException, OSError)
_ALEMBIC_LOG_LINE_RE = re.compile(
    r"^(?:DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL)\b", re.IGNORECASE
)
ORT_HTML_LEAK_RE = re.compile(
    r"""<(?:script|link)\b[^>]*(?:src|href)=["'][^"']*(?:ort|onnxruntime|\.wasm)[^"']*["']""",
    re.IGNORECASE,
)


@dataclass
class CheckResult:
    """Structured result for a single release readiness probe."""

    name: str
    status: str  # "PASS" | "WARN" | "FAIL" | "SKIP"
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_worker_topology(default: str = "auto") -> str:
    raw = os.environ.get("READINESS_WORKER_TOPOLOGY")
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower()


def normalize_origin(url: str) -> str:
    """Extract scheme and host origin from a URL string.

    Args:
        url: Input URL or origin string.

    Returns:
        Normalized origin string without trailing slash.
    """
    parsed = urlsplit(url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return url.strip().rstrip("/")


def redact_secrets(text: str, secrets: list[str]) -> str:
    """Replace non-trivial secret values in output text with ``[REDACTED]``.

    Args:
        text: Output text to sanitize.
        secrets: Secret strings to redact.

    Returns:
        Sanitized text with matching secrets redacted.
    """
    redacted = text
    for secret in sorted(set(secrets), key=len, reverse=True):
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _redact_obj(value: object, secrets: list[str]) -> object:
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, dict):
        return {
            _redact_obj(k, secrets): _redact_obj(v, secrets)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_obj(item, secrets) for item in value]
    return value


def _build_auth_headers(
    auth_token: str | None, session_cookie: str | None
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    if session_cookie:
        cookie_val = session_cookie.strip()
        if not cookie_val.startswith("access_token="):
            cookie_val = f"access_token={cookie_val}"
        headers["Cookie"] = cookie_val
    return headers


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], bytes]:
    req = Request(url, method=method, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), resp_headers, resp.read()
    except HTTPError as exc:
        resp_headers = (
            {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        )
        body = exc.read() if exc.fp is not None else b""
        return int(exc.code), resp_headers, body


def _format_http_error(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    return str(reason) if reason else str(exc)


def check_health_and_spa(base_url: str, timeout: float) -> CheckResult:
    """Verify API ``/api/health`` JSON and SPA ``/workspace`` HTML availability.

    Args:
        base_url: Public web/reverse-proxy base URL.
        timeout: Per-request timeout in seconds.

    Returns:
        ``CheckResult`` for the health check.
    """
    base = base_url.rstrip("/")
    try:
        status, _, body = _http_request(f"{base}/api/health", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult(
            "health", "FAIL", f"API health unreachable: {_format_http_error(exc)}"
        )
    if status != 200:
        return CheckResult("health", "FAIL", f"/api/health returned HTTP {status}")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return CheckResult("health", "FAIL", f"/api/health invalid JSON: {exc}")
    if "message" not in payload:
        return CheckResult(
            "health", "FAIL", "/api/health response missing 'message' field"
        )

    try:
        spa_status, spa_headers, _ = _http_request(f"{base}/workspace", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult(
            "health", "FAIL", f"SPA /workspace unreachable: {_format_http_error(exc)}"
        )
    ctype = spa_headers.get("content-type", "")
    if spa_status != 200 or not ctype.lower().startswith("text/html"):
        return CheckResult(
            "health",
            "FAIL",
            f"SPA /workspace returned HTTP {spa_status} with Content-Type '{ctype}'",
        )
    return CheckResult(
        "health",
        "PASS",
        "API /api/health and SPA /workspace are healthy",
        {"api_status": status, "spa_status": spa_status},
    )


def check_providers(
    api_url: str,
    *,
    auth_token: str | None,
    session_cookie: str | None,
    require_real_providers: bool,
    timeout: float,
) -> CheckResult:
    """Probe ``/api/providers/capabilities`` and enforce non-mock mode if strict.

    Args:
        api_url: API base URL.
        auth_token: Optional Personal Access Token.
        session_cookie: Optional JWT session cookie value.
        require_real_providers: If True, fail when providers resolve to mock.
        timeout: Per-request timeout in seconds.

    Returns:
        ``CheckResult`` for provider capabilities.
    """
    auth_headers = _build_auth_headers(auth_token, session_cookie)
    if not auth_headers:
        if require_real_providers:
            return CheckResult(
                "providers",
                "FAIL",
                "--require-real-providers requires --auth-token (PAT) or "
                "--session-cookie (JWT)",
            )
        return CheckResult(
            "providers",
            "SKIP",
            "No --auth-token or --session-cookie supplied; skipped authenticated "
            "provider probe",
        )

    url = f"{api_url.rstrip('/')}/api/providers/capabilities"
    try:
        status, _, body = _http_request(url, headers=auth_headers, timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult(
            "providers",
            "FAIL",
            f"Provider capabilities unreachable: {_format_http_error(exc)}",
        )
    if status != 200:
        return CheckResult(
            "providers", "FAIL", f"/api/providers/capabilities returned HTTP {status}"
        )

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return CheckResult(
            "providers", "FAIL", f"Invalid provider capabilities JSON: {exc}"
        )

    mode = str(payload.get("mode", ""))
    profile = str(payload.get("profile", ""))
    tasks_raw = payload.get("tasks", [])
    mock_core_tasks: list[str] = []
    if isinstance(tasks_raw, list):
        for item in tasks_raw:
            if isinstance(item, dict):
                tname = str(item.get("task", ""))
                if (
                    tname in CORE_PROVIDER_TASKS
                    and item.get("resolves_to_mock") is True
                ):
                    mock_core_tasks.append(tname)
    elif isinstance(tasks_raw, dict):
        for tname in CORE_PROVIDER_TASKS:
            tinfo = tasks_raw.get(tname)
            if isinstance(tinfo, dict) and tinfo.get("resolves_to_mock") is True:
                mock_core_tasks.append(tname)

    details = {"mode": mode, "profile": profile, "mock_core_tasks": mock_core_tasks}
    if require_real_providers and (mode == "mock" or mock_core_tasks):
        return CheckResult(
            "providers",
            "FAIL",
            f"Real providers required, but mode='{mode}' and mock core "
            f"tasks={mock_core_tasks}",
            details,
        )
    return CheckResult(
        "providers",
        "PASS",
        f"Provider capabilities verified (mode={mode}, profile={profile})",
        details,
    )


def check_sam_onnx_and_cors(
    base_url: str,
    api_url: str,
    origin: str,
    *,
    auth_token: str | None,
    session_cookie: str | None,
    wasm_path: str | None,
    require_sam_onnx: bool,
    timeout: float,
) -> CheckResult:
    """Verify SAM2 ONNX/WASM static delivery and strict credentialed CORS preflight.

    Args:
        base_url: Public web base URL.
        api_url: API base URL.
        origin: Origin header for CORS preflight.
        auth_token: Optional Personal Access Token.
        session_cookie: Optional JWT session cookie.
        wasm_path: Optional built ``.wasm`` asset path to inspect headers.
        require_sam_onnx: If True, fail instead of warn when decoder-model is 404.
        timeout: Per-request timeout in seconds.

    Returns:
        ``CheckResult`` for SAM2/WASM and CORS verification.
    """
    base = base_url.rstrip("/")
    api = api_url.rstrip("/")
    issues: list[str] = []
    warnings: list[str] = []
    details: dict[str, Any] = {}

    # 1. Index HTML ONNX/WASM preload leak check
    try:
        idx_status, _, idx_body = _http_request(f"{base}/index.html", timeout=timeout)
        if idx_status != 200:
            issues.append(f"/index.html returned HTTP {idx_status}")
        else:
            html_text = idx_body.decode("utf-8", errors="replace")
            if ORT_HTML_LEAK_RE.search(html_text):
                issues.append(
                    "/index.html references ort/onnxruntime/.wasm in script or link tag"
                )
    except _HTTP_ERRORS as exc:
        issues.append(f"/index.html unreachable: {_format_http_error(exc)}")

    # 2. Nonexistent .wasm MUST return 404 (never SPA index.html)
    try:
        miss_status, _, _ = _http_request(
            f"{base}/assets/__readiness_nonexistent__.wasm", timeout=timeout
        )
        details["missing_wasm_status"] = miss_status
        if miss_status != 404:
            issues.append(
                f"Nonexistent .wasm returned HTTP {miss_status} (expected 404)"
            )
    except _HTTP_ERRORS as exc:
        issues.append(f"Missing .wasm probe failed: {_format_http_error(exc)}")

    # 3. Optional built .wasm MIME + gzip + immutable Cache-Control check
    if wasm_path:
        wpath = wasm_path if wasm_path.startswith("/") else f"/{wasm_path}"
        try:
            w_status, w_headers, _ = _http_request(
                f"{base}{wpath}", headers={"Accept-Encoding": "gzip"}, timeout=timeout
            )
            details["wasm_status"] = w_status
            if w_status != 200:
                issues.append(f"WASM asset {wpath} returned HTTP {w_status}")
            else:
                if "application/wasm" not in w_headers.get("content-type", "").lower():
                    issues.append(
                        f"WASM Content-Type mismatch: {w_headers.get('content-type')}"
                    )
                if "immutable" not in w_headers.get("cache-control", "").lower():
                    issues.append(
                        "WASM Cache-Control missing immutable: "
                        f"{w_headers.get('cache-control')}"
                    )
                if "gzip" not in w_headers.get("content-encoding", "").lower():
                    issues.append(
                        "WASM Content-Encoding missing gzip: "
                        f"{w_headers.get('content-encoding')}"
                    )
        except _HTTP_ERRORS as exc:
            issues.append(f"WASM asset probe failed: {_format_http_error(exc)}")

    # 4. SAM2 .onnx decoder endpoint (when authenticated)
    auth_headers = _build_auth_headers(auth_token, session_cookie)
    if auth_headers:
        try:
            onnx_status, onnx_headers, onnx_body = _http_request(
                f"{api}/api/sessions/segmentation/decoder-model",
                headers=auth_headers,
                timeout=timeout,
            )
            details["sam_onnx_status"] = onnx_status
            if onnx_status == 200:
                if (
                    "application/octet-stream"
                    not in onnx_headers.get("content-type", "").lower()
                ):
                    issues.append(
                        "SAM ONNX Content-Type mismatch: "
                        f"{onnx_headers.get('content-type')}"
                    )
                if len(onnx_body) == 0:
                    issues.append("SAM ONNX decoder-model returned empty body")
                if not onnx_headers.get("cache-control"):
                    issues.append("SAM ONNX decoder-model missing Cache-Control header")
            elif onnx_status == 404:
                msg = (
                    "SAM2 decoder-model returned 404 "
                    "(editor falls back to SAM Click Mode)"
                )
                if require_sam_onnx:
                    issues.append(msg)
                else:
                    warnings.append(msg)
            else:
                issues.append(
                    f"SAM2 decoder-model returned unexpected HTTP {onnx_status}"
                )
        except _HTTP_ERRORS as exc:
            issues.append(f"SAM2 decoder-model probe failed: {_format_http_error(exc)}")
    elif require_sam_onnx:
        issues.append("--require-sam-onnx requires --auth-token or --session-cookie")

    # 5. Strict CORS preflight (allow_credentials=True requires exact origin, never '*')
    try:
        cors_status, cors_headers, _ = _http_request(
            f"{api}/api/health",
            method="OPTIONS",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
            timeout=timeout,
        )
        acao = cors_headers.get("access-control-allow-origin", "")
        acac = cors_headers.get("access-control-allow-credentials", "")
        details["cors_status"] = cors_status
        details["cors_allow_origin"] = acao
        details["cors_allow_credentials"] = acac
        if acao != origin:
            issues.append(
                f"CORS preflight Access-Control-Allow-Origin='{acao}' "
                f"does not exactly match '{origin}'"
            )
        if acac.lower() != "true":
            issues.append(
                f"CORS preflight Access-Control-Allow-Credentials='{acac}' "
                "must be 'true'"
            )
    except _HTTP_ERRORS as exc:
        issues.append(f"CORS preflight probe failed: {_format_http_error(exc)}")

    if issues:
        return CheckResult("sam_onnx_and_cors", "FAIL", "; ".join(issues), details)
    if warnings:
        return CheckResult("sam_onnx_and_cors", "WARN", "; ".join(warnings), details)
    return CheckResult(
        "sam_onnx_and_cors",
        "PASS",
        "SAM2/WASM serving and CORS preflight verified",
        details,
    )


def check_storage(
    *, enabled: bool, local_storage_dir: str, timeout: float
) -> CheckResult:
    """Verify local storage writability or S3/R2 object storage reachability.

    Args:
        enabled: Whether storage verification is enabled.
        local_storage_dir: Directory path when ``STORAGE_PROVIDER=local``.
        timeout: Per-request timeout in seconds.

    Returns:
        ``CheckResult`` for storage readiness.
    """
    if not enabled:
        return CheckResult(
            "storage", "SKIP", "Storage check not enabled (--check-storage)"
        )

    provider = os.environ.get("STORAGE_PROVIDER", "local").strip().lower()
    if provider == "local":
        target = Path(local_storage_dir).expanduser()
        if not target.exists() or not target.is_dir():
            return CheckResult(
                "storage", "FAIL", f"Local storage directory does not exist: {target}"
            )
        sentinel_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".readiness-probe-", dir=target, delete=False
            ) as tmp:
                sentinel_path = Path(tmp.name)
                tmp.write(b"ok")
            if sentinel_path.read_bytes() != b"ok":
                return CheckResult(
                    "storage", "FAIL", f"Local storage read-back mismatch in {target}"
                )
        except OSError as exc:
            return CheckResult(
                "storage",
                "FAIL",
                f"Local storage write probe failed in {target}: {exc}",
            )
        finally:
            if sentinel_path is not None:
                with contextlib.suppress(OSError):
                    sentinel_path.unlink(missing_ok=True)
        return CheckResult(
            "storage",
            "PASS",
            f"Local storage writable: {target}",
            {"provider": "local"},
        )

    bucket = os.environ.get("STORAGE_BUCKET", "").strip()
    endpoint = os.environ.get("STORAGE_ENDPOINT_URL", "").strip()
    if not bucket or not endpoint:
        return CheckResult(
            "storage",
            "FAIL",
            f"STORAGE_PROVIDER={provider} requires STORAGE_BUCKET and "
            "STORAGE_ENDPOINT_URL",
        )
    probe_url = f"{endpoint.rstrip('/')}/{bucket}"
    try:
        status, _, _ = _http_request(probe_url, method="HEAD", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult(
            "storage", "FAIL", f"S3/R2 endpoint unreachable: {_format_http_error(exc)}"
        )
    # Unsigned S3/R2 HEAD requests commonly return 403, proving reachability.
    if status in {200, 301, 302, 403}:
        return CheckResult(
            "storage",
            "PASS",
            f"Object storage endpoint reachable (provider={provider}, HTTP {status})",
            {"provider": provider, "http_status": status},
        )
    return CheckResult(
        "storage",
        "FAIL",
        f"Object storage endpoint returned unexpected HTTP {status}",
        {"provider": provider, "http_status": status},
    )


def _send_resp(sock: socket.socket, *args: str) -> str:
    payload = [f"*{len(args)}\r\n".encode()]
    for arg in args:
        raw = arg.encode("utf-8")
        payload.append(f"${len(raw)}\r\n".encode() + raw + b"\r\n")
    sock.sendall(b"".join(payload))
    buf = bytearray()
    while b"\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_RESP_LINE_BYTES:
            raise ValueError("Redis RESP reply exceeded maximum line length")
    if b"\r\n" not in buf:
        return ""
    line, _ = bytes(buf).split(b"\r\n", 1)
    return line.decode("utf-8", errors="replace").strip()


def _probe_exists_key(sock: socket.socket, key: str) -> tuple[bool | None, str | None]:
    resp = _send_resp(sock, "EXISTS", key)
    if resp == ":1":
        return True, None
    if resp == ":0":
        return False, None
    return None, f"Unexpected Redis EXISTS reply for '{key}': '{resp}'"


def probe_redis_arq_heartbeat_status(
    redis_url: str,
    timeout: float = 5.0,
    *,
    worker_topology: str = "auto",
) -> tuple[bool, str, dict[str, Any]]:
    """Probe Redis for ARQ worker heartbeats across split or unified topologies.

    Args:
        redis_url: Redis connection URL (``redis://`` or ``rediss://``).
        timeout: Socket connect and read timeout in seconds.
        worker_topology: One of ``auto``, ``split``, or ``unified``.

    Returns:
        Tuple of ``(ok, summary_message, heartbeat_details)``.
    """
    topology = worker_topology.strip().lower()
    if topology not in WORKER_TOPOLOGY_CHOICES:
        return (
            False,
            f"Unsupported worker topology '{worker_topology}' "
            f"(expected one of: {', '.join(WORKER_TOPOLOGY_CHOICES)})",
            {
                "requested_topology": topology,
                "detected_topology": "invalid",
                "queues": {},
                "missing_queues": [],
            },
        )

    parsed = urlsplit(redis_url)
    if parsed.scheme not in {"redis", "rediss"}:
        return (
            False,
            f"Unsupported Redis URL scheme: {parsed.scheme}",
            {
                "requested_topology": topology,
                "detected_topology": "none",
                "queues": {},
                "missing_queues": [],
            },
        )
    host = parsed.hostname or "127.0.0.1"
    try:
        port = parsed.port or 6379
    except ValueError as exc:
        return (
            False,
            f"Invalid Redis port in URL: {exc}",
            {
                "requested_topology": topology,
                "detected_topology": "none",
                "queues": {},
                "missing_queues": [],
            },
        )
    db_index = 0
    if parsed.path and parsed.path.strip("/"):
        try:
            db_index = int(parsed.path.strip("/").split("/")[0])
        except ValueError:
            return (
                False,
                f"Invalid Redis DB index in path: {parsed.path}",
                {
                    "requested_topology": topology,
                    "detected_topology": "none",
                    "queues": {},
                    "missing_queues": [],
                },
            )
        if db_index < 0:
            return (
                False,
                f"Invalid Redis DB index in path: {parsed.path}",
                {
                    "requested_topology": topology,
                    "detected_topology": "none",
                    "queues": {},
                    "missing_queues": [],
                },
            )

    raw_sock = socket.create_connection((host, port), timeout=timeout)
    sock: socket.socket = raw_sock
    try:
        if parsed.scheme == "rediss":
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        if parsed.password is not None:
            password = unquote(parsed.password)
            if parsed.username:
                auth_resp = _send_resp(sock, "AUTH", unquote(parsed.username), password)
            else:
                auth_resp = _send_resp(sock, "AUTH", password)
            if auth_resp != "+OK":
                return (
                    False,
                    f"Redis AUTH failed: {auth_resp}",
                    {
                        "requested_topology": topology,
                        "detected_topology": "none",
                        "queues": {},
                        "missing_queues": [],
                    },
                )
        if db_index > 0:
            sel_resp = _send_resp(sock, "SELECT", str(db_index))
            if sel_resp != "+OK":
                return (
                    False,
                    f"Redis SELECT {db_index} failed: {sel_resp}",
                    {
                        "requested_topology": topology,
                        "detected_topology": "none",
                        "queues": {},
                        "missing_queues": [],
                    },
                )

        if topology == "unified":
            present, err = _probe_exists_key(sock, UNIFIED_WORKER_HEARTBEAT_KEY)
            if err is not None:
                return (
                    False,
                    err,
                    {
                        "requested_topology": topology,
                        "detected_topology": "unified",
                        "queues": {},
                        "missing_queues": [UNIFIED_WORKER_QUEUE],
                    },
                )
            is_present = bool(present)
            details = {
                "requested_topology": topology,
                "detected_topology": "unified",
                "queues": {UNIFIED_WORKER_HEARTBEAT_KEY: is_present},
                "missing_queues": [] if is_present else [UNIFIED_WORKER_QUEUE],
            }
            if is_present:
                return (
                    True,
                    "ARQ unified worker heartbeat key present in Redis "
                    f"({UNIFIED_WORKER_HEARTBEAT_KEY})",
                    details,
                )
            return (
                False,
                "ARQ unified worker heartbeat missing "
                f"({UNIFIED_WORKER_HEARTBEAT_KEY})",
                details,
            )

        queues: dict[str, bool] = {}
        missing_split: list[str] = []
        for queue_name, hb_key in SPLIT_WORKER_QUEUES:
            present, err = _probe_exists_key(sock, hb_key)
            if err is not None:
                return (
                    False,
                    err,
                    {
                        "requested_topology": topology,
                        "detected_topology": "split" if topology == "split" else "none",
                        "queues": queues,
                        "missing_queues": missing_split,
                    },
                )
            is_present = bool(present)
            queues[hb_key] = is_present
            if not is_present:
                missing_split.append(queue_name)

        if topology == "split" or any(queues.values()):
            details = {
                "requested_topology": topology,
                "detected_topology": "split",
                "queues": queues,
                "missing_queues": missing_split,
            }
            if not missing_split:
                queue_names = ", ".join(q for q, _ in SPLIT_WORKER_QUEUES)
                return (
                    True,
                    "ARQ split 4-queue worker heartbeats present in Redis "
                    f"({queue_names})",
                    details,
                )
            return (
                False,
                "ARQ split worker heartbeat missing for queue(s): "
                f"{', '.join(missing_split)}",
                details,
            )

        # Auto mode fallback: no split heartbeat keys exist, check unified queue key.
        unified_present, err = _probe_exists_key(sock, UNIFIED_WORKER_HEARTBEAT_KEY)
        if err is not None:
            return (
                False,
                err,
                {
                    "requested_topology": topology,
                    "detected_topology": "none",
                    "queues": queues,
                    "missing_queues": [*missing_split, UNIFIED_WORKER_QUEUE],
                },
            )
        is_unified = bool(unified_present)
        queues[UNIFIED_WORKER_HEARTBEAT_KEY] = is_unified
        if is_unified:
            return (
                True,
                "ARQ unified worker heartbeat key present in Redis "
                f"({UNIFIED_WORKER_HEARTBEAT_KEY})",
                {
                    "requested_topology": topology,
                    "detected_topology": "unified",
                    "queues": queues,
                    "missing_queues": [],
                },
            )
        queue_names = ", ".join(q for q, _ in SPLIT_WORKER_QUEUES)
        return (
            False,
            f"ARQ worker heartbeat missing for all 4 split queues ({queue_names}) "
            f"and unified queue ({UNIFIED_WORKER_HEARTBEAT_KEY})",
            {
                "requested_topology": topology,
                "detected_topology": "none",
                "queues": queues,
                "missing_queues": [*missing_split, UNIFIED_WORKER_QUEUE],
            },
        )
    finally:
        sock.close()


def probe_redis_arq_heartbeat(
    redis_url: str,
    timeout: float = 5.0,
    *,
    worker_topology: str = "auto",
) -> tuple[bool, str]:
    """Probe Redis for ARQ worker heartbeats and return ``(ok, message)``.

    Args:
        redis_url: Redis connection URL (``redis://`` or ``rediss://``).
        timeout: Socket connect and read timeout in seconds.
        worker_topology: One of ``auto``, ``split``, or ``unified``.

    Returns:
        Tuple of ``(ok, summary_message)``.
    """
    ok, msg, _ = probe_redis_arq_heartbeat_status(
        redis_url, timeout=timeout, worker_topology=worker_topology
    )
    return ok, msg


def _parse_alembic_revisions(output: str) -> list[str]:
    revs: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or _ALEMBIC_LOG_LINE_RE.match(stripped):
            continue
        token = stripped.split(" ", 1)[0]
        if token and re.fullmatch(r"[0-9A-Za-z_]+", token):
            revs.append(token)
    return revs


def check_migrations_and_worker(
    *,
    check_alembic: bool,
    alembic_cmd: str,
    backend_dir: str,
    redis_url: str | None,
    timeout: float,
    worker_topology: str = "auto",
) -> CheckResult:
    """Verify Alembic head alignment and Redis ARQ worker heartbeats.

    Args:
        check_alembic: Whether to run ``alembic current`` vs ``alembic heads``.
        alembic_cmd: Command prefix for invoking Alembic.
        backend_dir: Backend working directory for Alembic execution.
        redis_url: Optional Redis URL for ARQ heartbeat probing.
        timeout: Per-probe timeout in seconds.
        worker_topology: Worker heartbeat topology (``auto``, ``split``, ``unified``).

    Returns:
        ``CheckResult`` for migrations and worker health.
    """
    if not check_alembic and not redis_url:
        return CheckResult(
            "migrations_and_worker",
            "SKIP",
            "Neither --check-alembic nor --redis-url specified",
        )

    issues: list[str] = []
    details: dict[str, Any] = {}

    if check_alembic:
        base_cmd = shlex.split(alembic_cmd)
        try:
            cur = subprocess.run(
                [*base_cmd, "current"],
                cwd=backend_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            heads = subprocess.run(
                [*base_cmd, "heads"],
                cwd=backend_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if cur.returncode != 0:
                issues.append(f"alembic current failed (exit {cur.returncode})")
            elif heads.returncode != 0:
                issues.append(f"alembic heads failed (exit {heads.returncode})")
            else:
                cur_revs = _parse_alembic_revisions(cur.stdout)
                head_revs = _parse_alembic_revisions(heads.stdout)
                details["alembic_current"] = cur_revs
                details["alembic_heads"] = head_revs
                if len(head_revs) != 1 or cur_revs != head_revs:
                    issues.append(
                        f"Alembic revision mismatch: current={cur_revs} "
                        f"vs heads={head_revs}"
                    )
        except (OSError, subprocess.SubprocessError) as exc:
            issues.append(f"Alembic execution error: {exc}")

    if redis_url:
        try:
            ok, msg, hb_details = probe_redis_arq_heartbeat_status(
                redis_url,
                timeout=timeout,
                worker_topology=worker_topology,
            )
            details["worker_heartbeat"] = ok
            details["worker_topology"] = hb_details.get(
                "detected_topology", worker_topology
            )
            details["worker_heartbeat_details"] = hb_details
            if not ok:
                issues.append(msg)
        except (OSError, ValueError) as exc:
            details["worker_heartbeat"] = False
            details["worker_topology"] = worker_topology
            issues.append(f"Redis heartbeat probe failed: {exc}")

    if issues:
        return CheckResult("migrations_and_worker", "FAIL", "; ".join(issues), details)
    return CheckResult(
        "migrations_and_worker",
        "PASS",
        "Migrations and worker heartbeat verified",
        details,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for release readiness checks.

    Returns:
        Configured ``argparse.ArgumentParser`` instance.
    """
    parser = argparse.ArgumentParser(
        description="Zero-secret release readiness verifier for AI Photo Studio."
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("READINESS_BASE_URL", "http://127.0.0.1:3000"),
        help="Public web/reverse-proxy base URL (env: READINESS_BASE_URL)",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("READINESS_API_URL"),
        help="Direct API base URL if distinct from --base-url (env: READINESS_API_URL)",
    )
    parser.add_argument(
        "--origin",
        default=os.environ.get("READINESS_CORS_ORIGIN"),
        help="Origin header for CORS preflight check (env: READINESS_CORS_ORIGIN)",
    )
    parser.add_argument(
        "--auth-token",
        default=os.environ.get("READINESS_AUTH_TOKEN"),
        help=(
            "Personal Access Token (PAT) sent as Authorization: Bearer "
            "(env: READINESS_AUTH_TOKEN)"
        ),
    )
    parser.add_argument(
        "--session-cookie",
        default=os.environ.get("READINESS_SESSION_COOKIE"),
        help=(
            "JWT session cookie value sent as Cookie: "
            "access_token=<jwt> (env: READINESS_SESSION_COOKIE)"
        ),
    )
    parser.add_argument(
        "--wasm-path",
        default=os.environ.get("READINESS_WASM_PATH"),
        help=(
            "Optional built .wasm asset path under --base-url to verify "
            "MIME/gzip/Cache-Control"
        ),
    )
    parser.add_argument(
        "--local-storage-dir",
        default=os.environ.get("LOCAL_STORAGE_DIR", "backend/storage"),
        help="Local storage directory for write-probe when STORAGE_PROVIDER=local",
    )
    parser.add_argument(
        "--require-real-providers",
        action="store_true",
        default=_env_bool("READINESS_REQUIRE_REAL_PROVIDERS"),
        help="Fail if provider mode is mock or core tasks resolve to mock",
    )
    parser.add_argument(
        "--require-sam-onnx",
        action="store_true",
        default=_env_bool("READINESS_REQUIRE_SAM_ONNX"),
        help="Fail instead of warn if SAM2 decoder-model returns 404",
    )
    parser.add_argument(
        "--check-alembic",
        action="store_true",
        default=_env_bool("READINESS_CHECK_ALEMBIC"),
        help="Verify Alembic current revision matches single head",
    )
    parser.add_argument(
        "--alembic-cmd",
        default=os.environ.get("READINESS_ALEMBIC_CMD", "uv run alembic"),
        help="Command prefix for running Alembic (default: 'uv run alembic')",
    )
    parser.add_argument(
        "--backend-dir",
        default=os.environ.get("READINESS_BACKEND_DIR", "backend"),
        help="Backend working directory for Alembic commands",
    )
    parser.add_argument(
        "--check-storage",
        action="store_true",
        default=_env_bool("READINESS_CHECK_STORAGE"),
        help="Verify local storage writability or S3/R2 endpoint reachability",
    )
    parser.add_argument(
        "--redis-url",
        default=os.environ.get("REDIS_URL"),
        help="Redis URL (redis:// or rediss://) to verify ARQ worker heartbeat keys",
    )
    parser.add_argument(
        "--worker-topology",
        choices=WORKER_TOPOLOGY_CHOICES,
        default=_env_worker_topology(),
        help=(
            "ARQ worker heartbeat topology: auto (4 split queues if any exist, "
            "else unified), split (require all 4 q:*:health-check keys), or "
            "unified (arq:queue:health-check) (env: READINESS_WORKER_TOPOLOGY)"
        ),
    )
    parser.add_argument(
        "--timeout", type=float, default=10.0, help="Per-probe timeout in seconds"
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON summary"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run all configured release readiness checks and print a redacted report.

    Args:
        argv: Optional CLI argument list; defaults to ``sys.argv[1:]``.

    Returns:
        Exit code ``0`` when all checks pass/warn/skip, or ``1`` on any failure.
    """
    args = build_parser().parse_args(argv)
    api_url = args.api_url or args.base_url
    origin = normalize_origin(args.origin or args.base_url)

    redis_password: str | None = None
    if args.redis_url:
        try:
            redis_password = urlsplit(args.redis_url).password
        except ValueError:
            redis_password = None
    secrets = [
        s
        for s in (
            args.auth_token,
            args.session_cookie,
            redis_password,
            unquote(redis_password) if redis_password else None,
            os.environ.get("STORAGE_ACCESS_KEY"),
            os.environ.get("STORAGE_SECRET_KEY"),
        )
        if s
    ]

    results = [
        check_health_and_spa(args.base_url, args.timeout),
        check_providers(
            api_url,
            auth_token=args.auth_token,
            session_cookie=args.session_cookie,
            require_real_providers=args.require_real_providers,
            timeout=args.timeout,
        ),
        check_sam_onnx_and_cors(
            args.base_url,
            api_url,
            origin,
            auth_token=args.auth_token,
            session_cookie=args.session_cookie,
            wasm_path=args.wasm_path,
            require_sam_onnx=args.require_sam_onnx,
            timeout=args.timeout,
        ),
        check_storage(
            enabled=args.check_storage,
            local_storage_dir=args.local_storage_dir,
            timeout=args.timeout,
        ),
        check_migrations_and_worker(
            check_alembic=args.check_alembic,
            alembic_cmd=args.alembic_cmd,
            backend_dir=args.backend_dir,
            redis_url=args.redis_url,
            timeout=args.timeout,
            worker_topology=args.worker_topology,
        ),
    ]

    failed = any(r.status == "FAIL" for r in results)
    if args.json:
        redacted_checks = [_redact_obj(asdict(r), secrets) for r in results]
        output = json.dumps(
            {
                "overall": "FAIL" if failed else "PASS",
                "checks": redacted_checks,
            },
            indent=2,
        )
        print(redact_secrets(output, secrets))
    else:
        for res in results:
            line = f"[{res.status:4s}] {res.name}: {res.summary}"
            print(redact_secrets(line, secrets))
        print(f"\nOverall: {'FAIL' if failed else 'PASS'}")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
