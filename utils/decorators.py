"""Authentication / authorisation decorators."""
from functools import wraps

from flask import abort, flash, g, jsonify, redirect, request, url_for


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapped


def role_required(*roles):
    """Allow only the listed roles; everybody else gets HTTP 403."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def api_role_required(*roles):
    """Same as role_required but answers with JSON (401/403) for API clients."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.get("user") is None:
                return jsonify(error="Authentication required."), 401
            if g.user["role"] not in roles:
                return jsonify(error="You do not have permission for this action."), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator
