"""Unit tests for authentication security, JWT token lifecycle, and auth endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import FastAPI, status
import httpx
import pytest

from app.api.auth import get_current_user, router
from app.core.database import get_db_session
from app.core.security import (
    COOKIE_NAME,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.models.api_token import ApiToken
from app.models.user import User
from app.services.token_svc import generate_token, hash_token


def test_password_hashing_and_verification() -> None:
    """Test bcrypt hashing and timing-safe password verification."""
    password = "SuperSecretPassword123!"
    hashed = hash_password(password)

    assert hashed != password
    assert verify_password(password, hashed) is True
    assert verify_password("WrongPassword!", hashed) is False


def test_jwt_token_lifecycle() -> None:
    """Test JWT token encoding, subject retrieval, and expiration."""
    user_id = uuid.uuid4()
    token = create_access_token(user_id)
    decoded_sub = decode_access_token(token)

    assert decoded_sub == str(user_id)

    # Test expired token
    expired_token = create_access_token(user_id, expires_delta=timedelta(seconds=-10))
    assert decode_access_token(expired_token) is None

    # Test invalid token format
    assert decode_access_token("not-a-valid-jwt-token") is None


@pytest.mark.asyncio
async def test_auth_endpoints_lifecycle() -> None:
    """Test registration, login, get_current_user, and logout endpoints."""
    test_app = FastAPI()
    test_app.include_router(router)

    mock_db = AsyncMock()
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    # 1. Test register duplicate conflict check
    mock_execute_result = MagicMock()
    mock_execute_result.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_execute_result

    user_id = uuid.uuid4()

    now = datetime.now(UTC)

    def mock_refresh(instance: User) -> None:
        instance.id = user_id
        instance.created_at = now
        instance.email_verified = False

    mock_db.refresh.side_effect = mock_refresh

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Register new user
        reg_resp = await client.post(
            "/auth/register",
            json={"email": "{{EMAIL_c27m4b55}}", "password": "SecurePassword123!"},
        )
        assert reg_resp.status_code == status.HTTP_201_CREATED
        assert COOKIE_NAME in reg_resp.cookies

        # 2. Test login with correct password
        mock_user = User(
            id=user_id,
            email="{{EMAIL_c27m4b55}}",
            password_hash=hash_password("SecurePassword123!"),
            created_at=now,
            email_verified=False,
        )
        mock_login_result = MagicMock()
        mock_login_result.scalar_one_or_none.return_value = mock_user
        mock_db.execute.return_value = mock_login_result

        login_resp = await client.post(
            "/auth/login",
            json={"email": "{{EMAIL_c27m4b55}}", "password": "SecurePassword123!"},
        )
        assert login_resp.status_code == status.HTTP_200_OK
        cookie_val = login_resp.cookies[COOKIE_NAME]

        # 3. Test /me endpoint with valid cookie
        mock_db.get.return_value = mock_user
        me_resp = await client.get("/auth/me", cookies={COOKIE_NAME: cookie_val})
        assert me_resp.status_code == status.HTTP_200_OK
        assert me_resp.json()["email"] == "{{EMAIL_c27m4b55}}"

        # 4. Test unauthorized request without cookie
        client.cookies.clear()
        unauth_resp = await client.get("/auth/me")
        assert unauth_resp.status_code == status.HTTP_401_UNAUTHORIZED

        # 5. Test logout clears cookie
        logout_resp = await client.post("/auth/logout")
        assert logout_resp.status_code == status.HTTP_200_OK


@pytest.mark.asyncio
async def test_email_svc_otp_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test OTP code generation, sending, cooldown, and verification logic."""
    from fastapi import HTTPException

    from app.services.email_svc import (
        ConsoleEmailSender,
        generate_otp_code,
        send_otp,
        set_email_sender,
        verify_otp,
    )

    code = generate_otp_code()
    assert len(code) == 6
    assert code.isdigit()

    console_sender = ConsoleEmailSender()
    set_email_sender(console_sender)

    # In-memory mock redis store
    redis_store: dict[str, str] = {}
    redis_ttls: dict[str, int] = {}

    class MockRedis:
        async def ttl(self, key: str) -> int:
            return redis_ttls.get(key, -2)

        async def get(self, key: str) -> str | None:
            return redis_store.get(key)

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            redis_store[key] = str(value)
            if ex:
                redis_ttls[key] = ex
            return True

        async def delete(self, *keys: str) -> int:
            count = 0
            for k in keys:
                if k in redis_store:
                    del redis_store[k]
                    count += 1
                redis_ttls.pop(k, None)
            return count

        async def incr(self, key: str) -> int:
            val = int(redis_store.get(key, "0")) + 1
            redis_store[key] = str(val)
            return val

        async def expire(self, key: str, seconds: int) -> bool:
            redis_ttls[key] = seconds
            return True

    mock_redis = MockRedis()
    monkeypatch.setattr("app.services.email_svc.get_redis_client", lambda: mock_redis)

    test_email = "{{EMAIL_u3k24316}}"

    # 1. First send: success
    sent_code, cooldown = await send_otp(test_email, "register")
    assert len(sent_code) == 6
    assert cooldown == 60
    assert console_sender.last_code == sent_code
    assert console_sender.last_email == test_email.lower()

    # 2. Immediate second send: cooldown rejection
    redis_ttls[f"auth:otp_cooldown:{test_email}"] = 45
    with pytest.raises(HTTPException) as exc_info:
        await send_otp(test_email, "register")
    assert exc_info.value.status_code == 429

    # Clear cooldown for further test
    del redis_ttls[f"auth:otp_cooldown:{test_email}"]

    # 3. Wrong code verification fails
    with pytest.raises(HTTPException) as exc_info:
        await verify_otp(test_email, "register", "000000")
    assert exc_info.value.status_code == 400
    assert "Invalid verification code" in exc_info.value.detail

    # 4. Correct code verification succeeds
    verified = await verify_otp(test_email, "register", sent_code)
    assert verified is True
    # Keys cleaned up
    assert f"auth:otp:register:{test_email}" not in redis_store


@pytest.mark.asyncio
async def test_sso_service_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test SSO URL generation and callback account linking."""
    import json

    from app.core.config import settings
    from app.models.user import OAuthAccount, User
    from app.services.sso_svc import (
        SSOUserProfile,
        generate_sso_authorize_url,
        get_enabled_sso_providers,
        handle_sso_callback,
    )

    monkeypatch.setattr(settings, "google_client_id", "google-test-id")
    monkeypatch.setattr(settings, "google_client_secret", "google-test-secret")
    monkeypatch.setattr(settings, "github_client_id", None)

    providers = get_enabled_sso_providers()
    assert "google" in providers
    assert "github" not in providers

    redis_store: dict[str, str] = {}

    class MockRedis:
        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            del ex
            redis_store[key] = str(value)
            return True

        async def get(self, key: str) -> str | None:
            return redis_store.get(key)

        async def delete(self, *keys: str) -> int:
            for k in keys:
                redis_store.pop(k, None)
            return 1

    mock_redis = MockRedis()
    monkeypatch.setattr("app.services.sso_svc.get_redis_client", lambda: mock_redis)

    # Generate Google authorize URL
    auth_url = await generate_sso_authorize_url("google", "/workspace/test")
    assert "accounts.google.com" in auth_url
    assert "client_id=google-test-id" in auth_url

    # Check state stored
    state_keys = [k for k in redis_store if k.startswith("auth:sso_state:")]
    assert len(state_keys) == 1
    state_token = state_keys[0].split(":")[-1]
    saved_state = json.loads(redis_store[state_keys[0]])
    assert saved_state["provider"] == "google"
    assert saved_state["redirect_to"] == "/workspace/test"

    # Mock profile exchange
    mock_profile = SSOUserProfile(
        provider="google",
        provider_user_id="google-uid-12345",
        email="{{EMAIL_752qg20i}}",
        display_name="SSO User",
        avatar_url="https://avatar.test/pic.png",
        email_verified=True,
    )

    async def mock_exchange(*_args: object, **_kwargs: object) -> SSOUserProfile:
        del _args, _kwargs
        await asyncio.sleep(0)
        return mock_profile

    monkeypatch.setattr(
        "app.services.sso_svc.exchange_sso_code_for_profile", mock_exchange
    )

    # Test callback creates new User + OAuthAccount
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    mock_exec_oauth = MagicMock()
    mock_exec_oauth.scalar_one_or_none.return_value = None

    mock_exec_user = MagicMock()
    mock_exec_user.scalar_one_or_none.return_value = None

    mock_db.execute.side_effect = [mock_exec_oauth, mock_exec_user]

    added_objects: list[object] = []

    def mock_add(obj: object) -> None:
        added_objects.append(obj)
        if isinstance(obj, User):
            obj.id = uuid.uuid4()

    mock_db.add.side_effect = mock_add

    user, redirect_to = await handle_sso_callback(
        mock_db, "google", "test-auth-code", state_token
    )
    assert user.email == "{{EMAIL_752qg20i}}"
    assert redirect_to == "/workspace/test"
    assert any(isinstance(obj, OAuthAccount) for obj in added_objects)
    assert f"auth:sso_state:{state_token}" not in redis_store


@pytest.mark.asyncio
async def test_auth_api_routes_extended(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test extended auth endpoints: send-code, login/otp, password/reset, sso, me."""
    test_app = FastAPI()
    test_app.include_router(router)

    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    # Mock send_otp and verify_otp
    async def mock_send_otp(
        email: str, purpose: str, client_ip: str | None = None
    ) -> tuple[str, int]:
        del email, purpose, client_ip
        await asyncio.sleep(0)
        return "123456", 60

    async def mock_verify_otp(email: str, purpose: str, code: str) -> bool:
        del email, purpose
        await asyncio.sleep(0)
        return code == "123456"

    monkeypatch.setattr("app.api.auth.send_otp", mock_send_otp)
    monkeypatch.setattr("app.api.auth.verify_otp", mock_verify_otp)
    monkeypatch.setattr(
        "app.api.auth.get_enabled_sso_providers", lambda: ["google", "github"]
    )

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. /auth/send-code
        send_resp = await client.post(
            "/auth/send-code",
            json={"email": "{{EMAIL_14n1o183}}", "purpose": "login"},
        )
        assert send_resp.status_code == status.HTTP_200_OK
        assert send_resp.json()["cooldown_seconds"] == 60

        # 2. /auth/login/otp
        user_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_user = User(
            id=user_id,
            email="{{EMAIL_14n1o183}}",
            created_at=now,
            email_verified=True,
        )
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = mock_user
        mock_db.execute.return_value = mock_res

        otp_login_resp = await client.post(
            "/auth/login/otp",
            json={"email": "{{EMAIL_14n1o183}}", "otp_code": "123456"},
        )
        assert otp_login_resp.status_code == status.HTTP_200_OK
        assert COOKIE_NAME in otp_login_resp.cookies
        cookie_val = otp_login_resp.cookies[COOKIE_NAME]

        # 3. /auth/password/reset
        reset_resp = await client.post(
            "/auth/password/reset",
            json={
                "email": "{{EMAIL_14n1o183}}",
                "otp_code": "123456",
                "new_password": "NewSecretPassword123!",
            },
        )
        assert reset_resp.status_code == status.HTTP_200_OK
        assert reset_resp.json()["message"] == "Password reset successfully."

        # 4. /auth/sso/providers
        sso_resp = await client.get("/auth/sso/providers")
        assert sso_resp.status_code == status.HTTP_200_OK
        assert sso_resp.json()["providers"] == ["google", "github"]

        # 5. /auth/me (PATCH)
        mock_db.get.return_value = mock_user
        patch_resp = await client.patch(
            "/auth/me",
            json={"display_name": "New Nickname"},
            cookies={COOKIE_NAME: cookie_val},
        )
        assert patch_resp.status_code == status.HTTP_200_OK
        assert mock_user.display_name == "New Nickname"


@pytest.mark.asyncio
async def test_personal_access_token_lifecycle() -> None:
    """Create, list, and revoke tokens without ever echoing stored hashes."""
    test_app = FastAPI()
    test_app.include_router(router)

    user_id = uuid.uuid4()
    mock_user = User(
        id=user_id,
        email="{{EMAIL_6b3q1v8x}}",
        created_at=datetime.now(UTC),
        email_verified=True,
    )
    mock_db = AsyncMock()
    mock_db.add = MagicMock()
    test_app.dependency_overrides[get_db_session] = lambda: mock_db
    test_app.dependency_overrides[get_current_user] = lambda: mock_user

    captured: list[ApiToken] = []

    def capture_add(instance: object) -> None:
        if isinstance(instance, ApiToken):
            captured.append(instance)

    mock_db.add.side_effect = capture_add

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        create_resp = await client.post("/auth/tokens", json={"name": "Claude Code"})
        assert create_resp.status_code == status.HTTP_201_CREATED
        created = create_resp.json()
        assert created["token"].startswith("ast_")
        assert created["token_prefix"] == created["token"][:8]
        assert created["name"] == "Claude Code"

        row = captured[0]
        assert row.token_hash == hash_token(created["token"])
        assert row.token_hash != created["token"]

        list_result = MagicMock()
        list_result.scalars.return_value.all.return_value = [row]
        mock_db.execute.return_value = list_result
        list_resp = await client.get("/auth/tokens")
        assert list_resp.status_code == status.HTTP_200_OK
        listed = list_resp.json()
        assert len(listed) == 1
        assert listed[0]["token_prefix"] == created["token_prefix"]
        assert "token" not in listed[0]

        revoke_result = MagicMock()
        revoke_result.scalar_one_or_none.return_value = row
        mock_db.execute.return_value = revoke_result
        delete_resp = await client.delete(f"/auth/tokens/{row.id}")
        assert delete_resp.status_code == status.HTTP_200_OK
        assert row.revoked_at is not None


@pytest.mark.asyncio
async def test_bearer_token_authenticates_and_revocation_rejects() -> None:
    """A bearer PAT authenticates API calls and stops working once revoked."""
    test_app = FastAPI()
    test_app.include_router(router)

    user_id = uuid.uuid4()
    raw_token, prefix, token_hash = generate_token()
    token_row = ApiToken(
        id=uuid.uuid4(),
        user_id=user_id,
        name="Cursor",
        token_prefix=prefix,
        token_hash=token_hash,
        created_at=datetime.now(UTC),
    )
    mock_user = User(
        id=user_id,
        email="{{EMAIL_w4r8n2km}}",
        created_at=datetime.now(UTC),
        email_verified=True,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_user
    token_result = MagicMock()
    token_result.scalar_one_or_none.return_value = token_row
    mock_db.execute.return_value = token_result
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        auth_headers = {"Authorization": f"Bearer {raw_token}"}
        me_resp = await client.get("/auth/me", headers=auth_headers)
        assert me_resp.status_code == status.HTTP_200_OK
        assert me_resp.json()["email"] == "{{EMAIL_w4r8n2km}}"
        assert token_row.last_used_at is not None

        revoked_result = MagicMock()
        revoked_result.scalar_one_or_none.return_value = None
        mock_db.execute.return_value = revoked_result
        from app.services.token_svc import invalidate_pat_cache

        await invalidate_pat_cache(token_hash)
        rejected = await client.get("/auth/me", headers=auth_headers)
        assert rejected.status_code == status.HTTP_401_UNAUTHORIZED

        anonymous = await client.get("/auth/me")
        assert anonymous.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.asyncio
async def test_demo_login_disabled_by_default_and_enabled_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Demo login returns 403 when disabled and sets a cookie when enabled."""
    test_app = FastAPI()
    test_app.include_router(router)

    mock_db = AsyncMock()
    mock_db.add = MagicMock()

    def attach_user_defaults(obj: object) -> None:
        if isinstance(obj, User):
            obj.id = obj.id or uuid.uuid4()
            obj.created_at = obj.created_at or datetime.now(UTC)

    mock_db.add.side_effect = attach_user_defaults
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        monkeypatch.setattr("app.api.auth.settings.demo_login_enabled", False)

        status_off = await client.get("/auth/demo/status")
        assert status_off.status_code == status.HTTP_200_OK
        assert status_off.json() == {"enabled": False}

        login_off = await client.post("/auth/demo/login")
        assert login_off.status_code == status.HTTP_403_FORBIDDEN
        assert COOKIE_NAME not in login_off.cookies

        monkeypatch.setattr("app.api.auth.settings.demo_login_enabled", True)
        monkeypatch.setattr(
            "app.api.auth.settings.demo_user_email", "demo@studio.local"
        )
        monkeypatch.setattr(
            "app.api.auth.settings.demo_user_display_name", "Studio Demo"
        )

        status_on = await client.get("/auth/demo/status")
        assert status_on.status_code == status.HTTP_200_OK
        assert status_on.json() == {"enabled": True}

        missing_user_result = MagicMock()
        missing_user_result.scalar_one_or_none.return_value = None
        mock_db.execute.return_value = missing_user_result

        login_on = await client.post("/auth/demo/login")
        assert login_on.status_code == status.HTTP_200_OK
        assert login_on.json()["email"] == "demo@studio.local"
        assert login_on.json()["display_name"] == "Studio Demo"
        assert COOKIE_NAME in login_on.cookies


class _FakeAuthCacheRedis:
    """In-memory Cache Redis double for JWT/PAT cache & throttle tests."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(
        self,
        key: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0


@pytest.mark.asyncio
async def test_jwt_auth_cache_skips_db_and_invalidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated JWT requests hit Cache Redis without querying Postgres."""
    from app.services import token_svc

    fake_redis = _FakeAuthCacheRedis()
    monkeypatch.setattr(token_svc, "get_cache_redis_client", lambda: fake_redis)

    test_app = FastAPI()
    test_app.include_router(router)

    user_id = uuid.uuid4()
    mock_user = User(
        id=user_id,
        email="cached@example.com",
        display_name="Cached User",
        created_at=datetime.now(UTC),
        email_verified=True,
        is_active=True,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_user
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    jwt_token = create_access_token(user_id)
    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        cookies={COOKIE_NAME: jwt_token},
    ) as client:
        first = await client.get("/auth/me")
        assert first.status_code == status.HTTP_200_OK
        assert mock_db.get.await_count == 1
        assert fake_redis.ttls[token_svc.user_cache_key(user_id)] == 60

        second = await client.get("/auth/me")
        assert second.status_code == status.HTTP_200_OK
        assert second.json()["email"] == "cached@example.com"
        assert mock_db.get.await_count == 1

        await token_svc.invalidate_user_auth_cache(user_id)
        mock_db.get.return_value = None
        after_invalidate = await client.get("/auth/me")
        assert after_invalidate.status_code == status.HTTP_401_UNAUTHORIZED
        assert mock_db.get.await_count == 2


@pytest.mark.asyncio
async def test_pat_auth_cache_revoke_and_throttles_last_used_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """50 PAT calls hit Cache Redis, touch DB once, and revoke immediately."""
    from app.services import token_svc

    fake_redis = _FakeAuthCacheRedis()
    monkeypatch.setattr(token_svc, "get_cache_redis_client", lambda: fake_redis)

    touch_calls: list[uuid.UUID] = []
    monkeypatch.setattr(
        token_svc,
        "_schedule_pat_last_used_update",
        lambda token_id: touch_calls.append(token_id),
    )

    test_app = FastAPI()
    test_app.include_router(router)

    user_id = uuid.uuid4()
    raw_token, prefix, token_hash = generate_token()
    token_row = ApiToken(
        id=uuid.uuid4(),
        user_id=user_id,
        name="CI",
        token_prefix=prefix,
        token_hash=token_hash,
        created_at=datetime.now(UTC),
    )
    mock_user = User(
        id=user_id,
        email="pat-cache@example.com",
        created_at=datetime.now(UTC),
        email_verified=True,
        is_active=True,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_user
    token_result = MagicMock()
    token_result.scalar_one_or_none.return_value = token_row
    mock_db.execute.return_value = token_result
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = {"Authorization": f"Bearer {raw_token}"}
        for _ in range(50):
            resp = await client.get("/auth/me", headers=headers)
            assert resp.status_code == status.HTTP_200_OK

        # Only the first request queried Postgres and flushed last_used_at.
        assert mock_db.execute.await_count == 1
        assert mock_db.flush.await_count == 1
        assert touch_calls == []
        assert fake_redis.ttls[token_svc.pat_touch_key(token_row.id)] == 300
        assert fake_redis.ttls[token_svc.pat_cache_key(token_hash)] == 60

        # Revoking immediately deletes the PAT cache entry so next call is 401.
        revoked = await token_svc.revoke_token(mock_db, user_id, token_row.id)
        assert revoked is True
        assert token_svc.pat_cache_key(token_hash) not in fake_redis.store

        empty_result = MagicMock()
        empty_result.scalar_one_or_none.return_value = None
        mock_db.execute.return_value = empty_result
        rejected = await client.get("/auth/me", headers=headers)
        assert rejected.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.asyncio
async def test_get_current_user_cache_hit_opens_zero_db_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cached JWT auth resolves in Cache Redis without opening any DB session."""
    from app.services import token_svc

    fake_redis = _FakeAuthCacheRedis()
    monkeypatch.setattr(token_svc, "get_cache_redis_client", lambda: fake_redis)

    user_id = uuid.uuid4()
    cached_user = User(
        id=user_id,
        email="zero-db@example.com",
        created_at=datetime.now(UTC),
        email_verified=True,
        is_active=True,
    )
    await token_svc.cache_user(cached_user)

    db_open_calls = 0

    def _fail_if_db_opened() -> AsyncMock:
        nonlocal db_open_calls
        db_open_calls += 1
        return AsyncMock()

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_db_session] = _fail_if_db_opened

    jwt_token = create_access_token(user_id)
    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        cookies={COOKIE_NAME: jwt_token},
    ) as client:
        resp = await client.get("/auth/me")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["email"] == "zero-db@example.com"
        assert db_open_calls == 0
