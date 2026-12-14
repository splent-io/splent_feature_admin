from flask import current_app, flash, render_template, redirect, url_for, request
from flask_babel import gettext as _
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from splent_framework.decorators.decorators import role_required

# Who may use what. The generic CRUD reaches every model in the product, so it
# is the most privileged screen there is: ADMIN_ROLES. The dashboard lands
# everyone whose work happens in the panel (PANEL_ROLES); staff get a pointer
# to the sections their own features hang off the sidebar. The sidebar link,
# the top bar and other features (through AdminService.can_open_panel) read
# the same names, so nobody is shown a door that answers 403.
from splent_framework.roles import ADMIN_ROLES, PANEL_ROLES

from splent_io.splent_feature_admin import admin_bp
from splent_io.splent_feature_admin.services import AdminService


def _has_role(*roles) -> bool:
    return getattr(current_user, "role", None) in roles


def _is_current_user(record) -> bool:
    """Whether ``record`` is the row the signed-in account lives in.

    Class and key rather than identity, so it holds whichever session
    loaded either of them.
    """
    user = current_user._get_current_object()
    return type(record) is type(user) and getattr(record, "id", None) == user.id


def _typed(form_data: dict, model: type) -> dict:
    """What was posted, ready to fill the form again after a refusal.

    A secret is the one thing not echoed back; the form asks for it anew.
    """
    secret = {c["name"] for c in AdminService.get_columns(model) if c["secret"]}
    return {key: value for key, value in form_data.items() if key not in secret}


def _explain(error: SQLAlchemyError, model: type) -> str:
    """The flash for a write the database refused, naming the column when
    the driver's message lets us."""
    reason, column = AdminService.explain_error(error, model)
    if reason == "duplicate" and column:
        return _(
            "There is already a record with that value in '%(column)s'.",
            column=column,
        )
    if reason == "missing" and column:
        return _("The field '%(column)s' cannot be empty.", column=column)
    if column:
        return _("The database rejected the value of '%(column)s'.", column=column)
    return _(
        "The database rejected these values. Check that required fields are "
        "filled in and that unique values are not already taken."
    )


def _refuse_self_lockout(record, model: type, form_data: dict) -> str | None:
    """Why the change would lock the current account out, if it would.

    The framework's gates read ``active`` on every request, so an
    administrator who switches their own row off is out the moment the page
    reloads, with nobody left to switch it back on. Only their own row is
    guarded; the accounts screen applies the same rule.
    """
    if _is_current_user(record) and AdminService.deactivates(model, form_data):
        return _("You cannot deactivate your own account.")
    return None


# ── Errors, inside the panel ─────────────────────────────────────────────
#
# A staff account that follows a link into the generic CRUD, or anyone who
# reaches an address under /admin that does not exist, used to get Werkzeug's
# bare page in English. The panel is where these people are, so the page says
# what happened in their language and keeps the sidebar with everything they
# can still do. Registered on the blueprint, so it only ever speaks for /admin.


@admin_bp.errorhandler(403)
@admin_bp.errorhandler(404)
def panel_error(error):
    if error.code == 403:
        title = _("Access denied")
        text = _("Your account cannot open this screen.")
    else:
        title = _("Page not found")
        text = _("There is nothing at this address.")
    # The way back is the dashboard for those who may use it, the site for
    # everyone else, so the page never offers a second closed door.
    dashboard_url = url_for("admin.dashboard") if _has_role(*PANEL_ROLES) else None
    return (
        render_template(
            "admin/error.html",
            code=error.code,
            title=title,
            text=text,
            dashboard_url=dashboard_url,
        ),
        error.code,
    )


@admin_bp.route("/admin", methods=["GET"])
@role_required(*PANEL_ROLES)
def dashboard():
    # The cards open the generic CRUD, which only administrators may use,
    # so nobody else gets a wall of doors they cannot open.
    is_admin = _has_role(*ADMIN_ROLES)
    model_stats = []
    if is_admin:
        models = AdminService.get_models()
        for name, cls in sorted(models.items()):
            model_stats.append(
                {
                    "name": name,
                    "count": AdminService.count_records(cls),
                    "columns": len(AdminService.get_columns(cls)),
                }
            )
    # Accounts have their own screen when the auth feature provides one:
    # the generic form cannot set a role, so it is the wrong door for them.
    users_url = (
        url_for("auth.admin_users")
        if "auth.admin_users" in current_app.view_functions
        else None
    )
    return render_template(
        "admin/dashboard.html",
        models=model_stats,
        users_url=users_url,
        is_admin=is_admin,
    )


@admin_bp.route("/admin/<model_name>", methods=["GET"])
@role_required(*ADMIN_ROLES)
def model_list(model_name):
    model = AdminService.get_model(model_name)
    if model is None:
        flash(_("Model '%(name)s' not found.", name=model_name), "danger")
        return redirect(url_for("admin.dashboard"))

    page = request.args.get("page", 1, type=int)
    pagination = AdminService.get_records(model, page=page)
    columns = AdminService.get_list_columns(model)

    return render_template(
        "admin/list.html",
        model_name=model_name,
        columns=columns,
        pagination=pagination,
        records=pagination.items,
        url_args=AdminService.url_args,
    )


@admin_bp.route("/admin/<model_name>/create", methods=["GET", "POST"])
@role_required(*ADMIN_ROLES)
def create(model_name):
    model = AdminService.get_model(model_name)
    if model is None:
        flash(_("Model '%(name)s' not found.", name=model_name), "danger")
        return redirect(url_for("admin.dashboard"))

    columns = AdminService.get_editable_columns(model)

    # What was typed comes back to the form when the database refuses the
    # row, so a duplicate or a blank required field costs one correction
    # rather than a retyped form.
    values = None
    if request.method == "POST":
        typed = request.form.to_dict()
        # An account's password follows auth's policy, as on its own screen.
        problem = AdminService.password_problem(model, typed)
        if problem:
            flash(problem, "danger")
            values = _typed(typed, model)
        else:
            try:
                AdminService.create_record(model, typed)
            except SQLAlchemyError as error:
                flash(_explain(error, model), "danger")
                values = _typed(typed, model)
            else:
                flash(_("%(name)s created successfully.", name=model_name), "success")
                return redirect(url_for("admin.model_list", model_name=model_name))

    return render_template(
        "admin/form.html",
        model_name=model_name,
        columns=columns,
        record=None,
        action="Create",
        values=values,
    )


@admin_bp.route("/admin/<model_name>/<int:id>", methods=["GET", "POST"])
@admin_bp.route("/admin/<model_name>/~<key>", methods=["GET", "POST"])
@role_required(*ADMIN_ROLES)
def edit(model_name, id=None, key=None):
    model = AdminService.get_model(model_name)
    if model is None:
        flash(_("Model '%(name)s' not found.", name=model_name), "danger")
        return redirect(url_for("admin.dashboard"))

    record = AdminService.get_record(model, id, key=key)
    if record is None:
        flash(
            _("%(name)s with id %(id)s not found.", name=model_name, id=id or key),
            "danger",
        )
        return redirect(url_for("admin.model_list", model_name=model_name))

    columns = AdminService.get_editable_columns(model, for_update=True)

    values = None
    if request.method == "POST":
        typed = request.form.to_dict()
        refusal = _refuse_self_lockout(record, model, typed)
        if refusal is None:
            try:
                AdminService.update_record(record, typed, model)
            except SQLAlchemyError as error:
                refusal = _explain(error, model)
            else:
                flash(_("%(name)s updated successfully.", name=model_name), "success")
                return redirect(url_for("admin.model_list", model_name=model_name))
        flash(refusal, "danger")
        values = _typed(typed, model)

    return render_template(
        "admin/form.html",
        model_name=model_name,
        columns=columns,
        record=record,
        action="Edit",
        values=values,
    )


@admin_bp.route("/admin/<model_name>/<int:id>/delete", methods=["GET", "POST"])
@admin_bp.route("/admin/<model_name>/~<key>/delete", methods=["GET", "POST"])
@role_required(*ADMIN_ROLES)
def delete(model_name, id=None, key=None):
    model = AdminService.get_model(model_name)
    if model is None:
        flash(_("Model '%(name)s' not found.", name=model_name), "danger")
        return redirect(url_for("admin.dashboard"))

    record = AdminService.get_record(model, id, key=key)
    if record is None:
        flash(
            _("%(name)s with id %(id)s not found.", name=model_name, id=id or key),
            "danger",
        )
        return redirect(url_for("admin.model_list", model_name=model_name))

    # Deleting the row one is signed in as ends the session with nobody left
    # to sign in, so the confirmation is not even offered.
    if _is_current_user(record):
        flash(_("You cannot delete your own account."), "danger")
        return redirect(url_for("admin.model_list", model_name=model_name))

    if request.method == "POST":
        try:
            AdminService.delete_record(record)
        except SQLAlchemyError as error:
            # Features clear what they keep for a record they own as it goes
            # (auth's user-deleting signal, for accounts). What is left is
            # named when the database says which rows are in the way.
            # A record that can be switched off (an account) is pointed at
            # that, which keeps the rows that depend on it readable.
            table = AdminService.referencing_table(error)
            if table and AdminService.can_deactivate(model):
                message = _(
                    "This record was not deleted because records in "
                    "%(table)s still belong to it. Deactivate it instead, or "
                    "remove those records first.",
                    table=table,
                )
            elif table:
                message = _(
                    "This record was not deleted because records in "
                    "%(table)s still point to it. Remove or change those "
                    "first.",
                    table=table,
                )
            elif AdminService.can_deactivate(model):
                message = _(
                    "The database refused to delete this record because other "
                    "records still belong to it. Deactivate it instead, or "
                    "remove those records first."
                )
            else:
                message = _(
                    "The database refused to delete this record. Other records "
                    "may still depend on it."
                )
            flash(message, "danger")
        else:
            flash(_("%(name)s deleted successfully.", name=model_name), "success")
        return redirect(url_for("admin.model_list", model_name=model_name))

    columns = AdminService.get_display_columns(model)

    return render_template(
        "admin/delete.html",
        model_name=model_name,
        columns=columns,
        record=record,
    )
