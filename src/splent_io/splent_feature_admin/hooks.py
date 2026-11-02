from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)
from flask import request, url_for
from flask_babel import gettext as _
from flask_login import current_user
from markupsafe import Markup, escape
from splent_framework.managers.security_headers_manager import csp_nonce

from splent_io.splent_feature_admin.services import AdminService


def admin_sidebar_link():
    """The way into the panel, for the accounts the dashboard lets in.

    A plain user saw it on their own account page and met a 403 behind it.
    """
    if not AdminService.can_open_panel(current_user):
        return ""
    active = (
        "active" if request.endpoint and request.endpoint.startswith("admin.") else ""
    )
    return (
        f'<li class="sidebar-item {active}">'
        f'<a class="sidebar-link" href="{url_for("admin.dashboard")}">'
        '<i class="align-middle" data-feather="settings"></i> '
        f'<span class="align-middle">{escape(_("Admin"))}</span>'
        "</a>"
        "</li>"
    )


# WordPress-style fixed top bar. CSS is inlined so it works on any public page
# (no feather icons there). The body offset only applies when the bar renders.
# The <style> carries the page's nonce, which the Content-Security-Policy asks
# of every inline style.
_ADMIN_BAR_CSS = (
    "#sp-adminbar{position:fixed;top:0;left:0;right:0;height:32px;background:#1d2327;"
    "color:#f0f0f1;display:flex;align-items:center;padding:0 6px;z-index:99999;"
    "font:13px/32px -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
    "box-shadow:0 1px 3px rgba(0,0,0,.25)}"
    "#sp-adminbar a{color:#f0f0f1;text-decoration:none;padding:0 10px;height:32px;"
    "display:inline-flex;align-items:center}"
    "#sp-adminbar a:hover{color:#72aee6;background:#2c3338}"
    "#sp-adminbar .sp-adminbar__brand{font-weight:600}"
    "#sp-adminbar .sp-adminbar__spacer{flex:1}"
    "#sp-adminbar .sp-adminbar__me{opacity:.7;padding:0 10px}"
    # On a phone the address would leave Log out past the screen.
    "@media(max-width:480px){#sp-adminbar .sp-adminbar__me{display:none}}"
    "body.cms-public{padding-top:32px}"
)


def admin_bar():
    """Top admin bar shown only to authenticated users (WordPress style).

    Rendered into the public shell through the ``layout.body_start`` hook, so it
    appears on every public page with quick access to the dashboard and logout.
    """
    if not (current_user and getattr(current_user, "is_authenticated", False)):
        return ""
    email = escape(getattr(current_user, "email", None) or _("Account"))
    # Content features add links about the page being read (edit it, create
    # a sibling) without this feature knowing any of them by name.
    context = "".join(hook() for hook in get_template_hooks("admin.bar.context"))
    # The dashboard only for those it lets in. Everyone signed in keeps the
    # rest of the bar: their own account and the way out.
    dashboard = (
        f'<a class="sp-adminbar__brand" href="{url_for("admin.dashboard")}">&#9881; {escape(_("Dashboard"))}</a>'
        if AdminService.can_open_panel(current_user)
        else ""
    )
    return (
        f'<style nonce="{escape(csp_nonce())}">{_ADMIN_BAR_CSS}</style>'
        '<div id="sp-adminbar">'
        f"{dashboard}"
        f'<a href="/">{escape(_("View site"))}</a>'
        f"{context}"
        '<span class="sp-adminbar__spacer"></span>'
        f'<span class="sp-adminbar__me">{email}</span>'
        f'<a href="{url_for("auth.logout")}">{escape(_("Log out"))}</a>'
        "</div>"
    )


# ── The panel's own stylesheet ─────────────────────────────────────────────
#
# The panel shell is the product's base template, which has no say over how
# this feature's screens behave. This fixes what every panel needs on any
# product: a wide table scrolls inside its card instead of being cut off,
# shows that it scrolls, and keeps its actions column in view; and a long
# address in the top bar shortens on a phone instead of pushing the bar off
# the screen. Order 50 leaves skins (200) the last word.
#
# It goes in the head through layout.head.css, the slot only the panel shell
# renders, so the public site does not load it.


def panel_assets():
    href = url_for("admin.assets", subfolder="css", filename="panel.css")
    return Markup('<link rel="stylesheet" href="{}">').format(href)


register_template_hook("layout.head.css", panel_assets, order=50)


# Ahead of everything else in the sidebar (the default order is 100), so the
# way into the panel is the first thing under the menu heading rather than
# whatever the feature load order left last. The same entry is in the menu
# registry (see _register_menu in __init__.py); this hook stays for one
# minor, for the shells that still render the slot instead of the registry.
register_template_hook("layout.authenticated_sidebar", admin_sidebar_link, order=10)
register_template_hook("layout.body_start", admin_bar)
