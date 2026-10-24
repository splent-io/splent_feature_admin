"""
Functional tests for admin routes.

Tests use Flask's test client to exercise full HTTP
request/response cycles (GET, POST, redirects, rendered HTML).
"""

import pytest


def test_dashboard_requires_login(test_client):
    response = test_client.get("/admin", follow_redirects=False)
    assert response.status_code in (302, 401)


# Assertions are structural (URLs, form fields, where a redirect lands)
# rather than prose: the rendered words depend on the product's locale.


def test_dashboard_accessible_when_logged_in(logged_in_client):
    response = logged_in_client.get("/admin")
    assert response.status_code == 200
    # The User card sends the admin to the accounts screen when the auth
    # feature offers one, and to the generic list otherwise.
    assert (
        b'href="/admin/users"' in response.data
        or b'href="/admin/User"' in response.data
    )


def test_model_list_requires_login(test_client):
    response = test_client.get("/admin/User", follow_redirects=False)
    assert response.status_code in (302, 401)


def test_model_list_accessible_when_logged_in(logged_in_client):
    response = logged_in_client.get("/admin/User")
    assert response.status_code == 200
    assert b"User" in response.data


def test_unknown_model_redirects_to_dashboard(logged_in_client):
    response = logged_in_client.get("/admin/NonExistentModel", follow_redirects=True)
    assert response.request.path == "/admin"


def test_create_form_renders(logged_in_client):
    response = logged_in_client.get("/admin/User/create")
    assert response.status_code == 200
    assert b"<form" in response.data
    assert b'name="email"' in response.data


def test_delete_nonexistent_record_redirects(logged_in_client):
    response = logged_in_client.get("/admin/User/99999/delete", follow_redirects=True)
    assert response.request.path == "/admin/User"


# Creating an account is the one thing every admin does on day one, and the
# form used to demand a typed created_at and stored an unticked switch as
# whatever the database felt like. These pin the behaviour a browser sees.


def _users():
    from splent_io.splent_feature_auth.models import User

    return User


def test_create_user_with_only_email_and_password(logged_in_client, test_app):
    response = logged_in_client.post(
        "/admin/User/create",
        data={
            "email": "new@example.com",
            "password": "s3cret-pass",
            "created_at": "",
            "active": "1",
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    with test_app.app_context():
        user = _users().query.filter_by(email="new@example.com").first()
        assert user is not None
        assert user.created_at is not None
        assert user.active is True
        assert user.password != "s3cret-pass"
        assert user.check_password("s3cret-pass")


def test_created_user_can_log_in(logged_in_client, test_client, test_app):
    logged_in_client.post(
        "/admin/User/create",
        data={
            "email": "new@example.com",
            "password": "s3cret-pass",
            "created_at": "",
            "active": "1",
        },
    )
    logged_in_client.get("/logout")
    response = test_client.post(
        "/login",
        data={"email": "new@example.com", "password": "s3cret-pass"},
        follow_redirects=False,
    )
    assert response.status_code == 302


@pytest.fixture
def in_english(test_app, logged_in_client, monkeypatch):
    """auth's messages are translated, and these tests read English."""
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "en" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "en"]
        )
    with logged_in_client.session_transaction() as session:
        session["locale"] = "en"


def test_a_new_account_follows_auths_password_policy(
    logged_in_client, test_app, monkeypatch, in_english
):
    """The accounts screen refused a short password and this screen took
    it. Both follow auth's policy now (AUTH_PASSWORD_MIN_LENGTH)."""
    monkeypatch.setitem(test_app.config, "AUTH_PASSWORD_MIN_LENGTH", 12)

    response = logged_in_client.post(
        "/admin/User/create",
        data={"email": "short@example.com", "password": "eleven-char", "active": "1"},
    )

    assert response.status_code == 200
    assert b"The password needs at least 12 characters." in response.data
    assert b'value="short@example.com"' in response.data
    assert b"eleven-char" not in response.data
    with test_app.app_context():
        assert _users().query.filter_by(email="short@example.com").first() is None


def test_a_password_found_in_a_breach_opens_no_account(
    logged_in_client, test_app, monkeypatch, in_english
):
    from splent_io.splent_feature_auth import passwords

    if not hasattr(passwords, "is_breached"):
        pytest.skip("this auth has no breach check")
    monkeypatch.setitem(test_app.config, "AUTH_PASSWORD_BREACH_CHECK", True)
    monkeypatch.setattr(passwords, "is_breached", lambda p: p == "password1234")

    response = logged_in_client.post(
        "/admin/User/create",
        data={"email": "leaky@example.com", "password": "password1234", "active": "1"},
    )

    assert b"data breach" in response.data
    with test_app.app_context():
        assert _users().query.filter_by(email="leaky@example.com").first() is None


def test_an_account_created_here_has_a_usable_password(logged_in_client, test_app):
    """has_usable_password is not on the form, so no unticked box turns it
    off: the password typed is the account's own."""
    logged_in_client.post(
        "/admin/User/create",
        data={"email": "own@example.com", "password": "s3cret-pass", "active": "1"},
    )

    with test_app.app_context():
        user = _users().query.filter_by(email="own@example.com").first()
        assert getattr(user, "has_usable_password", True) is True


def test_create_form_does_not_demand_a_timestamp(logged_in_client):
    response = logged_in_client.get("/admin/User/create")
    html = response.data.decode()
    created_at = html[
        html.index('name="created_at"') - 200 : html.index('name="created_at"') + 200
    ]
    assert "required" not in created_at
    assert 'type="password"' in html


def test_unticking_the_switch_deactivates_the_account(
    logged_in_client, test_app, admin_user, switched_off
):
    with test_app.app_context():
        user = _users()(email="other@example.com", password="x", active=True)
        from splent_framework.db import db

        db.session.add(user)
        db.session.commit()
        user_id = user.id
    response = logged_in_client.post(
        f"/admin/User/{user_id}",
        data={"email": "other@example.com", "created_at": "", **switched_off},
        follow_redirects=False,
    )
    assert response.status_code == 302
    with test_app.app_context():
        user = test_app.extensions["sqlalchemy"].session.get(_users(), user_id)
        assert user.active is False
        assert user.created_at is not None


def test_a_datetime_typed_by_the_browser_is_stored(logged_in_client, test_app):
    logged_in_client.post(
        "/admin/User/create",
        data={
            "email": "dated@example.com",
            "password": "s3cret-pass",
            "created_at": "2026-09-01T10:30",
            "active": "1",
        },
    )
    with test_app.app_context():
        user = _users().query.filter_by(email="dated@example.com").first()
        assert (
            user.created_at.year == 2026
            and user.created_at.month == 9
            and user.created_at.day == 1
        )


# The panel is where staff work too: their features hang screens off the
# sidebar, and the top bar and the sidebar both send them to /admin. What
# they must not get there is a wall of doors into the generic CRUD, nor
# Werkzeug's English 403 when they try one.


def test_staff_lands_on_the_dashboard(staff_client):
    response = staff_client.get("/admin")
    assert response.status_code == 200
    assert b"admin-welcome" in response.data
    assert b'href="/admin/User"' not in response.data
    assert b'href="/admin/User/create"' not in response.data


def test_admin_gets_no_welcome_text_but_the_cards(logged_in_client):
    response = logged_in_client.get("/admin")
    assert b"admin-welcome" not in response.data


def test_staff_gets_a_panel_403_from_the_generic_crud(staff_client):
    response = staff_client.get("/admin/User")
    assert response.status_code == 403
    assert b"<title>403 Forbidden</title>" not in response.data
    assert b"admin-error" in response.data
    # Staff may use the dashboard, so the way back is offered.
    assert b'href="/admin"' in response.data


def test_a_reader_gets_a_panel_403_at_the_door(plain_client):
    response = plain_client.get("/admin")
    assert response.status_code == 403
    assert b"admin-error" in response.data
    # Rendered inside the panel and in the reader's language, not Werkzeug's
    # bare English page. The shell's own links are not this test's business.
    assert b"Forbidden</h1>" not in response.data


def test_a_missing_address_under_admin_renders_in_the_panel(logged_in_client):
    # The asset route is the one place the blueprint itself answers 404.
    response = logged_in_client.get("/admin/js/does-not-exist.js")
    assert response.status_code == 404
    assert b"<title>404 Not Found</title>" not in response.data
    assert b"admin-error" in response.data


# The database refusing a row (a duplicate unique value, a blank required
# column) is an ordinary correction, not a crash: the form comes back with
# what was typed and a message that names the column.


def _alert(response) -> str:
    """The danger alert as a reader sees it.

    Unescaped, because Jinja writes the quotes around a column name as
    &#39; and the message under test names the column in quotes.
    """
    import html as html_module

    html = response.data.decode()
    start = html.index("alert-danger")
    return html_module.unescape(html[start : start + 400])


def test_a_duplicate_unique_value_comes_back_to_the_form(logged_in_client):
    response = logged_in_client.post(
        "/admin/User/create",
        data={
            "email": "admin@admin.com",
            "password": "s3cret-pass",
            "created_at": "",
            "active": "1",
        },
    )
    assert response.status_code == 200
    assert "'email'" in _alert(response)
    assert b'value="admin@admin.com"' in response.data
    # The secret is the one thing not echoed back.
    assert b"s3cret-pass" not in response.data


def test_an_empty_required_field_comes_back_to_the_form(logged_in_client, test_app):
    response = logged_in_client.post(
        "/admin/User/create",
        data={
            "email": "half@example.com",
            "password": "",
            "created_at": "",
            "active": "1",
        },
    )
    assert response.status_code == 200
    assert "'password'" in _alert(response)
    assert b'value="half@example.com"' in response.data
    with test_app.app_context():
        assert _users().query.filter_by(email="half@example.com").first() is None


def test_a_duplicate_on_update_comes_back_to_the_form(logged_in_client, test_app):
    with test_app.app_context():
        from splent_framework.db import db

        user = _users()(email="other@example.com", password="x", active=True)
        db.session.add(user)
        db.session.commit()
        user_id = user.id
    response = logged_in_client.post(
        f"/admin/User/{user_id}",
        data={"email": "admin@admin.com", "created_at": "", "active": "1"},
    )
    assert response.status_code == 200
    assert "'email'" in _alert(response)
    with test_app.app_context():
        user = test_app.extensions["sqlalchemy"].session.get(_users(), user_id)
        assert user.email == "other@example.com"
        assert user.active is True


# A credential is never shown, whatever the screen.


def test_the_password_hash_is_never_shown(logged_in_client, test_app):
    with test_app.app_context():
        from splent_framework.db import db

        user = _users()(email="other@example.com", password="x", active=True)
        db.session.add(user)
        db.session.commit()
        user_id, stored = user.id, user.password
    assert stored and stored != "x"

    listing = logged_in_client.get("/admin/User")
    assert listing.status_code == 200
    assert stored.encode() not in listing.data
    head = listing.data.decode()
    assert "password" not in head[head.index("<thead") : head.index("</thead>")]

    editing = logged_in_client.get(f"/admin/User/{user_id}")
    assert editing.status_code == 200
    assert stored.encode() not in editing.data
    assert b'name="password"' not in editing.data

    deleting = logged_in_client.get(f"/admin/User/{user_id}/delete")
    assert deleting.status_code == 200
    assert stored.encode() not in deleting.data


# The account doing the editing cannot lock itself out from here.


def test_an_admin_cannot_deactivate_their_own_account(
    logged_in_client, test_app, admin_user, switched_off
):
    response = logged_in_client.post(
        f"/admin/User/{admin_user.id}",
        data={"email": "admin@admin.com", "created_at": "", **switched_off},
    )
    assert response.status_code == 200
    assert b"alert-danger" in response.data
    with test_app.app_context():
        user = test_app.extensions["sqlalchemy"].session.get(_users(), admin_user.id)
        assert user.active is True


def test_an_admin_can_still_edit_their_own_account(
    logged_in_client, test_app, admin_user
):
    response = logged_in_client.post(
        f"/admin/User/{admin_user.id}",
        data={"email": "renamed@admin.com", "created_at": "", "active": "1"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    with test_app.app_context():
        user = test_app.extensions["sqlalchemy"].session.get(_users(), admin_user.id)
        assert user.email == "renamed@admin.com"


def test_an_admin_cannot_delete_their_own_account(
    logged_in_client, test_app, admin_user
):
    response = logged_in_client.post(
        f"/admin/User/{admin_user.id}/delete", follow_redirects=False
    )
    assert response.status_code == 302
    with test_app.app_context():
        assert (
            test_app.extensions["sqlalchemy"].session.get(_users(), admin_user.id)
            is not None
        )


# The way into the panel comes first in the sidebar, whatever order the
# features were loaded in.


def test_the_admin_link_leads_the_sidebar(logged_in_client):
    html = logged_in_client.get("/admin").data.decode()
    assert html.index('href="/admin"') < html.index('href="/logout"')
