"""Tests for ``dashboard.login`` / ``HERMES_DASHBOARD_LOGIN`` (auto/internal/external)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hermes_cli.dashboard_auth.login_mode import (
    ENV_VAR,
    LOGIN_AUTO,
    LOGIN_EXTERNAL,
    LOGIN_INTERNAL,
    auto_sso_enabled,
    login_is_external,
    resolve_login_mode,
)


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)


def _with_config(value):
    section = {} if value is None else {"login": value}
    return patch(
        "hermes_cli.dashboard_auth.login_mode._load_dashboard_section",
        return_value=section,
    )


class TestLoginModePrecedence:
    def test_default_is_auto(self):
        with _with_config(None):
            assert resolve_login_mode() == LOGIN_AUTO
            assert auto_sso_enabled() is True
            assert login_is_external() is False

    def test_internal_disables_auto_sso(self, monkeypatch):
        monkeypatch.setenv(ENV_VAR, "internal")
        with _with_config(None):
            assert resolve_login_mode() == LOGIN_INTERNAL
            assert auto_sso_enabled() is False
            assert login_is_external() is False

    def test_external_enables_both_auto_sso_and_login_redirect(self, monkeypatch):
        monkeypatch.setenv(ENV_VAR, "  ExTeRnAl\n")
        with _with_config(None):
            assert resolve_login_mode() == LOGIN_EXTERNAL
            assert auto_sso_enabled() is True
            assert login_is_external() is True

    def test_env_beats_config(self, monkeypatch):
        monkeypatch.setenv(ENV_VAR, "internal")
        with _with_config("external"):
            assert resolve_login_mode() == LOGIN_INTERNAL

    def test_blank_env_does_not_shadow_config(self, monkeypatch):
        monkeypatch.setenv(ENV_VAR, "   ")
        with _with_config("external"):
            assert resolve_login_mode() == LOGIN_EXTERNAL

    def test_unrecognized_env_falls_through_to_config(self, monkeypatch):
        monkeypatch.setenv(ENV_VAR, "typo")
        with _with_config("external"):
            assert resolve_login_mode() == LOGIN_EXTERNAL

    def test_unrecognized_config_falls_back_to_auto(self):
        with _with_config("bogus"):
            assert resolve_login_mode() == LOGIN_AUTO

    def test_non_string_config_does_not_raise(self):
        with _with_config({"bad": True}):
            assert resolve_login_mode() == LOGIN_AUTO


class TestLoginModeIntegration:
    def _build_client(self, *, include_password: bool = False):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from hermes_cli.dashboard_auth import clear_providers, register_provider, routes as auth_routes
        from hermes_cli.dashboard_auth.middleware import gated_auth_middleware
        from tests.hermes_cli.conftest_dashboard_auth import StubAuthProvider

        clear_providers()
        register_provider(StubAuthProvider())
        if include_password:
            pw = StubAuthProvider()
            pw.name = "basic"
            pw.supports_password = True
            register_provider(pw)

        app = FastAPI()
        app.state.auth_required = True
        app.middleware("http")(gated_auth_middleware)
        app.include_router(auth_routes.router)

        @app.get("/sessions")
        async def sessions():
            return {"ok": True}

        return TestClient(app)

    def test_internal_mode_skips_auto_sso_on_root(self, monkeypatch):
        from hermes_cli.dashboard_auth import clear_providers

        client = self._build_client()
        try:
            monkeypatch.setenv(ENV_VAR, "internal")
            r = client.get("/sessions", follow_redirects=False)
            assert r.status_code == 302
            assert r.headers["location"].startswith("/login")

            r_login = client.get("/login", follow_redirects=False)
            assert r_login.status_code == 200
        finally:
            clear_providers()

    def test_external_mode_redirects_login_directly_to_idp(self, monkeypatch):
        from hermes_cli.dashboard_auth import clear_providers

        client = self._build_client()
        try:
            monkeypatch.setenv(ENV_VAR, "external")
            r = client.get("/login?next=/sessions", follow_redirects=False)
            assert r.status_code == 302
            assert r.headers["location"] == "/auth/login?provider=stub&next=%2Fsessions"
        finally:
            clear_providers()

    def test_external_mode_still_renders_when_password_provider_is_present(self, monkeypatch):
        from hermes_cli.dashboard_auth import clear_providers

        client = self._build_client(include_password=True)
        try:
            monkeypatch.setenv(ENV_VAR, "external")
            r = client.get("/login", follow_redirects=False)
            assert r.status_code == 200
        finally:
            clear_providers()
