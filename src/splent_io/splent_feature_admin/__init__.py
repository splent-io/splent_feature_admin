from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_admin.services import AdminService

admin_bp = create_blueprint(__name__)


def init_feature(app):
    register_service(app, "AdminService", AdminService)
    _register_menu()


def _register_menu():
    """The way into the panel, first in the Administration section.

    No roles here: the entry takes the ones role_required gives the
    dashboard (splent_framework.roles.PANEL_ROLES), so it shows to exactly the accounts
    the panel lets in. It is current on every screen of the blueprint, and
    a more precise entry of another feature (auth's Users) wins on its own.
    It reads Dashboard, as the admin bar's link does: under the section's
    Administration heading, Admin would say the same thing twice, word for
    word in Spanish. The layout.authenticated_sidebar hook in hooks.py
    draws the panel's link, with its old label, for the shells that still
    render slots; it stays for one minor, and a shell draws one or the
    other, never both.
    """
    from flask_babel import lazy_gettext as _l
    from splent_framework.nav.menu_registry import register_menu_item

    register_menu_item(
        "admin",
        _l("Dashboard"),
        endpoint="admin.dashboard",
        icon="grid",
        section="admin",
        order=10,
        match="admin.",
    )


def inject_context_vars(app):
    return {}
