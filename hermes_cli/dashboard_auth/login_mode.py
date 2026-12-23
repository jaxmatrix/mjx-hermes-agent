"""Where the dashboard's login page comes from: auto, internal, or external IdP.

Three modes controlled by ``dashboard.login`` / ``HERMES_DASHBOARD_LOGIN``:

* ``"auto"`` (default) — upstream default behavior: an unauthenticated HTML
  navigation auto-redirects once to a sole non-password IdP (with a one-shot
  loop-guard cookie), while ``GET /login`` always renders the Hermes login page.
* ``"internal"`` — always render the Hermes ``/login`` page; disables auto-SSO
  redirects on document loads so single-OIDC self-hosted installs always see
  the local sign-in screen.
* ``"external"`` — a branded IdP sits in front of the dashboard, so both
  unauthenticated HTML loads and ``GET /login`` redirect straight to the sole
  non-password IdP. Multi-provider setups and any password-backed provider
  still render ``/login`` so break-glass basic auth remains reachable.
"""
from __future__ import annotations

import logging
import os

from hermes_cli.dashboard_auth.prefix import _load_dashboard_section

_log = logging.getLogger(__name__)

LOGIN_AUTO = "auto"
LOGIN_INTERNAL = "internal"
LOGIN_EXTERNAL = "external"

_VALID = frozenset({LOGIN_AUTO, LOGIN_INTERNAL, LOGIN_EXTERNAL})
_DEFAULT = LOGIN_AUTO

ENV_VAR = "HERMES_DASHBOARD_LOGIN"


def _clean(raw: object) -> str:
    """Normalize a candidate value; ``""`` when unrecognized."""
    value = str(raw or "").strip().lower()
    return value if value in _VALID else ""


def resolve_login_mode() -> str:
    """Resolve ``dashboard.login`` — ``"auto"``, ``"internal"``, or ``"external"``.

    Precedence:
      1. ``HERMES_DASHBOARD_LOGIN`` env var, when non-empty after strip.
      2. ``dashboard.login`` in ``config.yaml``.
      3. ``"auto"``.
    """
    env_raw = os.environ.get(ENV_VAR, "")
    env_clean = _clean(env_raw)
    if env_clean:
        return env_clean
    if str(env_raw or "").strip():
        _log.warning(
            "dashboard-auth: %s=%r is not one of %s; ignoring it",
            ENV_VAR, env_raw, ", ".join(sorted(_VALID)),
        )

    cfg_raw = _load_dashboard_section().get("login", "")
    cfg_clean = _clean(cfg_raw)
    if cfg_clean:
        return cfg_clean
    if str(cfg_raw or "").strip():
        _log.warning(
            "dashboard-auth: dashboard.login=%r in config.yaml is not one of %s; falling back to %r",
            cfg_raw, ", ".join(sorted(_VALID)), _DEFAULT,
        )
    return _DEFAULT


def auto_sso_enabled() -> bool:
    """True when unauthenticated HTML loads may auto-redirect to a sole non-password IdP."""
    return resolve_login_mode() != LOGIN_INTERNAL


def login_is_external() -> bool:
    """True when ``GET /login`` itself should hand off directly to a sole non-password IdP."""
    return resolve_login_mode() == LOGIN_EXTERNAL
