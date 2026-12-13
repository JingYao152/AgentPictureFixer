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


def _read_resp_command(conn: socket.socket) -> list[str] | None:
    """Read a single RESP array command from a socket for test servers.

    Args:
        conn: Accepted client socket.

    Returns:
        Parsed list of command strings, or None on EOF.
    """
    buf = bytearray()

    def _readline() -> bytes | None:
        while b"\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                return None
            buf.extend(chunk)
        idx = buf.index(b"\r\n")
        line = bytes(buf[:idx])
        del buf[: idx + 2]
        return line

    header = _readline()
    if header is None or not header.startswith(b"*"):
        return None
    count = int(header[1:])
    parts: list[str] = []
    for _ in range(count):
        length_line = _readline()
        if length_line is None or not length_line.startswith(b"$"):
            return None
        size = int(length_line[1:])
        while len(buf) < size + 2:
            chunk = conn.recv(4096)
            if not chunk:
                return None
            buf.extend(chunk)
        parts.append(bytes(buf[:size]).decode("utf-8"))
        del buf[: size + 2]
    return parts


def _start_fake_redis(
    existing_keys: set[str],
    *,
    auth_reply: bytes = b"+OK\r\n",
    exists_override: bytes | None = None,
    split_crlf: bool = False,
) -> tuple[int, list[list[str]], threading.Thread]:
    r"""Start a minimal local TCP RESP server for Redis heartbeat tests.

    Args:
        existing_keys: Set of Redis keys that respond ``:1`` to ``EXISTS``.
        auth_reply: Raw RESP bytes sent for ``AUTH`` commands.
        exists_override: Optional raw RESP reply for every ``EXISTS`` command.
        split_crlf: If True, split ``\r`` and ``\n`` across separate sends.

    Returns:
        Tuple of ``(port, recorded_commands, server_thread)``.
    """
    commands: list[list[str]] = []
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def _send(conn: socket.socket, raw: bytes) -> None:
        if split_crlf and raw.endswith(b"\r\n"):
            conn.sendall(raw[:-1])
            conn.sendall(b"\n")
        else:
            conn.sendall(raw)

    def handle() -> None:
        try:
            conn, _ = srv.accept()
            with conn:
                while True:
                    cmd = _read_resp_command(conn)
                    if cmd is None:
                        break
                    commands.append(cmd)
                    op = cmd[0].upper()
                    if op == "AUTH":
                        _send(conn, auth_reply)
                    elif op == "SELECT":
                        _send(conn, b"+OK\r\n")
                    elif op == "EXISTS":
                        if exists_override is not None:
                            _send(conn, exists_override)
                        else:
                            reply = (
                                b":1\r\n"
                                if len(cmd) > 1 and cmd[1] in existing_keys
                                else b":0\r\n"
                            )
                            _send(conn, reply)
                    else:
                        _send(conn, b"-ERR unsupported command\r\n")
        finally:
            srv.close()

    thread = threading.Thread(target=handle, daemon=True)
    thread.start()
    return port, commands, thread


def test_redis_heartbeat_supports_auth_and_select() -> None:
    """Verify Redis heartbeat probe sends AUTH, SELECT, and unified fallback EXISTS."""
    mod = _load_module()
    port, commands, thread = _start_fake_redis({"arq:queue:health-check"})
    ok, msg = mod.probe_redis_arq_heartbeat(
        f"redis://:secretpass@127.0.0.1:{port}/2", timeout=3.0
    )
    thread.join(timeout=3.0)
    assert ok is True, msg
    assert any(cmd[0] == "AUTH" and cmd[1] == "secretpass" for cmd in commands)
    assert any(cmd == ["SELECT", "2"] for cmd in commands)
    assert any(cmd == ["EXISTS", "arq:queue:health-check"] for cmd in commands)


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

    port, _, thread = _start_fake_redis(
        set(), auth_reply=b"-WRONGPASS invalid password for p@ss/word!99\r\n"
    )
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--redis-url",
            f"redis://:p%40ss%2Fword%2199@127.0.0.1:{port}/0",
            "--worker-topology",
            "split",
            "--json",
        ]
    )
    thread.join(timeout=3.0)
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


def test_redis_4queue_all_present_passes_in_auto_mode() -> None:
    """Auto mode passes when all 4 split worker heartbeat keys exist."""
    mod = _load_module()
    all_four = {
        "q:io_cloud:health-check",
        "q:local_cv:health-check",
        "q:batch_item:health-check",
        "q:control:health-check",
    }
    port, commands, thread = _start_fake_redis(all_four, split_crlf=True)
    res = mod.check_migrations_and_worker(
        check_alembic=False,
        alembic_cmd="uv run alembic",
        backend_dir="backend",
        redis_url=f"redis://127.0.0.1:{port}/0",
        timeout=3.0,
        worker_topology="auto",
    )
    thread.join(timeout=3.0)
    assert res.status == "PASS", res.summary
    assert res.details["worker_heartbeat"] is True
    assert res.details["worker_topology"] == "split"
    hb = res.details["worker_heartbeat_details"]
    assert hb["detected_topology"] == "split"
    assert hb["missing_queues"] == []
    assert all(hb["queues"][k] is True for k in all_four)
    assert not any(cmd == ["EXISTS", "arq:queue:health-check"] for cmd in commands)


def test_redis_4queue_partial_missing_fails_without_false_positive() -> None:
    """Auto mode fails when 3 of 4 split queues exist even if unified key exists."""
    mod = _load_module()
    partial = {
        "q:io_cloud:health-check",
        "q:batch_item:health-check",
        "q:control:health-check",
        "arq:queue:health-check",
    }
    port, _, thread = _start_fake_redis(partial)
    res = mod.check_migrations_and_worker(
        check_alembic=False,
        alembic_cmd="uv run alembic",
        backend_dir="backend",
        redis_url=f"redis://127.0.0.1:{port}/0",
        timeout=3.0,
        worker_topology="auto",
    )
    thread.join(timeout=3.0)
    assert res.status == "FAIL"
    assert "q:local_cv" in res.summary
    assert res.details["worker_heartbeat"] is False
    assert res.details["worker_topology"] == "split"
    hb = res.details["worker_heartbeat_details"]
    assert hb["missing_queues"] == ["q:local_cv"]
    assert hb["queues"]["q:local_cv:health-check"] is False
    assert hb["queues"]["q:io_cloud:health-check"] is True


def test_redis_auto_mode_falls_back_to_unified_heartbeat() -> None:
    """Auto mode passes via unified fallback when no split keys exist."""
    mod = _load_module()
    port, _, thread = _start_fake_redis({"arq:queue:health-check"})
    res = mod.check_migrations_and_worker(
        check_alembic=False,
        alembic_cmd="uv run alembic",
        backend_dir="backend",
        redis_url=f"redis://127.0.0.1:{port}/0",
        timeout=3.0,
        worker_topology="auto",
    )
    thread.join(timeout=3.0)
    assert res.status == "PASS", res.summary
    assert res.details["worker_topology"] == "unified"
    hb = res.details["worker_heartbeat_details"]
    assert hb["detected_topology"] == "unified"
    assert hb["queues"]["arq:queue:health-check"] is True
    assert hb["missing_queues"] == []


def test_redis_all_heartbeats_missing_fails() -> None:
    """Auto mode fails cleanly when neither split nor unified heartbeats exist."""
    mod = _load_module()
    port, _, thread = _start_fake_redis(set())
    res = mod.check_migrations_and_worker(
        check_alembic=False,
        alembic_cmd="uv run alembic",
        backend_dir="backend",
        redis_url=f"redis://127.0.0.1:{port}/0",
        timeout=3.0,
        worker_topology="auto",
    )
    thread.join(timeout=3.0)
    assert res.status == "FAIL"
    assert res.details["worker_topology"] == "none"
    hb = res.details["worker_heartbeat_details"]
    assert hb["missing_queues"] == [
        "q:io_cloud",
        "q:local_cv",
        "q:batch_item",
        "q:control",
        "arq:queue",
    ]


def test_redis_explicit_split_and_unified_topologies_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit split/unified flags and READINESS_WORKER_TOPOLOGY enforce mode."""
    mod = _load_module()

    monkeypatch.setenv("READINESS_WORKER_TOPOLOGY", "split")
    args = mod.build_parser().parse_args([])
    assert args.worker_topology == "split"

    # Explicit split MUST fail even when unified heartbeat is present.
    port_split, commands_split, thread_split = _start_fake_redis(
        {"arq:queue:health-check"}
    )
    ok_split, msg_split, details_split = mod.probe_redis_arq_heartbeat_status(
        f"redis://127.0.0.1:{port_split}/0", timeout=3.0, worker_topology="split"
    )
    thread_split.join(timeout=3.0)
    assert ok_split is False
    assert "q:io_cloud" in msg_split
    assert details_split["detected_topology"] == "split"
    assert not any(
        cmd == ["EXISTS", "arq:queue:health-check"] for cmd in commands_split
    )

    # Explicit unified passes on unified key without querying split keys.
    port_uni, commands_uni, thread_uni = _start_fake_redis({"arq:queue:health-check"})
    ok_uni, msg_uni, details_uni = mod.probe_redis_arq_heartbeat_status(
        f"redis://127.0.0.1:{port_uni}/0", timeout=3.0, worker_topology="unified"
    )
    thread_uni.join(timeout=3.0)
    assert ok_uni is True, msg_uni
    assert details_uni["detected_topology"] == "unified"
    assert commands_uni == [["EXISTS", "arq:queue:health-check"]]

    # Unexpected RESP reply (e.g., -NOAUTH or :10) fails as protocol error.
    port_err, _, thread_err = _start_fake_redis(
        set(), exists_override=b"-NOAUTH Authentication required.\r\n"
    )
    ok_err, msg_err, _ = mod.probe_redis_arq_heartbeat_status(
        f"redis://127.0.0.1:{port_err}/0", timeout=3.0, worker_topology="unified"
    )
    thread_err.join(timeout=3.0)
    assert ok_err is False
    assert "NOAUTH" in msg_err

    # Explicit unified fails when only split keys exist.
    port_split_only, _, thread_split_only = _start_fake_redis(
        {
            "q:io_cloud:health-check",
            "q:local_cv:health-check",
            "q:batch_item:health-check",
            "q:control:health-check",
        }
    )
    ok_u2, _, details_u2 = mod.probe_redis_arq_heartbeat_status(
        f"redis://127.0.0.1:{port_split_only}/0",
        timeout=3.0,
        worker_topology="unified",
    )
    thread_split_only.join(timeout=3.0)
    assert ok_u2 is False
    assert details_u2["missing_queues"] == ["arq:queue"]

    # Non-binary integer reply (:10) and negative DB index fail cleanly.
    port_ten, _, thread_ten = _start_fake_redis(set(), exists_override=b":10\r\n")
    ok_ten, msg_ten, _ = mod.probe_redis_arq_heartbeat_status(
        f"redis://127.0.0.1:{port_ten}/0", timeout=3.0, worker_topology="unified"
    )
    thread_ten.join(timeout=3.0)
    assert ok_ten is False
    assert ":10" in msg_ten

    ok_neg, msg_neg, _ = mod.probe_redis_arq_heartbeat_status(
        "redis://127.0.0.1:6379/-1", timeout=3.0, worker_topology="unified"
    )
    assert ok_neg is False
    assert "Invalid Redis DB index" in msg_neg


def test_json_escaped_redis_password_is_redacted_and_invalid_env_topology_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify JSON-escaped quotes/backslashes in passwords never leak in --json."""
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

    port, _, thread = _start_fake_redis(
        set(), auth_reply=b'-WRONGPASS bad secret p"ss\\word!99\r\n'
    )
    exit_code = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--redis-url",
            f"redis://:p%22ss%5Cword%2199@127.0.0.1:{port}/0",
            "--worker-topology",
            "split",
            "--json",
        ]
    )
    thread.join(timeout=3.0)
    out = capsys.readouterr().out
    assert exit_code == 1
    assert 'p\\"ss\\\\word!99' not in out
    assert 'p"ss\\word!99' not in out
    assert "p%22ss%5Cword%2199" not in out
    assert "[REDACTED]" in out

    # Invalid READINESS_WORKER_TOPOLOGY env var produces structured JSON FAIL.
    monkeypatch.setenv("READINESS_WORKER_TOPOLOGY", "bogus_mode")
    exit_bad = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--redis-url",
            "redis://127.0.0.1:6379/0",
            "--json",
        ]
    )
    bad_out = capsys.readouterr().out
    assert exit_bad == 1
    parsed = json.loads(bad_out)
    by_name = {c["name"]: c for c in parsed["checks"]}
    assert by_name["migrations_and_worker"]["status"] == "FAIL"
    assert "Unsupported worker topology" in by_name["migrations_and_worker"]["summary"]
