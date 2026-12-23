"""The server-rendered auth pages' safe-area contract.

On edge-to-edge mobile webviews (Android ``enableEdgeToEdge()`` / iOS notch),
the server-rendered ``/login`` and notice pages draw edge to edge outside any
SPA shell. Both ``_LOGIN_HTML_TEMPLATE`` and ``_NOTICE_HTML_TEMPLATE`` must
request ``viewport-fit=cover`` and pad all four sides with at least
``env(safe-area-inset-*)``.
"""

from __future__ import annotations

import re

import pytest

from hermes_cli.dashboard_auth.login_page import (
    _EMPTY_HTML,
    _LOGIN_HTML_TEMPLATE,
    _NOTICE_HTML_TEMPLATE,
)

DOCUMENTS = {
    "_LOGIN_HTML_TEMPLATE": _LOGIN_HTML_TEMPLATE.replace("{{", "{").replace("}}", "}"),
    "_NOTICE_HTML_TEMPLATE": _NOTICE_HTML_TEMPLATE,
    "_EMPTY_HTML": _EMPTY_HTML,
}


def body_layout_rule(document: str) -> str:
    """Return the declaration block of the ``body`` rule that lays the page out."""
    stripped = re.sub(r"/\*.*?\*/", "", document, flags=re.DOTALL)
    for match in re.finditer(r"(?:^|[};])\s*body\s*\{([^}]*)\}", stripped, re.MULTILINE):
        if "place-items" in match.group(1):
            return match.group(1)
    pytest.fail("no `body` rule with `place-items` found")


@pytest.mark.parametrize("name", sorted(DOCUMENTS))
class TestLoginPageSafeArea:
    def test_opts_into_the_display_cutout(self, name: str) -> None:
        assert re.search(
            r'<meta name="viewport" content="[^"]*viewport-fit=cover',
            DOCUMENTS[name],
        ), f"{name} does not request viewport-fit=cover"

    def test_pads_every_side_by_at_least_the_device_inset(self, name: str) -> None:
        rule = body_layout_rule(DOCUMENTS[name])
        for side in ("top", "bottom", "left", "right"):
            assert re.search(
                rf"padding-{side}:\s*max\([^;]*env\(safe-area-inset-{side}\)",
                rule,
            ), f"{name}: padding-{side} does not account for safe-area-inset-{side}"

    def test_leaves_no_shorthand_padding_to_override_them(self, name: str) -> None:
        rule = body_layout_rule(DOCUMENTS[name])
        assert not re.search(r"(^|[;\s])padding:", rule), (
            f"{name}: a `padding` shorthand would override the safe-area longhands"
        )
