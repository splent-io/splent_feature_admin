import pytest
from unittest.mock import MagicMock, patch
from splent_io.splent_feature_admin.services import AdminService


def test_get_models_returns_dict():
    with patch.object(AdminService, "get_models") as mock_get:
        mock_model = MagicMock()
        mock_get.return_value = {"FakeModel": mock_model}

        result = AdminService.get_models()

        assert "FakeModel" in result
        assert result["FakeModel"] is mock_model


def test_get_model_returns_none_for_unknown():
    with patch.object(AdminService, "get_models", return_value={}):
        result = AdminService.get_model("NonExistent")
        assert result is None


@patch("splent_io.splent_feature_admin.services.sa_inspect")
def test_get_columns_returns_metadata(mock_inspect):
    mock_col = MagicMock()
    mock_col.name = "id"
    mock_col.type = MagicMock(__str__=lambda self: "INTEGER")
    mock_col.primary_key = True
    mock_col.nullable = False
    mock_col.foreign_keys = set()

    mock_mapper = MagicMock()
    mock_mapper.columns = [mock_col]
    mock_inspect.return_value = mock_mapper

    model = MagicMock()
    result = AdminService.get_columns(model)

    assert len(result) == 1
    assert result[0]["name"] == "id"
    assert result[0]["primary_key"] is True


@patch("splent_io.splent_feature_admin.services.sa_inspect")
def test_get_editable_columns_excludes_pk(mock_inspect):
    pk_col = MagicMock()
    pk_col.name = "id"
    pk_col.type = MagicMock(__str__=lambda self: "INTEGER")
    pk_col.primary_key = True
    pk_col.nullable = False
    pk_col.foreign_keys = set()

    data_col = MagicMock()
    data_col.name = "email"
    data_col.type = MagicMock(__str__=lambda self: "VARCHAR(256)")
    data_col.primary_key = False
    data_col.nullable = False
    data_col.foreign_keys = set()

    mock_mapper = MagicMock()
    mock_mapper.columns = [pk_col, data_col]
    mock_inspect.return_value = mock_mapper

    model = MagicMock()
    result = AdminService.get_editable_columns(model)

    assert len(result) == 1
    assert result[0]["name"] == "email"


# explain_error reads the driver's own text, so what it understands is pinned
# per dialect a product may run on. Nothing here touches a database.


class _Refused(Exception):
    def __init__(self, text):
        super().__init__(text)
        self.orig = Exception(text)


_USER_COLUMNS = [{"name": n} for n in ("id", "email", "password", "role")]


@pytest.mark.parametrize(
    "text, expected",
    [
        # MySQL / MariaDB
        (
            "(1062, \"Duplicate entry 'a@b.com' for key 'user.email'\")",
            ("duplicate", "email"),
        ),
        (
            "(1062, \"Duplicate entry 'email' for key 'user.role'\")",
            ("duplicate", "role"),
        ),
        ("(1048, \"Column 'password' cannot be null\")", ("missing", "password")),
        # SQLite
        ("UNIQUE constraint failed: user.email", ("duplicate", "email")),
        ("NOT NULL constraint failed: user.password", ("missing", "password")),
        # PostgreSQL
        (
            'null value in column "password" of relation "user" violates not-null constraint',
            ("missing", "password"),
        ),
        (
            'duplicate key value violates unique constraint "user_email_key"',
            ("duplicate", None),
        ),
        # Anything else
        ("Data too long for column 'email' at row 1", (None, "email")),
        ("Lock wait timeout exceeded", (None, None)),
    ],
)
def test_explain_error_reads_the_driver_text(text, expected):
    with patch.object(AdminService, "get_columns", return_value=_USER_COLUMNS):
        assert AdminService.explain_error(_Refused(text), MagicMock()) == expected


def test_secret_columns_are_flagged():
    from splent_io.splent_feature_admin.services import _is_secret

    assert _is_secret("password")
    assert _is_secret("Password")
    assert _is_secret("token_hash")
    assert not _is_secret("passwords_reset_at")
    assert not _is_secret("hash_algorithm")


# ── Who the panel is for ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "role, expected",
    [("admin", True), ("staff", True), ("user", False), (None, False)],
)
def test_can_open_panel_follows_the_dashboard_gate(role, expected):
    account = MagicMock(role=role)
    assert AdminService.can_open_panel(account) is expected


def test_a_deactivated_admin_cannot_open_the_panel():
    """role_required refuses an inactive account, so the link must not show."""
    account = MagicMock(role="admin", active=False, is_authenticated=True)
    assert AdminService.can_open_panel(account) is False


def test_an_anonymous_visitor_cannot_open_the_panel():
    class Anonymous:
        pass

    assert AdminService.can_open_panel(Anonymous()) is False


# ── A delete the database refuses ────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "(1451, 'Cannot delete or update a parent row: a foreign key "
            "constraint fails (`app_db`.`api_token`, CONSTRAINT `api_token_ibfk_1` "
            "FOREIGN KEY (`user_id`) REFERENCES `user` (`id`))')",
            "api_token",
        ),
        (
            'update or delete on table "user" violates foreign key constraint '
            '"spl_owner_id_fkey" on table "spl"',
            "spl",
        ),
        ("FOREIGN KEY constraint failed", None),
        ("Lock wait timeout exceeded", None),
    ],
)
def test_referencing_table_reads_the_driver_text(text, expected):
    assert AdminService.referencing_table(_Refused(text)) == expected


def test_a_model_its_feature_keeps_for_itself_is_not_offered(monkeypatch):
    """Tokens, counters and caches were in the generic screens beside the
    content, one click from being edited by hand."""
    from types import SimpleNamespace

    from splent_io.splent_feature_admin import services

    class Post:
        pass

    class ApiToken:
        __admin_internal__ = True

    fake_db = SimpleNamespace(
        Model=SimpleNamespace(__subclasses__=lambda: [Post, ApiToken])
    )
    monkeypatch.setattr(services, "db", fake_db)

    assert services.AdminService.get_models() == {"Post": Post}
    assert services.AdminService.get_model("ApiToken") is None
