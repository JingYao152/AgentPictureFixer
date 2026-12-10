"""Unit tests for scripts/release-readiness-check.py."""

from __future__ import annotations

import http.client
import importlib.util
import json
from pathlib import Path
import socket
import sys
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "release-readiness-check.py"
)


def _load_module() -> ModuleType:
    """Dynamically load scripts/release-readiness-check.py as a module.

    Returns:
        Loaded module object.
    """
    spec = importlib.util.spec_from_file_location(
        "release_readiness_check", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_providers_strict_mode_fails_on_mock_and_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify strict provider gate fails on mock mode and redacts PAT tokens."""
    mod = _load_module()
    secret_pat = "pat_super_secret_token_999"

    def fake_http(
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> tuple[int, dict[str, str], bytes]:
        _ = timeout
        if url.endswith("/api/health") and method == "GET":
            return 200, {"content-type": "application/json"}, b'{"message":"ok"}'
        if url.endswith("/workspace"):
            return 200, {"content-type": "text/html; charset=utf-8"}, b"<html></html>"
        if url.endswith("/api/providers/capabilities"):
            assert headers is not None
            assert headers.get("Authorization") == f"Bearer {secret_pat}"
            payload = {"mode": "mock", "profile": "custom", "tasks": []}
            return (
                200,
                {"content-type": "application/json"},
                json.dumps(payload).encode(),
            )
        if url.endswith("/index.html"):
            return (
                200,
                {"content-type": "text/html"},
                b"<html><script src='/assets/index.js'></script></html>",
            )
        if url.endswith((".wasm", "/decoder-model")):
            return 404, {}, b"not found"
        if method == "OPTIONS":
            return (
                200,
                {
                    "access-control-allow-origin": "https://staging.example.com",
                    "access-control-allow-credentials": "true",
                },
                b"",
            )
        return 404, {}, b""

    monkeypatch.setattr(mod, "_http_request", fake_http)
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--auth-token",
            secret_pat,
            "--require-real-providers",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 1
    assert secret_pat not in out
    parsed = json.loads(out)
    assert parsed["overall"] == "FAIL"
    by_name = {c["name"]: c for c in parsed["checks"]}
    assert by_name["providers"]["status"] == "FAIL"
    assert by_name["sam_onnx_and_cors"]["status"] == "WARN"


def test_sam_onnx_strict_and_cors_wildcard_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify strict SAM ONNX fails on 404 and wildcard CORS is rejected."""
    mod = _load_module()

    def fake_http(
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> tuple[int, dict[str, str], bytes]:
        _ = headers, timeout
        if url.endswith("/index.html"):
            return 200, {"content-type": "text/html"}, b"<html></html>"
        if url.endswith(("__readiness_nonexistent__.wasm", "/decoder-model")):
            return 404, {}, b""
        if method == "OPTIONS":
            return 200, {"access-control-allow-origin": "*"}, b""
        return 200, {}, b""

    monkeypatch.setattr(mod, "_http_request", fake_http)
    res = mod.check_sam_onnx_and_cors(
        "https://staging.example.com",
        "https://staging.example.com",
        "https://staging.example.com",
        auth_token=None,
        session_cookie="jwt-cookie-val",
        wasm_path=None,
        require_sam_onnx=True,
        timeout=5.0,
    )
    assert res.status == "FAIL"
    assert "404" in res.summary
    assert "does not exactly match" in res.summary


def test_storage_local_and_s3_403_reachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify local storage write probe and S3/R2 unsigned 403 reachability."""
    mod = _load_module()
    monkeypatch.setenv("STORAGE_PROVIDER", "local")
    local_res = mod.check_storage(
        enabled=True, local_storage_dir=str(tmp_path), timeout=5.0
    )
    assert local_res.status == "PASS"

    monkeypatch.setenv("STORAGE_PROVIDER", "r2")
    monkeypatch.setenv("STORAGE_BUCKET", "my-bucket")
    monkeypatch.setenv("STORAGE_ENDPOINT_URL", "https://r2.example.com")
    monkeypatch.setattr(mod, "_http_request", lambda *a, **kw: (403, {}, b""))
    s3_res = mod.check_storage(
        enabled=True, local_storage_dir=str(tmp_path), timeout=5.0
    )
    assert s3_res.status == "PASS"


def test_redis_heartbeat_supports_auth_and_select() -> None:
    """Verify Redis heartbeat probe sends AUTH, SELECT, and EXISTS."""
    mod = _load_module()
    received: list[str] = []

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def handle() -> None:
        conn, _ = srv.accept()
        with conn:
            for reply in (b"+OK\r\n", b"+OK\r\n", b":1\r\n"):
                data = conn.recv(1024).decode("utf-8", errors="replace")
                received.append(data)
                conn.sendall(reply)
        srv.close()

    t = threading.Thread(target=handle, daemon=True)
    t.start()
    ok, msg = mod.probe_redis_arq_heartbeat(
        f"redis://:secretpass@127.0.0.1:{port}/2", timeout=3.0
    )
    t.join(timeout=3.0)
    assert ok is True, msg
    assert any("AUTH" in cmd for cmd in received)
    assert any("SELECT" in cmd for cmd in received)
    assert any("arq:queue:health-check" in cmd for cmd in received)


def test_parse_alembic_revisions_supports_descriptive_ids_and_skips_logs() -> None:
    """Verify descriptive migration IDs parse while Alembic log prefixes are ignored."""
    mod = _load_module()
    raw_output = (
        "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.\n"
        "INFO  [alembic.runtime.migration] Will assume transactional DDL.\n"
        "0015_brand_kit_and_batch_logo (head)\n"
    )
    assert mod._parse_alembic_revisions(raw_output) == [
        "0015_brand_kit_and_batch_logo"
    ]


def test_http_transport_exceptions_do_not_crash_json_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify TimeoutError, HTTPException, and OSError produce clean JSON FAIL."""
    mod = _load_module()
    errors: list[Exception] = [
        TimeoutError("timed out"),
        http.client.RemoteDisconnected("remote closed"),
        OSError("connection reset"),
    ]
    call_idx = 0

    def flaky_http(
        *_args: object, **_kwargs: object
    ) -> tuple[int, dict[str, str], bytes]:
        nonlocal call_idx
        exc = errors[call_idx % len(errors)]
        call_idx += 1
        raise exc

    monkeypatch.setattr(mod, "_http_request", flaky_http)
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--auth-token",
            "pat_test_1234",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 1
    parsed = json.loads(out)
    assert parsed["overall"] == "FAIL"
    by_name = {c["name"]: c for c in parsed["checks"]}
    assert by_name["health"]["status"] == "FAIL"
    assert by_name["providers"]["status"] == "FAIL"
    assert by_name["sam_onnx_and_cors"]["status"] == "FAIL"


def test_storage_s3_404_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify S3/R2 HTTP 404 is treated as FAIL rather than reachable."""
    mod = _load_module()
    monkeypatch.setenv("STORAGE_PROVIDER", "r2")
    monkeypatch.setenv("STORAGE_BUCKET", "missing-bucket")
    monkeypatch.setenv("STORAGE_ENDPOINT_URL", "https://r2.example.com")
    monkeypatch.setattr(mod, "_http_request", lambda *a, **kw: (404, {}, b""))
    res = mod.check_storage(
        enabled=True, local_storage_dir=str(tmp_path), timeout=5.0
    )
    assert res.status == "FAIL"
    assert "404" in res.summary


def test_unquoted_redis_password_is_redacted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify URL-decoded Redis password is redacted from CLI output."""
    mod = _load_module()
    monkeypatch.setattr(
        mod,
        "_http_request",
        lambda url, **_kw: (
            (200, {"content-type": "application/json"}, b'{"message":"ok"}')
            if url.endswith("/api/health")
            else (200, {"content-type": "text/html"}, b"<html></html>")
        ),
    )

    def fail_probe(_redis_url: str, timeout: float = 5.0) -> tuple[bool, str]:
        _ = timeout
        return False, "AUTH failed for p@ss/word!99"

    monkeypatch.setattr(mod, "probe_redis_arq_heartbeat", fail_probe)
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--redis-url",
            "redis://:p%40ss%2Fword%2199@127.0.0.1:6379/0",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 1
    assert "p@ss/word!99" not in out
    assert "p%40ss%2Fword%2199" not in out
    assert "[REDACTED]" in out


def test_require_sam_onnx_without_credentials_and_missing_acac_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict --require-sam-onnx fails without auth; CORS fails without ACAC=true."""
    mod = _load_module()

    def fake_http(
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> tuple[int, dict[str, str], bytes]:
        _ = headers, timeout
        if url.endswith("/index.html"):
            return 200, {"content-type": "text/html"}, b"<html></html>"
        if url.endswith("__readiness_nonexistent__.wasm"):
            return 404, {}, b""
        if method == "OPTIONS":
            return (
                200,
                {"access-control-allow-origin": "https://staging.example.com"},
                b"",
            )
        return 200, {}, b""

    monkeypatch.setattr(mod, "_http_request", fake_http)
    res = mod.check_sam_onnx_and_cors(
        "https://staging.example.com",
        "https://staging.example.com",
        "https://staging.example.com",
        auth_token=None,
        session_cookie=None,
        wasm_path=None,
        require_sam_onnx=True,
        timeout=5.0,
    )
    assert res.status == "FAIL"
    assert "--require-sam-onnx requires" in res.summary
    assert "Access-Control-Allow-Credentials" in res.summary


def test_malformed_redis_port_emits_structured_json_fail_and_storage_default(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Malformed Redis port returns structured JSON FAIL; local dir defaults cleanly."""
    mod = _load_module()
    monkeypatch.delenv("LOCAL_STORAGE_DIR", raising=False)
    args = mod.build_parser().parse_args([])
    assert args.local_storage_dir == "backend/storage"

    monkeypatch.setattr(
        mod,
        "_http_request",
        lambda url, **_kw: (
            (200, {"content-type": "application/json"}, b'{"message":"ok"}')
            if url.endswith("/api/health")
            else (200, {"content-type": "text/html"}, b"<html></html>")
        ),
    )
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--redis-url",
            "redis://127.0.0.1:notaport/0",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 1
    parsed = json.loads(out)
    assert parsed["overall"] == "FAIL"
    by_name = {c["name"]: c for c in parsed["checks"]}
    assert by_name["migrations_and_worker"]["status"] == "FAIL"
    assert "Invalid Redis port" in by_name["migrations_and_worker"]["summary"]
