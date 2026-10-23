"""The panel's entry in the application shell's menu registry.

admin registers it first in the Administration section without naming any
roles, so it takes the ones role_required gives the dashboard and shows to
exactly the accounts the panel lets in.
"""

from types import SimpleNamespace

import pytest
from flask import Flask
from flask_login import LoginManager, login_user

import splent_io.splent_feature_admin.routes  # noqa: F401  (the gated screens)
from splent_framework.nav.menu_registry import clear_menus, get_menu_items, menu
from splent_io.splent_feature_admin import admin_bp, init_feature


class _Account(SimpleNamespace):
    is_authenticated = True
    is_anonymous = False

    @property
    def is_active(self):
        return self.active

    def get_id(self):
        return str(self.id)


@pytest.fixture
def app(no_access_policies):
    clear_menus()
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    LoginManager(app).user_loader(lambda account_id: None)
    app.register_blueprint(admin_bp)
    init_feature(app)
    yield app
    clear_menus()


def _entries(app, path="/admin", account=None):
    with app.test_request_context(path):
        if account is not None:
            login_user(account, force=True)
        return menu("admin")


def test_the_entry_opens_the_dashboard_from_the_administration_section(app):
    (item,) = [item for item in get_menu_items() if item.key == "admin"]

    assert item.endpoint == "admin.dashboard"
    assert item.section == "admin"
    assert item.order == 10
    assert item.icon == "grid"
    assert item.roles is None
    assert item.match == ("admin.",)


@pytest.mark.parametrize("role", ["admin", "staff"])
def test_the_roles_the_panel_lets_in_see_it(app, role):
    account = _Account(id=1, role=role, active=True)

    assert [entry["key"] for entry in _entries(app, account=account)] == ["admin"]


def test_the_entry_does_not_repeat_the_section_heading(app):
    account = _Account(id=1, role="admin", active=True)

    (entry,) = _entries(app, account=account)

    assert entry["label"] == "Dashboard"


@pytest.mark.parametrize(
    "account",
    [
        _Account(id=2, role="user", active=True),
        _Account(id=3, role="admin", active=False),
        None,
    ],
    ids=["user", "inactive admin", "anonymous"],
)
def test_an_account_the_panel_refuses_does_not_see_it(app, account):
    assert _entries(app, account=account) == []


def test_it_is_current_on_every_screen_of_the_panel(app):
    account = _Account(id=1, role="admin", active=True)

    (entry,) = _entries(app, path="/admin/User/create", account=account)

    assert entry["active"] is True
    assert entry["aria_current"] == "page"
