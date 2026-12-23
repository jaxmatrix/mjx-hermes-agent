"""Tests for generic trusted-proxy signed assertion auth and HERMES_DASHBOARD_BRAND_CSS."""
from __future__ import annotations

import time
from typing import Optional

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from hermes_cli.dashboard_auth import (
    AccountNotAllowedError,
    DashboardAuthProvider,
    LoginStart,
    ProviderError,
    RefreshExpiredError,
    Session,
    clear_providers,
    list_assertion_providers,
    register_provider,
)
from hermes_cli.dashboard_auth.login_page import render_auth_error_html, render_login_html
from hermes_cli.dashboard_auth.middleware import gated_auth_middleware
from hermes_cli.dashboard_auth.routes import router as auth_router


class _FakeAssertionProvider(DashboardAuthProvider):
    name = "proxy-assertion"
    display_name = "Proxy SSO"
    supports_session = False
    supports_assertion = True
    assertion_header = "x-proxy-jwt-assertion"
    sign_out_url = "/.proxy/sign_out"

    def __init__(self, *, allowed_email: str = "owner@example.com") -> None:
        self.allowed_email = allowed_email
        self.outage = False

    def verify_assertion(self, *, assertion: str) -> Optional[Session]:
        if self.outage:
            raise ProviderError("verifier unavailable")
        if assertion == "valid-owner":
            return Session(
                user_id="u-owner",
                email=self.allowed_email,
                display_name="Owner",
                org_id="",
                provider=self.name,
                expires_at=int(time.time()) + 300,
                access_token="",
                refresh_token="",
            )
        if assertion == "valid-other":
            raise AccountNotAllowedError("other@example.com is not allowed")
        return None

    def start_login(self, *, redirect_uri: str) -> LoginStart:
        raise ProviderError("proxy only")

    def complete_login(self, *, code: str, state: str, code_verifier: str, redirect_uri: str) -> Session:
        raise ProviderError("proxy only")

    def verify_session(self, *, access_token: str) -> Optional[Session]:
        return None

    def refresh_session(self, *, refresh_token: str) -> Session:
        raise RefreshExpiredError("proxy only")

    def revoke_session(self, *, refresh_token: str) -> None:
        return None


class _FakeSessionProvider(DashboardAuthProvider):
    name = "oidc"
    display_name = "OIDC"

    def start_login(self, *, redirect_uri: str) -> LoginStart:
        return LoginStart(redirect_url="https://idp.example.com/auth", cookie_payload={"state": "s"})

    def complete_login(self, *, code: str, state: str, code_verifier: str, redirect_uri: str) -> Session:
        raise ProviderError("unused")

    def verify_session(self, *, access_token: str) -> Optional[Session]:
        if access_token == "cookie-ok":
            return Session(
                user_id="u-cookie",
                email="owner@example.com",
                display_name="Owner",
                org_id="",
                provider=self.name,
                expires_at=int(time.time()) + 300,
                access_token=access_token,
                refresh_token="",
            )
        return None

    def refresh_session(self, *, refresh_token: str) -> Session:
        raise RefreshExpiredError("unused")

    def revoke_session(self, *, refresh_token: str) -> None:
        return None


@pytest.fixture(autouse=True)
def _reset_registry():
    clear_providers()
    yield
    clear_providers()


def _make_app() -> FastAPI:
    app = FastAPI()
    app.state.auth_required = True
    app.middleware("http")(gated_auth_middleware)
    app.include_router(auth_router)

    @app.get("/")
    async def index(request: Request):
        return {"user": request.state.session.email}

    @app.get("/api/ping")
    async def ping(request: Request):
        return {"ok": True, "user": request.state.session.email}

    return app


def test_assertion_provider_admits_owner_and_rejects_disallowed_and_forged():
    proxy = _FakeAssertionProvider()
    register_provider(proxy)
    register_provider(_FakeSessionProvider())
    assert list_assertion_providers() == [proxy]

    client = TestClient(_make_app(), follow_redirects=False)

    # Valid owner assertion passes without any session cookie.
    ok = client.get("/api/ping", headers={"x-proxy-jwt-assertion": "valid-owner"})
    assert ok.status_code == 200
    assert ok.json() == {"ok": True, "user": "owner@example.com"}

    # Genuine assertion for non-owner -> 403 JSON on /api/* and 403 HTML with sign-out link on page loads.
    denied_api = client.get("/api/ping", headers={"x-proxy-jwt-assertion": "valid-other"})
    assert denied_api.status_code == 403
    assert denied_api.json()["error"] == "account_not_allowed"

    denied_html = client.get("/", headers={"x-proxy-jwt-assertion": "valid-other"})
    assert denied_html.status_code == 403
    assert "/.proxy/sign_out" in denied_html.text
    assert "Use a different account" in denied_html.text

    # Forged assertion fails closed with 401 and does NOT fall through to a valid session cookie.
    forged = client.get(
        "/api/ping",
        headers={"x-proxy-jwt-assertion": "forged"},
        cookies={"hermes_session_at": "cookie-ok"},
    )
    assert forged.status_code == 401

    # Provider outage -> 503.
    proxy.outage = True
    outage = client.get("/api/ping", headers={"x-proxy-jwt-assertion": "valid-owner"})
    assert outage.status_code == 503


def test_login_and_logout_behind_assertion_proxy():
    register_provider(_FakeAssertionProvider())
    register_provider(_FakeSessionProvider())
    client = TestClient(_make_app(), follow_redirects=False)

    # Valid assertion visiting /login bounces straight home (or next).
    bounced = client.get("/login?next=%2Fsettings", headers={"x-proxy-jwt-assertion": "valid-owner"})
    assert bounced.status_code == 302
    assert bounced.headers["location"] == "/settings"

    # SPA fetch() to POST /auth/logout returns 200 JSON + sets hermes_signed_out marker.
    logout_resp = client.post(
        "/auth/logout",
        headers={
            "x-proxy-jwt-assertion": "valid-owner",
            "sec-fetch-mode": "cors",
        },
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json() == {"ok": True, "next": "/login"}
    assert "hermes_signed_out" in logout_resp.headers.get("set-cookie", "")

    # Subsequent /login visit with the signed-out cookie finishes sign-out at the proxy.
    finish = client.get(
        "/login",
        headers={"x-proxy-jwt-assertion": "valid-owner"},
        cookies={"hermes_signed_out": "1"},
    )
    assert finish.status_code == 302
    assert finish.headers["location"] == "/.proxy/sign_out"


def test_brand_css_env_injects_safe_stylesheet_only(monkeypatch):
    register_provider(_FakeSessionProvider())

    monkeypatch.setenv("HERMES_DASHBOARD_BRAND_CSS", "/_brand/theme.css")
    login_html = render_login_html()
    assert '<link rel="stylesheet" href="/_brand/theme.css">' in login_html

    err_html = render_auth_error_html(title="Access denied", message="Not allowed")
    assert '<link rel="stylesheet" href="/_brand/theme.css">' in err_html

    # Unsafe schemes and protocol-relative URLs are ignored.
    for unsafe in ("javascript:alert(1)", "//evil.example/a.css", "http://insecure.example/a.css"):
        monkeypatch.setenv("HERMES_DASHBOARD_BRAND_CSS", unsafe)
        assert "evil.example" not in render_login_html()
        assert "javascript:" not in render_login_html()
        assert "insecure.example" not in render_login_html()
