"""Small CSRF protection for the HTML forms.

ColdSpot has no login, so without a token any web page the user happens to
visit could send a hidden form to ``http://127.0.0.1:5000`` and, for example,
delete a survey.  A CSRF token prevents that: every form carries a secret
value that is stored in the browser's session, and a POST is only accepted
when both match.
"""

from __future__ import annotations

import hmac
import secrets

from flask import abort, request, session

SESSION_KEY = "csrf_token"
FORM_FIELD = "csrf_token"
HEADER_NAME = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def get_csrf_token() -> str:
    """Return the session's token, creating one the first time it is needed."""
    token = session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[SESSION_KEY] = token
    return token


def protect_against_csrf() -> None:
    """``before_request`` hook: reject state-changing requests without a token."""
    if request.method in SAFE_METHODS:
        return

    expected = session.get(SESSION_KEY)
    supplied = request.form.get(FORM_FIELD) or request.headers.get(HEADER_NAME)
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        abort(
            400,
            description=(
                "This form was not submitted from ColdSpot, or it has expired. "
                "Reload the page and try again."
            ),
        )
