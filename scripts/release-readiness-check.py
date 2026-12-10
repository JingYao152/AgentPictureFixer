#!/usr/bin/env python3
"""Zero-secret release readiness verification CLI for AI Photo Studio.

Uses only the Python standard library. Verifies API/SPA health, provider
capabilities, SAM2 .onnx/.wasm serving & strict CORS preflight headers,
object storage readiness, and Alembic migration head + ARQ worker heartbeat.
"""

from __future__ import annotations

import argparse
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
    name: str
    status: str  # "PASS" | "WARN" | "FAIL" | "SKIP"
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def normalize_origin(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return url.strip().rstrip("/")


def redact_secrets(text: str, secrets: list[str]) -> str:
    redacted = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _build_auth_headers(auth_token: str | None, session_cookie: str | None) -> dict[str, str]:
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
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        body = exc.read() if exc.fp is not None else b""
        return int(exc.code), resp_headers, body


def _format_http_error(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    return str(reason) if reason else str(exc)


def check_health_and_spa(base_url: str, timeout: float) -> CheckResult:
    base = base_url.rstrip("/")
    try:
        status, _, body = _http_request(f"{base}/api/health", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult("health", "FAIL", f"API health unreachable: {_format_http_error(exc)}")
    if status != 200:
        return CheckResult("health", "FAIL", f"/api/health returned HTTP {status}")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return CheckResult("health", "FAIL", f"/api/health invalid JSON: {exc}")
    if "message" not in payload:
        return CheckResult("health", "FAIL", "/api/health response missing 'message' field")

    try:
        spa_status, spa_headers, _ = _http_request(f"{base}/workspace", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult("health", "FAIL", f"SPA /workspace unreachable: {_format_http_error(exc)}")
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
    auth_headers = _build_auth_headers(auth_token, session_cookie)
    if not auth_headers:
        if require_real_providers:
            return CheckResult(
                "providers",
                "FAIL",
                "--require-real-providers requires --auth-token (PAT) or --session-cookie (JWT)",
            )
        return CheckResult(
            "providers",
            "SKIP",
            "No --auth-token or --session-cookie supplied; skipped authenticated provider probe",
        )

    url = f"{api_url.rstrip('/')}/api/providers/capabilities"
    try:
        status, _, body = _http_request(url, headers=auth_headers, timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult("providers", "FAIL", f"Provider capabilities unreachable: {_format_http_error(exc)}")
    if status != 200:
        return CheckResult("providers", "FAIL", f"/api/providers/capabilities returned HTTP {status}")

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return CheckResult("providers", "FAIL", f"Invalid provider capabilities JSON: {exc}")

    mode = str(payload.get("mode", ""))
    profile = str(payload.get("profile", ""))
    tasks_raw = payload.get("tasks", [])
    mock_core_tasks: list[str] = []
    if isinstance(tasks_raw, list):
        for item in tasks_raw:
            if isinstance(item, dict):
                tname = str(item.get("task", ""))
                if tname in CORE_PROVIDER_TASKS and item.get("resolves_to_mock") is True:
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
            f"Real providers required, but mode='{mode}' and mock core tasks={mock_core_tasks}",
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
                issues.append("/index.html references ort/onnxruntime/.wasm in script or link tag")
    except _HTTP_ERRORS as exc:
        issues.append(f"/index.html unreachable: {_format_http_error(exc)}")

    # 2. Nonexistent .wasm MUST return 404 (never SPA index.html)
    try:
        miss_status, _, _ = _http_request(
            f"{base}/assets/__readiness_nonexistent__.wasm", timeout=timeout
        )
        details["missing_wasm_status"] = miss_status
        if miss_status != 404:
            issues.append(f"Nonexistent .wasm returned HTTP {miss_status} (expected 404)")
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
                    issues.append(f"WASM Content-Type mismatch: {w_headers.get('content-type')}")
                if "immutable" not in w_headers.get("cache-control", "").lower():
                    issues.append(f"WASM Cache-Control missing immutable: {w_headers.get('cache-control')}")
                if "gzip" not in w_headers.get("content-encoding", "").lower():
                    issues.append(f"WASM Content-Encoding missing gzip: {w_headers.get('content-encoding')}")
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
                if "application/octet-stream" not in onnx_headers.get("content-type", "").lower():
                    issues.append(f"SAM ONNX Content-Type mismatch: {onnx_headers.get('content-type')}")
                if len(onnx_body) == 0:
                    issues.append("SAM ONNX decoder-model returned empty body")
                if not onnx_headers.get("cache-control"):
                    issues.append("SAM ONNX decoder-model missing Cache-Control header")
            elif onnx_status == 404:
                msg = "SAM2 decoder-model returned 404 (editor falls back to SAM Click Mode)"
                if require_sam_onnx:
                    issues.append(msg)
                else:
                    warnings.append(msg)
            else:
                issues.append(f"SAM2 decoder-model returned unexpected HTTP {onnx_status}")
        except _HTTP_ERRORS as exc:
            issues.append(f"SAM2 decoder-model probe failed: {_format_http_error(exc)}")
    elif require_sam_onnx:
        issues.append("--require-sam-onnx requires --auth-token or --session-cookie")

    # 5. Strict CORS preflight (allow_credentials=True requires exact origin match, never '*')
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
                f"CORS preflight Access-Control-Allow-Origin='{acao}' does not exactly match '{origin}'"
            )
        if acac.lower() != "true":
            issues.append(
                f"CORS preflight Access-Control-Allow-Credentials='{acac}' must be 'true'"
            )
    except _HTTP_ERRORS as exc:
        issues.append(f"CORS preflight probe failed: {_format_http_error(exc)}")

    if issues:
        return CheckResult("sam_onnx_and_cors", "FAIL", "; ".join(issues), details)
    if warnings:
        return CheckResult("sam_onnx_and_cors", "WARN", "; ".join(warnings), details)
    return CheckResult("sam_onnx_and_cors", "PASS", "SAM2/WASM serving and CORS preflight verified", details)


def check_storage(*, enabled: bool, local_storage_dir: str, timeout: float) -> CheckResult:
    if not enabled:
        return CheckResult("storage", "SKIP", "Storage check not enabled (--check-storage)")

    provider = os.environ.get("STORAGE_PROVIDER", "local").strip().lower()
    if provider == "local":
        target = Path(local_storage_dir).expanduser()
        if not target.exists() or not target.is_dir():
            return CheckResult("storage", "FAIL", f"Local storage directory does not exist: {target}")
        sentinel_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".readiness-probe-", dir=target, delete=False
            ) as tmp:
                sentinel_path = Path(tmp.name)
                tmp.write(b"ok")
            if sentinel_path.read_bytes() != b"ok":
                return CheckResult("storage", "FAIL", f"Local storage read-back mismatch in {target}")
        except OSError as exc:
            return CheckResult("storage", "FAIL", f"Local storage write probe failed in {target}: {exc}")
        finally:
            if sentinel_path is not None:
                try:
                    sentinel_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return CheckResult("storage", "PASS", f"Local storage writable: {target}", {"provider": "local"})

    bucket = os.environ.get("STORAGE_BUCKET", "").strip()
    endpoint = os.environ.get("STORAGE_ENDPOINT_URL", "").strip()
    if not bucket or not endpoint:
        return CheckResult(
            "storage",
            "FAIL",
            f"STORAGE_PROVIDER={provider} requires STORAGE_BUCKET and STORAGE_ENDPOINT_URL",
        )
    probe_url = f"{endpoint.rstrip('/')}/{bucket}"
    try:
        status, _, _ = _http_request(probe_url, method="HEAD", timeout=timeout)
    except _HTTP_ERRORS as exc:
        return CheckResult("storage", "FAIL", f"S3/R2 endpoint unreachable: {_format_http_error(exc)}")
    # Unsigned S3/R2 HEAD requests commonly return 403 (Access Denied), proving endpoint reachability.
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
    payload = [f"*{len(args)}\r\n".encode("utf-8")]
    for arg in args:
        raw = arg.encode("utf-8")
        payload.append(f"${len(raw)}\r\n".encode("utf-8") + raw + b"\r\n")
    sock.sendall(b"".join(payload))
    chunks: list[bytes] = []
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        chunks.append(chunk)
        if b"\r\n" in chunk:
            break
    return b"".join(chunks).decode("utf-8", errors="replace").strip()


def probe_redis_arq_heartbeat(redis_url: str, timeout: float = 5.0) -> tuple[bool, str]:
    parsed = urlsplit(redis_url)
    if parsed.scheme not in {"redis", "rediss"}:
        return False, f"Unsupported Redis URL scheme: {parsed.scheme}"
    host = parsed.hostname or "127.0.0.1"
    try:
        port = parsed.port or 6379
    except ValueError as exc:
        return False, f"Invalid Redis port in URL: {exc}"
    db_index = 0
    if parsed.path and parsed.path.strip("/"):
        try:
            db_index = int(parsed.path.strip("/").split("/")[0])
        except ValueError:
            return False, f"Invalid Redis DB index in path: {parsed.path}"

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
            if not auth_resp.startswith("+OK"):
                return False, f"Redis AUTH failed: {auth_resp}"
        if db_index > 0:
            sel_resp = _send_resp(sock, "SELECT", str(db_index))
            if not sel_resp.startswith("+OK"):
                return False, f"Redis SELECT {db_index} failed: {sel_resp}"
        exists_resp = _send_resp(sock, "EXISTS", "arq:queue:health-check")
        if exists_resp.startswith(":1"):
            return True, "ARQ worker heartbeat key present in Redis"
        return False, f"ARQ worker heartbeat missing (EXISTS returned '{exists_resp}')"
    finally:
        sock.close()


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
) -> CheckResult:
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
                    issues.append(f"Alembic revision mismatch: current={cur_revs} vs heads={head_revs}")
        except (OSError, subprocess.SubprocessError) as exc:
            issues.append(f"Alembic execution error: {exc}")

    if redis_url:
        try:
            ok, msg = probe_redis_arq_heartbeat(redis_url, timeout=timeout)
            details["worker_heartbeat"] = ok
            if not ok:
                issues.append(msg)
        except (OSError, ValueError) as exc:
            issues.append(f"Redis heartbeat probe failed: {exc}")

    if issues:
        return CheckResult("migrations_and_worker", "FAIL", "; ".join(issues), details)
    return CheckResult("migrations_and_worker", "PASS", "Migrations and worker heartbeat verified", details)


def build_parser() -> argparse.ArgumentParser:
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
        help="Personal Access Token (PAT) sent as Authorization: Bearer (env: READINESS_AUTH_TOKEN)",
    )
    parser.add_argument(
        "--session-cookie",
        default=os.environ.get("READINESS_SESSION_COOKIE"),
        help="JWT session cookie value sent as Cookie: access_token=... (env: READINESS_SESSION_COOKIE)",
    )
    parser.add_argument(
        "--wasm-path",
        default=os.environ.get("READINESS_WASM_PATH"),
        help="Optional built .wasm asset path under --base-url to verify MIME/gzip/Cache-Control",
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
        help="Redis URL (redis:// or rediss://) to verify arq:queue:health-check",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-probe timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON summary")
    return parser


def main(argv: list[str] | None = None) -> int:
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
        ),
    ]

    failed = any(r.status == "FAIL" for r in results)
    if args.json:
        output = json.dumps(
            {
                "overall": "FAIL" if failed else "PASS",
                "checks": [asdict(r) for r in results],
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
