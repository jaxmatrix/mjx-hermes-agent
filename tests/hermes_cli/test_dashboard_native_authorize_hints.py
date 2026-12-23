"""Tests for optional connector_id authorize hints on /auth/native/authorize."""
from __future__ import annotations

import urllib.parse
from typing import Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli.dashboard_auth import (
    DashboardAuthProvider,
    LoginStart,
    ProviderError,
    RefreshExpiredError,
    Session,
    clear_providers,
    register_provider,
)
from hermes_cli.dashboard_auth.routes import router as auth_router
from plugins.dashboard_auth.self_hosted import SelfHostedOIDCProvider


class _PlainProvider(DashboardAuthProvider):
    """Provider that does NOT opt into authorize_hints — must keep receiving start_login(redirect_uri=...)."""

    name = "plain"
    display_name = "Plain"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def start_login(self, *, redirect_uri: str) -> LoginStart:
        self.calls.append(redirect_uri)
        return LoginStart(redirect_url="https://plain.example/auth", cookie_payload={"state": "s1"})

    def complete_login(self, *, code: str, state: str, code_verifier: str, redirect_uri: str) -> Session:
        raise ProviderError("unused")

    def verify_session(self, *, access_token: str) -> Optional[Session]:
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
    app.include_router(auth_router)
    return app


def test_native_authorize_validates_and_forwards_connector_id():
    provider = SelfHostedOIDCProvider(issuer="https://idp.example.com", client_id="dash-client")
    provider._discovery = {
        "issuer": "https://idp.example.com",
        "authorization_endpoint": "https://idp.example.com/auth",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/keys",
    }
    provider._discovery_fetched_at = 1e18
    register_provider(provider)

    client = TestClient(_make_app(), follow_redirects=False)
    base_params = {
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "code_challenge_method": "S256",
        "redirect_uri": "http://127.0.0.1:49152/callback",
        "state": "client-state-1",
    }

    # Valid slug forwarded to IdP authorize URL.
    r = client.get("/auth/native/authorize", params={**base_params, "connector_id": "google"})
    assert r.status_code == 302
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)
    assert qs["connector_id"] == ["google"]

    # Invalid slugs rejected with 400 before side effects.
    for bad in ("Google", "../evil", "a b", "-dash", "a" * 65):
        bad_r = client.get("/auth/native/authorize", params={**base_params, "connector_id": bad})
        assert bad_r.status_code == 400, f"expected 400 for {bad!r}"


def test_non_opting_provider_never_receives_authorize_hints():
    plain = _PlainProvider()
    register_provider(plain)
    client = TestClient(_make_app(), follow_redirects=False)

    r = client.get(
        "/auth/native/authorize",
        params={
            "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            "code_challenge_method": "S256",
            "redirect_uri": "http://127.0.0.1:49152/callback",
            "state": "s",
            "connector_id": "google",
        },
    )
    assert r.status_code == 302
    assert len(plain.calls) == 1


def test_self_hosted_drops_unlisted_hints():
    provider = SelfHostedOIDCProvider(issuer="https://idp.example.com", client_id="dash-client")
    provider._discovery = {
        "issuer": "https://idp.example.com",
        "authorization_endpoint": "https://idp.example.com/auth",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/keys",
    }
    provider._discovery_fetched_at = 1e18

    ls = provider.start_login(
        redirect_uri="https://dash.example.com/auth/callback",
        authorize_hints={"connector_id": "google", "prompt": "none", "extra": "dropped"},
    )
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(ls.redirect_url).query)
    assert qs["connector_id"] == ["google"]
    assert "prompt" not in qs
    assert "extra" not in qs
