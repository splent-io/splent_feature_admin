"""The generic list, edit and delete pages of a model keyed by something
other than an integer id: they answered 500 as soon as it had a row."""

import pytest

from splent_framework.db import db
from splent_io.splent_feature_admin.services import AdminService


class AdminTestCached(db.Model):
    """Keyed like lab_sessions' CachedModel: machine and model name."""

    __tablename__ = "admin_test_cached"
    # Kept off the panel's own list; the test adds it where it needs it.
    __admin_internal__ = True
    node = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), primary_key=True)
    gib = db.Column(db.Float, nullable=True)


@pytest.fixture
def cached_row(test_app, monkeypatch):
    with test_app.app_context():
        AdminTestCached.__table__.create(db.engine, checkfirst=True)
        db.session.add(AdminTestCached(node=1, name="org/Model-GGUF:Q8_0", gib=45.6))
        db.session.commit()
    models = AdminService.get_models()
    monkeypatch.setattr(
        AdminService,
        "get_models",
        staticmethod(lambda: {**models, "AdminTestCached": AdminTestCached}),
    )
    yield
    with test_app.app_context():
        db.session.remove()
        AdminTestCached.__table__.drop(db.engine, checkfirst=True)


def _key():
    record = AdminTestCached(node=1, name="org/Model-GGUF:Q8_0")
    return AdminService.url_args(record)["key"]


def test_the_list_links_rows_keyed_otherwise(logged_in_client, cached_row):
    response = logged_in_client.get("/admin/AdminTestCached")
    assert response.status_code == 200
    assert f'href="/admin/AdminTestCached/~{_key()}"'.encode() in response.data
    assert f'href="/admin/AdminTestCached/~{_key()}/delete"'.encode() in response.data


def test_such_a_row_opens_and_is_deleted(logged_in_client, cached_row, test_app):
    assert logged_in_client.get(f"/admin/AdminTestCached/~{_key()}").status_code == 200

    response = logged_in_client.post(f"/admin/AdminTestCached/~{_key()}/delete")

    assert response.status_code == 302
    with test_app.app_context():
        assert db.session.get(AdminTestCached, (1, "org/Model-GGUF:Q8_0")) is None


def test_a_key_that_names_nothing_goes_back_to_the_list(logged_in_client, cached_row):
    response = logged_in_client.get(
        "/admin/AdminTestCached/~bm90aGluZw", follow_redirects=True
    )
    assert response.request.path == "/admin/AdminTestCached"
