"""
Integration tests for what the generic CRUD does when the database says no.

A refused flush used to leave the session in a failed state and the request
answering 500. The service now rolls back and re-raises, so the route can
explain the refusal on a page rendered with that same session.
"""

import pytest
from sqlalchemy.exc import SQLAlchemyError

from splent_io.splent_feature_admin.services import AdminService
from splent_io.splent_feature_auth.models import User
from splent_framework.db import db


def test_create_record_rolls_back_a_duplicate(test_app, admin_user):
    with test_app.app_context():
        with pytest.raises(SQLAlchemyError) as refused:
            AdminService.create_record(
                User, {"email": "admin@admin.com", "password": "x"}
            )
        # The same session still answers, and the driver's text names the
        # column so the route can too.
        assert AdminService.count_records(User) >= 1
        assert AdminService.explain_error(refused.value, User) == (
            "duplicate",
            "email",
        )


def test_create_record_rolls_back_a_missing_required_value(test_app):
    with test_app.app_context():
        with pytest.raises(SQLAlchemyError) as refused:
            AdminService.create_record(User, {"email": "blank@example.com"})
        assert AdminService.explain_error(refused.value, User) == (
            "missing",
            "password",
        )
        assert User.query.filter_by(email="blank@example.com").first() is None


def test_update_record_rolls_back_and_keeps_what_was_stored(test_app, admin_user):
    with test_app.app_context():
        user = User(email="other@example.com", password="x", active=True)
        db.session.add(user)
        db.session.commit()

        with pytest.raises(SQLAlchemyError):
            AdminService.update_record(user, {"email": "admin@admin.com"}, User)
        db.session.refresh(user)
        assert user.email == "other@example.com"

        db.session.delete(user)
        db.session.commit()


def test_secret_columns_are_never_listed_or_shown(test_app):
    with test_app.app_context():
        assert "password" not in {
            c["name"] for c in AdminService.get_list_columns(User)
        }
        assert "password" not in {
            c["name"] for c in AdminService.get_display_columns(User)
        }
        assert "password" in {
            c["name"] for c in AdminService.get_editable_columns(User)
        }


def test_deactivates_reads_the_switch_as_a_browser_sends_it(
    test_app, switch_with_a_date
):
    with test_app.app_context():
        if switch_with_a_date:
            assert AdminService.deactivates(User, {"email": "a@b.com"}) is False
            assert AdminService.deactivates(User, {"disabled_at": ""}) is False
            assert (
                AdminService.deactivates(User, {"disabled_at": "2026-10-23T10:00"})
                is True
            )
            return
        assert AdminService.deactivates(User, {"email": "a@b.com"}) is True
        assert AdminService.deactivates(User, {"active": ""}) is True
        assert AdminService.deactivates(User, {"active": "1"}) is False
