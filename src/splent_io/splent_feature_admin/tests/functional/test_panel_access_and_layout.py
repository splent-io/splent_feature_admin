"""The way into the panel is offered only to accounts that may open it, a
refused delete says what is in the way, and wide lists keep their actions.

A plain user saw Admin in the sidebar of their own account page and met a
403 behind it, and deleting a record other rows still pointed at said only
that something somewhere depended on it.
"""

import pytest
from flask_login import login_user
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from splent_framework.db import db
from splent_io.splent_feature_admin import hooks as admin_hooks
from splent_io.splent_feature_admin.services import AdminService
from splent_io.splent_feature_auth.models import User

SIDEBAR_LINK = b'<a class="sidebar-link" href="/admin">'


# ── The sidebar link and the top bar ─────────────────────────────────────────


def test_a_plain_user_is_not_offered_the_panel(plain_client):
    response = plain_client.get("/account")
    assert response.status_code == 200
    assert SIDEBAR_LINK not in response.data


def test_staff_are_offered_the_panel(staff_client):
    assert SIDEBAR_LINK in staff_client.get("/account").data


def test_administrators_are_offered_the_panel(logged_in_client):
    assert SIDEBAR_LINK in logged_in_client.get("/account").data


def _admin_bar_for(test_app, account_id):
    with test_app.test_request_context("/"):
        login_user(db.session.get(User, account_id))
        return admin_hooks.admin_bar()


def test_the_top_bar_sends_no_plain_user_to_the_dashboard(test_app, plain_user):
    html = _admin_bar_for(test_app, plain_user.id)
    assert 'href="/admin"' not in html
    # The rest of the bar (the way out) is still theirs.
    assert 'href="/logout"' in html


def test_the_top_bar_keeps_the_dashboard_for_staff(test_app, staff_user):
    assert 'href="/admin"' in _admin_bar_for(test_app, staff_user.id)


# ── A delete the database refuses ────────────────────────────────────────────


def test_a_refused_delete_names_what_is_in_the_way(
    logged_in_client, test_app, monkeypatch
):
    with test_app.app_context():
        other = User(email="owner@example.com", password="owner1234")
        db.session.add(other)
        db.session.commit()
        other_id = other.id

    def refuse(record):
        raise IntegrityError(
            "DELETE FROM user",
            {},
            Exception(
                "(1451, 'Cannot delete or update a parent row: a foreign key "
                "constraint fails (`app_db`.`widget_ledger`, CONSTRAINT `widget_ledger_ibfk_1` "
                "FOREIGN KEY (`owner_id`) REFERENCES `user` (`id`))')"
            ),
        )

    monkeypatch.setattr(AdminService, "delete_record", staticmethod(refuse))
    response = logged_in_client.post(
        f"/admin/User/{other_id}/delete", follow_redirects=True
    )
    assert response.status_code == 200
    assert response.request.path == "/admin/User"
    assert b"alert-danger" in response.data
    assert b"widget_ledger" in response.data


# ── An account other rows still belong to, refused for real ──────────────────
#
# The test above stands in for the database. These let the database refuse:
# a table of a feature that does not clear its rows when an account goes, and
# the marketplace's own product lines when spl_registry is installed. An
# account can be switched off, so the message points there instead of at a
# 500 or a bare refusal.


@pytest.fixture
def owner_id(test_client, test_app):
    with test_app.app_context():
        owner = User(email="owner@example.com", password="owner1234")
        db.session.add(owner)
        db.session.commit()
        return owner.id


@pytest.fixture
def ledger_row(test_app, owner_id):
    """A row in a table no feature clears, pointing at the account."""
    with test_app.app_context():
        with db.engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS widget_ledger"))
            conn.execute(
                text(
                    "CREATE TABLE widget_ledger ("
                    " id INTEGER PRIMARY KEY,"
                    " owner_id INTEGER NOT NULL,"
                    " CONSTRAINT widget_ledger_owner FOREIGN KEY (owner_id)"
                    " REFERENCES `user` (id))"
                )
            )
            conn.execute(
                text("INSERT INTO widget_ledger (id, owner_id) VALUES (1, :o)"),
                {"o": owner_id},
            )
    yield owner_id
    with test_app.app_context():
        db.session.remove()
        with db.engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS widget_ledger"))


def _still_there(test_app, user_id):
    with test_app.app_context():
        return db.session.get(User, user_id) is not None


@pytest.mark.usefixtures("in_english")
def test_the_generic_delete_of_an_account_others_point_at_is_refused_with_a_way_out(
    logged_in_client, test_app, ledger_row
):
    response = logged_in_client.post(
        f"/admin/User/{ledger_row}/delete", follow_redirects=True
    )
    assert response.status_code == 200
    assert response.request.path == "/admin/User"
    html = response.get_data(as_text=True)
    assert "alert-danger" in html
    assert "widget_ledger" in html
    assert "Deactivate it instead" in html
    assert _still_there(test_app, ledger_row)


def test_the_generic_delete_of_an_spl_owner_is_refused_not_a_500(
    logged_in_client, test_app, owner_id
):
    if "spl" not in db.metadata.tables:
        pytest.skip("spl_registry is not installed in this product")
    from splent_io.splent_feature_spl_registry.models import Spl

    with test_app.app_context():
        db.session.add(Spl(name="owned-line", owner_id=owner_id))
        db.session.commit()

    response = logged_in_client.post(
        f"/admin/User/{owner_id}/delete", follow_redirects=True
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "alert-danger" in html
    assert "Deactivate it instead" in html
    assert _still_there(test_app, owner_id)


# ── Wide lists and small screens ─────────────────────────────────────────────


def test_the_actions_column_stays_in_view(logged_in_client):
    html = logged_in_client.get("/admin/User").data.decode()
    assert 'class="text-end text-nowrap sp-sticky-end"' in html


def test_the_panel_stylesheet_loads_in_the_panel(logged_in_client):
    html = logged_in_client.get("/admin").data.decode()
    assert "/css/panel.css" in html


def test_the_panel_stylesheet_is_served(logged_in_client):
    from flask import url_for

    with logged_in_client.application.test_request_context():
        css = url_for("admin.assets", subfolder="css", filename="panel.css")
    response = logged_in_client.get(css)
    assert response.status_code == 200
    # Wide tables scroll inside their box, never clipped.
    assert b"overflow-x: auto" in response.data
