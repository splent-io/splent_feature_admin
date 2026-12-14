import base64
import json
import re
from datetime import datetime

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import SQLAlchemyError

from splent_framework.db import db
from splent_framework.roles import PANEL_ROLES


# Column types to skip in list views (too verbose for table display)
_SKIP_TYPES_IN_LIST = {"TEXT", "BLOB", "JSON", "LONGTEXT", "MEDIUMTEXT"}

# Maximum columns shown in the list view
_MAX_LIST_COLUMNS = 7

# Columns this generic CRUD must never write, keyed by model name. They
# decide who may read what, so editing them here would route around the very
# gates that protect them: role grants privileges (use "splent feature:auth
# set-role"), and media's access/owner_feature/owner_ref/filename/url pick
# which resolver judges a protected file and which bytes get sent.
_PROTECTED_COLUMNS = {
    # email_canonical is computed from email and session_version is raised
    # by the account's own changes (auth 1.22 and later); neither is a
    # value a person types. Nor, from auth 1.23, where the account came
    # from, what proved its address, or whether its password is one
    # somebody knows, which setting a password decides: an unticked box
    # would otherwise lock the last provider of an account in place.
    "User": {
        "role",
        "email_canonical",
        "session_version",
        "account_origin",
        "email_verified_via",
        "has_usable_password",
    },
    "MediaItem": {"access", "owner_feature", "owner_ref", "filename", "url"},
}

# What a database says when it refuses a row, in the dialects a product may
# run on. The reason only survives in the driver's own text once SQLAlchemy
# has wrapped it, so it is read from there, best effort.
_DUPLICATE_MARKERS = ("duplicate", "unique")
_MISSING_MARKERS = ("cannot be null", "not null", "null value")

# The table whose rows still point at a row the database refused to delete.
# MySQL and MariaDB name it inside "constraint fails (...)", PostgreSQL after
# "on table" or "referenced from table". SQLite names nothing.
_REFERENCING_TABLE = (
    re.compile(r"foreign key constraint fails \(`?(?:[^`.]+`?\.`?)?([^`,\s]+)`?"),
    re.compile(r'referenced from table "([^"]+)"'),
    re.compile(r'foreign key constraint "[^"]+" on table "([^"]+)"'),
)


def _model_name(model: type) -> str:
    return getattr(model, "__name__", "") or ""


def _protected_columns(model: type) -> set[str]:
    return set(_PROTECTED_COLUMNS.get(_model_name(model), set()))


def _is_secret(name: str) -> bool:
    """Whether a column holds a credential: "password", or anything ending
    in "_hash". Whatever the model, its value is never shown, not in a list,
    a form or a confirmation. It is written on create only, where the model's
    constructor gets to hash it; a plain setattr on an existing record would
    store the typed text in clear and lock the account out of login."""
    lowered = name.lower()
    return lowered == "password" or lowered.endswith("_hash")


def _is_boolean(col_type: str) -> bool:
    t = col_type.upper()
    return "BOOL" in t or t.startswith("TINYINT")


def _is_timestamp(col_type: str) -> bool:
    t = col_type.upper()
    return t.startswith("DATETIME") or t.startswith("TIMESTAMP")


def _scalar_default(col):
    """The value a column takes when the form leaves it blank, if it is a
    plain value. A callable default (a timestamp) is left to the database
    layer, which is the whole point of not sending anything for it."""
    default = col.default
    if default is None or getattr(default, "is_callable", False):
        return None
    return getattr(default, "arg", None)


def _coerce_value(value: str, col_type: str):
    """Coerce a form string value to the appropriate Python type."""
    t = col_type.upper()
    if _is_boolean(t):
        return value in ("1", "true", "True", "on", "yes")
    if "DATE" in t or "TIME" in t:
        # The form sends what a datetime-local input produces, which the
        # database driver does not read as a date. Anything else is passed
        # through so the database says what is wrong with it.
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return value
    if "INT" in t:
        try:
            return int(value)
        except (ValueError, TypeError):
            return value
    if "FLOAT" in t or "DOUBLE" in t or "DECIMAL" in t or "NUMERIC" in t:
        try:
            return float(value)
        except (ValueError, TypeError):
            return value
    return value


def _commit():
    """Commit, or roll back and re-raise so the caller can say why.

    A refused flush leaves the session unusable until it is rolled back, and
    the caller still has a page to render with that same session.
    """
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise


class AdminService:
    """Service for auto-generated CRUD operations on all registered models."""

    # ── Access ───────────────────────────────────────────────────────────

    @staticmethod
    def can_open_panel(account) -> bool:
        """Whether ``account`` may open the dashboard.

        Other features ask this (through the service locator) before they
        point anyone at the panel, so the answer lives with the gate. It is
        the dashboard's role_required: signed in, active and a panel role.
        """
        return bool(
            getattr(account, "is_authenticated", False)
            and getattr(account, "active", False)
            and getattr(account, "role", None) in PANEL_ROLES
        )

    # ── Model discovery ──────────────────────────────────────────────────

    @staticmethod
    def get_models() -> dict[str, type]:
        """The models the generic screens offer, keyed by name: every one
        but those their feature keeps for itself (tokens, counters, caches,
        uploads in progress, rows another screen manages), which set
        ``__admin_internal__`` (splent_framework.admin.INTERNAL)."""
        return {
            cls.__name__: cls
            for cls in db.Model.__subclasses__()
            if not getattr(cls, "__admin_internal__", False)
        }

    @staticmethod
    def get_model(name: str) -> type | None:
        """Return a single model class by name, or None."""
        models = AdminService.get_models()
        return models.get(name)

    # ── Column introspection ─────────────────────────────────────────────

    @staticmethod
    def get_columns(model: type) -> list[dict]:
        """Return column metadata for a model via SQLAlchemy inspect."""
        mapper = sa_inspect(model)
        cols = []
        for col in mapper.columns:
            fk = None
            if col.foreign_keys:
                fk = str(list(col.foreign_keys)[0].target_fullname)
            # A column with a default (created_at, active, role) is filled in
            # by the model or the database when the form leaves it blank, so
            # the form must not insist on it and the writes below must not
            # send an empty string in its place.
            has_default = col.default is not None or col.server_default is not None
            cols.append(
                {
                    "name": col.name,
                    "type": str(col.type),
                    "primary_key": col.primary_key,
                    "nullable": col.nullable,
                    "foreign_key": fk,
                    "has_default": has_default,
                    "required": not col.nullable and not has_default,
                    "default_value": _scalar_default(col),
                    "secret": _is_secret(col.name),
                }
            )
        return cols

    @staticmethod
    def get_display_columns(model: type) -> list[dict]:
        """Return columns whose values may be shown: all but the secrets."""
        return [c for c in AdminService.get_columns(model) if not c["secret"]]

    @staticmethod
    def get_list_columns(model: type) -> list[dict]:
        """Return columns suitable for the list view (filtered and capped)."""
        cols = AdminService.get_display_columns(model)
        filtered = [
            c
            for c in cols
            if c["type"].upper().split("(")[0] not in _SKIP_TYPES_IN_LIST
        ]
        return filtered[:_MAX_LIST_COLUMNS]

    @staticmethod
    def get_editable_columns(model: type, for_update: bool = False) -> list[dict]:
        """Return columns that can be edited.

        Excludes primary keys, the security-relevant columns listed in
        _PROTECTED_COLUMNS and, on update, the secrets (see _is_secret).
        create_record and update_record filter against this same set, so a
        hand-crafted POST cannot reach them either.
        """
        protected = _protected_columns(model)
        return [
            c
            for c in AdminService.get_columns(model)
            if not c["primary_key"]
            and c["name"] not in protected
            and not (for_update and c["secret"])
        ]

    @staticmethod
    def explain_error(error: Exception, model: type) -> tuple[str | None, str | None]:
        """What went wrong in a refused write, as far as the driver says.

        Returns ``(reason, column)``. The reason is "duplicate" when a unique
        value is already taken, "missing" when a required column got no
        value, and None otherwise; the column is the one of ``model`` the
        message names, or None when it names none. Tokens are tried from the
        end because MySQL quotes the offending value before the key, and the
        value may happen to spell a column name. Best effort throughout, so
        the caller needs a message for the case where nothing is known.
        """
        text = str(getattr(error, "orig", None) or error)
        lowered = text.lower()
        reason = None
        if any(marker in lowered for marker in _DUPLICATE_MARKERS):
            reason = "duplicate"
        elif any(marker in lowered for marker in _MISSING_MARKERS):
            reason = "missing"

        names = {c["name"] for c in AdminService.get_columns(model)}
        column = None
        for token in reversed(re.findall(r"[\w.]+", text)):
            candidate = token.rsplit(".", 1)[-1]
            if candidate in names:
                column = candidate
                break
        return reason, column

    @staticmethod
    def referencing_table(error: Exception) -> str | None:
        """The table whose rows keep a refused delete from happening, when
        the driver's message names it. None otherwise."""
        text = str(getattr(error, "orig", None) or error)
        for pattern in _REFERENCING_TABLE:
            match = pattern.search(text)
            if match:
                return match.group(1)
        return None

    @staticmethod
    def _switch(model: type) -> dict | None:
        """The column that switches the model's records off, or None.

        An editable boolean ``active`` (on while ticked), or an editable
        timestamp ``disabled_at`` (off while it holds a date), which is what
        accounts have from auth 1.22, where active became two facts: the
        address confirmed and the account switched on.
        """
        for col in AdminService.get_editable_columns(model, for_update=True):
            if col["name"] == "active" and _is_boolean(col["type"]):
                return col
            if col["name"] == "disabled_at" and _is_timestamp(col["type"]):
                return col
        return None

    @staticmethod
    def deactivates(model: type, form_data: dict) -> bool:
        """Whether writing ``form_data`` would switch the record off. The
        framework's gates read that on every request, so the route refuses
        it for the account doing the editing. An absent checkbox counts as
        off, exactly as update_record treats it, and a date in disabled_at
        is off."""
        col = AdminService._switch(model)
        if col is None:
            return False
        if col["name"] == "active":
            return not _coerce_value(form_data.get("active", ""), col["type"])
        return bool(str(form_data.get("disabled_at") or "").strip())

    @staticmethod
    def can_deactivate(model: type) -> bool:
        """Whether the model's records can be switched off rather than
        deleted (an editable boolean ``active`` column, or a ``disabled_at``
        timestamp, as accounts have). A refused delete then points at that
        way out."""
        return AdminService._switch(model) is not None

    # ── CRUD operations ──────────────────────────────────────────────────

    # A record is named in its URL by its primary key. A model keyed by an
    # integer id keeps /admin/<Model>/<id>. One keyed otherwise, by another
    # column or by several (CachedModel by machine and model name, which has
    # a slash), goes as /admin/<Model>/~<key>, its values as URL-safe base64
    # JSON. The list used to link every row by record.id and answered 500
    # for those models as soon as they had a row.

    @staticmethod
    def url_args(record) -> dict:
        """The arguments url_for needs for a record's edit and delete pages."""
        values = sa_inspect(record).mapper.primary_key_from_instance(record)
        if len(values) == 1 and type(values[0]) is int:
            return {"id": values[0]}
        raw = json.dumps(
            [v.isoformat() if isinstance(v, datetime) else v for v in values]
        ).encode()
        return {"key": base64.urlsafe_b64encode(raw).decode().rstrip("=")}

    @staticmethod
    def parse_key(model: type, key: str):
        """The primary key a URL's ~<key> names, in the model's own types
        (a tuple when it has several columns); None when it names none."""
        try:
            raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
            values = json.loads(raw)
        except ValueError:
            return None
        columns = list(sa_inspect(model).primary_key)
        if not isinstance(values, list) or len(values) != len(columns):
            return None
        typed = []
        for column, value in zip(columns, values):
            try:
                kind = column.type.python_type
            except NotImplementedError:
                kind = None
            if kind is datetime and isinstance(value, str):
                try:
                    value = datetime.fromisoformat(value)
                except ValueError:
                    return None
            elif kind in (int, str, bool) and type(value) is not kind:
                return None
            typed.append(value)
        return typed[0] if len(typed) == 1 else tuple(typed)

    @staticmethod
    def get_record(model: type, record_id=None, key: str | None = None):
        """Fetch a single record by primary key: its value, or the ~<key>
        of its URL (url_args)."""
        if key is not None:
            record_id = AdminService.parse_key(model, key)
        if record_id is None:
            return None
        return db.session.get(model, record_id)

    @staticmethod
    def get_records(model: type, page: int = 1, per_page: int = 20):
        """Return a paginated query for the given model."""
        return model.query.paginate(page=page, per_page=per_page, error_out=False)

    @staticmethod
    def count_records(model: type) -> int:
        """Return the total number of records for a model."""
        return model.query.count()

    @staticmethod
    def password_problem(model: type, form_data: dict) -> str | None:
        """What auth's password policy says of the password typed for a new
        account, translated, or None when it is fine.

        The accounts screen and every form that sets a password follow the
        policy (auth's passwords.py), so an administrator who opens an
        account here gets the same answer as there. Only for auth's User,
        and only for a password typed: a blank one is refused by the
        database as any required column is. An auth older than its policy
        says nothing here.
        """
        if _model_name(model) != "User":
            return None
        password = form_data.get("password") or ""
        if not password:
            return None
        try:
            from splent_io.splent_feature_auth.passwords import password_problem
        except (ImportError, AttributeError):
            return None
        return password_problem(password)

    @staticmethod
    def create_record(model: type, form_data: dict):
        """Create a new record from form data.

        Raises SQLAlchemyError when the database refuses the row, with the
        session already rolled back.
        """
        columns = AdminService.get_columns(model)
        editable = {c["name"] for c in AdminService.get_editable_columns(model)}
        nullable = {c["name"] for c in columns if c["nullable"]}
        type_map = {c["name"]: c["type"] for c in columns}

        data = {}
        for key, value in form_data.items():
            if key not in editable:
                continue
            if value == "":
                # Blank means "whatever it would be": NULL when allowed, the
                # column's default otherwise. Sending "" to a DATETIME or an
                # INTEGER is what used to fail the whole insert.
                if key in nullable:
                    data[key] = None
                continue
            data[key] = _coerce_value(value, type_map.get(key, ""))

        # A browser sends nothing for an unticked checkbox, so its absence
        # is the answer. Only when the form was actually posted, which is
        # the case here.
        for col in columns:
            if (
                col["name"] in editable
                and _is_boolean(col["type"])
                and col["name"] not in form_data
            ):
                data[col["name"]] = False

        record = model(**data)
        db.session.add(record)
        _commit()
        return record

    @staticmethod
    def update_record(record, form_data: dict, model: type):
        """Update an existing record from form data.

        Raises SQLAlchemyError when the database refuses the change, with the
        session rolled back and the record expired to what is stored.
        """
        columns = AdminService.get_columns(model)
        editable = {
            c["name"] for c in AdminService.get_editable_columns(model, for_update=True)
        }
        nullable = {c["name"] for c in columns if c["nullable"]}
        type_map = {c["name"]: c["type"] for c in columns}

        for key, value in form_data.items():
            if key not in editable:
                continue
            if value == "":
                # Blank clears a nullable column and leaves any other alone,
                # so a required timestamp keeps what it had.
                if key in nullable:
                    setattr(record, key, None)
                continue
            setattr(record, key, _coerce_value(value, type_map.get(key, "")))

        # Unticking the switch is the only way to deactivate an account from
        # here, and an unticked checkbox is simply absent from the post.
        for col in columns:
            if (
                col["name"] in editable
                and _is_boolean(col["type"])
                and col["name"] not in form_data
            ):
                setattr(record, col["name"], False)

        _commit()

    @staticmethod
    def delete_record(record):
        """Delete a record from the database.

        Raises SQLAlchemyError when the database refuses, typically because
        other rows still point at this one, with the session rolled back.
        """
        db.session.delete(record)
        _commit()
