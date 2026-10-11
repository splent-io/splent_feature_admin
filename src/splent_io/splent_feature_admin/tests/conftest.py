from splent_framework.fixtures.fixtures import *  # noqa: F401,F403
import pytest
from splent_io.splent_feature_auth.models import User
from splent_framework.db import db


class _UserRef:
    """Lightweight reference to a user that doesn't need a SQLAlchemy session."""

    def __init__(self, id, email):
        self.id = id
        self.email = email


def _account(test_app, email, password, role):
    """An account for the duration of one test, removed afterwards."""
    with test_app.app_context():
        existing = User.query.filter_by(email=email).first()
        if existing:
            db.session.delete(existing)
            db.session.commit()

        user = User(email=email, active=True, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        ref = _UserRef(user.id, user.email)

    yield ref

    with test_app.app_context():
        u = db.session.get(User, ref.id)
        if u:
            db.session.delete(u)
            db.session.commit()


def _sign_in(test_client, email, password):
    test_client.post(
        "/login",
        data={"email": email, "password": password},
        follow_redirects=True,
    )
    return test_client


@pytest.fixture(scope="function")
def admin_user(test_app):
    yield from _account(test_app, "admin@admin.com", "admin", "admin")


@pytest.fixture(scope="function")
def logged_in_client(test_client, admin_user):
    return _sign_in(test_client, "admin@admin.com", "admin")


# The other two roles the framework's gates know. Staff work in the panel
# through their own features' screens; a plain user only reads the site.


@pytest.fixture(scope="function")
def staff_user(test_app):
    yield from _account(test_app, "staff@admin.com", "staff", "staff")


@pytest.fixture(scope="function")
def staff_client(test_client, staff_user):
    return _sign_in(test_client, "staff@admin.com", "staff")


@pytest.fixture(scope="function")
def plain_user(test_app):
    yield from _account(test_app, "reader@admin.com", "reader", "user")


@pytest.fixture(scope="function")
def plain_client(test_client, plain_user):
    return _sign_in(test_client, "reader@admin.com", "reader")


@pytest.fixture
def in_english(test_app, test_client, monkeypatch):
    """The test client reads the site in English, the language these tests assert.

    A product speaks its own language (a Spanish wiki answers in Spanish), so a
    test that reads English text asks for it, the way the language switcher
    does, and English is offered for the length of the test if the product
    does not offer it.
    """
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "en" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "en"]
        )
    with test_client.session_transaction() as session:
        session["locale"] = "en"
    return test_client
