import re
from datetime import timedelta
from hashlib import sha256

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.database import Base, utc_now
from app.main import create_app
from app.models import StaffSession
from app.repositories.users import UserRepository
from app.routers.auth import CSRF_HEADER, SESSION_COOKIE
from app.security import hash_password

pytestmark = pytest.mark.anyio


async def test_login_rotates_session_and_sets_cookie(
    client: AsyncClient, application: FastAPI, employee: dict[str, str]
) -> None:
    form = await client.get("/login")
    token = re.search(r'data-csrf-token="([A-Za-z0-9_-]+)"', form.text)[1]
    old_cookie = client.cookies[SESSION_COOKIE]
    pre_cookie_header = form.headers["set-cookie"].lower()
    assert "max-age=1800" in pre_cookie_header
    assert "httponly" in pre_cookie_header and "samesite=lax" in pre_cookie_header
    assert "secure" not in pre_cookie_header.split("; ")[1:]
    with application.state.session_factory() as session:
        temporary = session.get(StaffSession, sha256(old_cookie.encode()).hexdigest())
        assert temporary is not None and temporary.user_id is None
        assert timedelta(minutes=29) < temporary.expires_at - utc_now() <= timedelta(minutes=30)

    response = await client.post("/api/auth/login", json=employee, headers={CSRF_HEADER: token})

    assert response.status_code == 200
    assert set(response.json()) == {"csrf_token"}
    assert response.json()["csrf_token"] != token
    new_cookie = client.cookies[SESSION_COOKIE]
    assert new_cookie != old_cookie and new_cookie not in response.text
    cookie_header = response.headers["set-cookie"].lower()
    assert "max-age=28800" in cookie_header
    assert "httponly" in cookie_header and "samesite=lax" in cookie_header
    assert "secure" not in cookie_header.split("; ")[1:]
    assert response.headers["cache-control"] == "no-store"

    with application.state.session_factory() as session:
        assert session.get(StaffSession, sha256(old_cookie.encode()).hexdigest()) is None
        assert session.get(StaffSession, new_cookie) is None
        active = session.get(StaffSession, sha256(new_cookie.encode()).hexdigest())
        assert active is not None and active.user_id is not None
        assert timedelta(hours=7, minutes=59) < active.expires_at - utc_now() <= timedelta(hours=8)

    replay = await client.post(
        "/api/auth/login",
        json=employee,
        headers={"Cookie": f"{SESSION_COOKIE}={old_cookie}", CSRF_HEADER: token},
    )
    assert replay.status_code == 403


async def test_wrong_password_and_unknown_username_return_same_error(
    client: AsyncClient, employee: dict[str, str], login_csrf: str
) -> None:
    bad_password = await client.post(
        "/api/auth/login", json={**employee, "password": "wrong"}, headers={CSRF_HEADER: login_csrf}
    )
    unknown = await client.post(
        "/api/auth/login", json={**employee, "username": "unknown"}, headers={CSRF_HEADER: login_csrf}
    )

    assert bad_password.status_code == unknown.status_code == 401
    assert bad_password.json() == unknown.json()
    assert "set-cookie" not in bad_password.headers and "set-cookie" not in unknown.headers


@pytest.mark.parametrize("password", [None, "q" * 129, {"value": "synthetic-test-secret"}])
async def test_invalid_login_data_does_not_echo_password(
    client: AsyncClient, login_csrf: str, password: object
) -> None:
    result = await client.post(
        "/api/auth/login",
        json={"username": "operator", "password": password},
        headers={CSRF_HEADER: login_csrf},
    )

    assert result.status_code == 422
    assert result.json() == {"detail": "Некорректные данные запроса."}


async def test_login_requires_csrf_bound_to_its_session(
    client: AsyncClient, employee: dict[str, str], login_csrf: str
) -> None:
    missing = await client.post("/api/auth/login", json=employee)
    assert missing.status_code == 403
    client.cookies.clear()
    await client.get("/login")
    mismatched = await client.post("/api/auth/login", json=employee, headers={CSRF_HEADER: login_csrf})
    assert mismatched.status_code == 403


async def test_logout_invalidates_cookie_and_rejects_replay(client: AsyncClient, employee_csrf: str) -> None:
    raw_token = client.cookies[SESSION_COOKIE]
    missing_csrf = await client.post("/api/auth/logout")
    assert missing_csrf.status_code == 403
    assert (await client.get("/dashboard")).status_code == 200

    response = await client.post("/api/auth/logout", headers={CSRF_HEADER: employee_csrf})
    assert response.status_code == 204 and response.content == b""
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert SESSION_COOKIE not in client.cookies

    stale_cookie = {"Cookie": f"{SESSION_COOKIE}={raw_token}", CSRF_HEADER: employee_csrf}
    assert (await client.get("/api/tickets", headers=stale_cookie)).status_code == 401
    assert (await client.post("/api/auth/logout", headers=stale_cookie)).status_code == 401


async def test_expired_employee_session_cannot_access_api_or_dashboard(
    client: AsyncClient, application: FastAPI, employee_csrf: str
) -> None:
    token_hash = sha256(client.cookies[SESSION_COOKIE].encode()).hexdigest()
    with application.state.session_factory.begin() as session:
        record = session.get(StaffSession, token_hash)
        assert record is not None
        record.expires_at = utc_now() - timedelta(seconds=1)

    assert (await client.get("/api/tickets")).status_code == 401
    assert (await client.post("/api/auth/logout", headers={CSRF_HEADER: employee_csrf})).status_code == 401
    dashboard = await client.get("/dashboard")
    assert dashboard.status_code == 303 and dashboard.headers["location"] == "/login"


async def test_expired_login_session_cannot_be_used(
    client: AsyncClient, application: FastAPI, employee: dict[str, str], login_csrf: str
) -> None:
    old_cookie = client.cookies[SESSION_COOKIE]
    token_hash = sha256(old_cookie.encode()).hexdigest()
    with application.state.session_factory.begin() as session:
        record = session.get(StaffSession, token_hash)
        assert record is not None
        record.expires_at = utc_now() - timedelta(seconds=1)

    rejected = await client.post("/api/auth/login", json=employee, headers={CSRF_HEADER: login_csrf})
    assert rejected.status_code == 403
    assert (await client.get("/login")).status_code == 200
    assert client.cookies[SESSION_COOKIE] != old_cookie
    with application.state.session_factory() as session:
        assert session.get(StaffSession, token_hash) is None


async def test_dashboard_only_renders_for_authorized_employee(
    client: AsyncClient, employee: dict[str, str], login_csrf: str
) -> None:
    anonymous = await client.get("/dashboard")
    assert anonymous.status_code == 303 and anonymous.headers["location"] == "/login"

    signed_in = await client.post("/api/auth/login", json=employee, headers={CSRF_HEADER: login_csrf})
    dashboard = await client.get("/dashboard")
    assert signed_in.status_code == dashboard.status_code == 200
    assert '<form id="logout-form"' in dashboard.text
    assert f'class="staff-name">{employee["username"]}</span>' in dashboard.text
    assert 'data-summary-url="http://testserver/api/tickets/summary"' in dashboard.text
    assert 'data-status-url="http://testserver/api/tickets/ticket-id/status"' in dashboard.text
    assert signed_in.json()["csrf_token"] in dashboard.text
    assert client.cookies[SESSION_COOKIE] not in dashboard.text
    assert dashboard.headers["cache-control"] == "no-store"


async def test_secure_cookie_configuration_over_https(test_settings: Settings) -> None:
    app = create_app(test_settings.model_copy(update={"session_cookie_secure": True}))
    Base.metadata.create_all(app.state.engine)
    password = "synthetic-test-password"
    with app.state.session_factory.begin() as session:
        UserRepository(session).create(username="operator", password_hash=hash_password(password))

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as client:
            form = await client.get("/login")
            csrf = re.search(r'data-csrf-token="([A-Za-z0-9_-]+)"', form.text)[1]
            signed_in = await client.post(
                "/api/auth/login", json={"username": "operator", "password": password},
                headers={CSRF_HEADER: csrf},
            )
            signed_out = await client.post(
                "/api/auth/logout", headers={CSRF_HEADER: signed_in.json()["csrf_token"]}
            )

    assert [response.status_code for response in (form, signed_in, signed_out)] == [200, 200, 204]
    assert all("secure" in response.headers["set-cookie"].lower().split("; ")[1:]
               for response in (form, signed_in, signed_out))
