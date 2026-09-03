import re
from datetime import datetime

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import SQLAlchemyError

from splent_framework.db import db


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
    "User": {"role"},
    "MediaItem": {"access", "owner_feature", "owner_ref", "filename", "url"},
}

# What a database says when it refuses a row, in the dialects a product may
# run on. The reason only survives in the driver's own text once SQLAlchemy
# has wrapped it, so it is read from there, best effort.
_DUPLICATE_MARKERS = ("duplicate", "unique")
_MISSING_MARKERS = ("cannot be null", "not null", "null value")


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

    # ── Model discovery ──────────────────────────────────────────────────

    @staticmethod
    def get_models() -> dict[str, type]:
        """Return all registered SQLAlchemy model classes keyed by name."""
        return {cls.__name__: cls for cls in db.Model.__subclasses__()}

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
    def deactivates(model: type, form_data: dict) -> bool:
        """Whether writing ``form_data`` would switch the record's ``active``
        column off. The framework's gates read that column on every request,
        so the route refuses it for the account doing the editing. An absent
        checkbox counts as off, exactly as update_record treats it."""
        for col in AdminService.get_editable_columns(model, for_update=True):
            if col["name"] == "active" and _is_boolean(col["type"]):
                return not _coerce_value(form_data.get("active", ""), col["type"])
        return False

    # ── CRUD operations ──────────────────────────────────────────────────

    @staticmethod
    def get_record(model: type, record_id: int):
        """Fetch a single record by primary key."""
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
