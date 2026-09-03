from datetime import datetime

from sqlalchemy import inspect as sa_inspect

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

# Columns writable on create but not on update. The User constructor hashes
# a password it receives, but a plain setattr on an existing record would
# store it in clear and lock the account out of login.
_CREATE_ONLY_COLUMNS = {
    "User": {"password"},
}


def _model_name(model: type) -> str:
    return getattr(model, "__name__", "") or ""


def _protected_columns(model: type, for_update: bool = False) -> set[str]:
    protected = set(_PROTECTED_COLUMNS.get(_model_name(model), set()))
    if for_update:
        protected |= _CREATE_ONLY_COLUMNS.get(_model_name(model), set())
    return protected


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
                }
            )
        return cols

    @staticmethod
    def get_list_columns(model: type) -> list[dict]:
        """Return columns suitable for the list view (filtered and capped)."""
        cols = AdminService.get_columns(model)
        filtered = [
            c
            for c in cols
            if c["type"].upper().split("(")[0] not in _SKIP_TYPES_IN_LIST
        ]
        return filtered[:_MAX_LIST_COLUMNS]

    @staticmethod
    def get_editable_columns(model: type, for_update: bool = False) -> list[dict]:
        """Return columns that can be edited.

        Excludes primary keys and the security-relevant columns listed in
        _PROTECTED_COLUMNS. create_record and update_record filter against
        this same set, so a hand-crafted POST cannot reach them either.
        """
        protected = _protected_columns(model, for_update=for_update)
        return [
            c
            for c in AdminService.get_columns(model)
            if not c["primary_key"] and c["name"] not in protected
        ]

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
        """Create a new record from form data."""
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
        db.session.commit()
        return record

    @staticmethod
    def update_record(record, form_data: dict, model: type):
        """Update an existing record from form data."""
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

        db.session.commit()

    @staticmethod
    def delete_record(record):
        """Delete a record from the database."""
        db.session.delete(record)
        db.session.commit()
