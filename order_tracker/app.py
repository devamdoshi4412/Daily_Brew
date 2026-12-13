from __future__ import annotations

import hmac
import os
import secrets
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.wrappers import Response

from .db import DB, initialize, schema_ready
from .service import (
    ALLOWED_STATUS_TRANSITIONS,
    VALID_ORDER_STATUSES,
    VALID_TICKET_CHANNELS,
    dashboard_stats,
    flags,
    get_ticket_drafts,
    latest_orders_for_phones,
    open_tickets,
    save_ticket_draft,
    search_orders,
    suggested_reply,
    update_order_status,
)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.getenv("FLASK_SECRET_KEY", "local-development-only-change-before-deployment")


def get_csrf_token() -> str:
    """Return the per-session CSRF token, creating one if absent."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.context_processor
def inject_template_globals() -> dict[str, object]:
    """Expose CSRF token and status constants to Jinja templates."""
    return {
        "csrf_token": get_csrf_token(),
        "valid_statuses": VALID_ORDER_STATUSES,
        "valid_channels": VALID_TICKET_CHANNELS,
        "allowed_transitions": ALLOWED_STATUS_TRANSITIONS,
    }


@app.before_request
def before_request_checks() -> None:
    """Ensure SQLite schema/fixtures are ready and validate CSRF tokens on POST."""
    if not schema_ready():
        initialize()
    if request.method == "POST":
        expected = session.get("_csrf_token", "")
        submitted = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
        if not expected or not hmac.compare_digest(expected, submitted):
            abort(400, description="Invalid or missing CSRF token. Please reload the page and try again.")


def _redirect_with_filters() -> Response:
    params: dict[str, str] = {}
    for key in ("q", "status", "channel", "multiple_only"):
        val = (request.form.get(key) or request.args.get(key) or "").strip()
        if val:
            params[key] = val
    return redirect(url_for("dashboard", **params))


@app.get("/")
def dashboard() -> str:
    """Render the Daily Brew internal support desk dashboard."""
    q = request.args.get("q", "").strip()
    raw_status = request.args.get("status", "").strip().lower()
    status_filter = raw_status if raw_status in VALID_ORDER_STATUSES else ""
    if raw_status and not status_filter:
        flash(f"Ignored unknown order status filter '{raw_status}'.", "error")

    raw_channel = request.args.get("channel", "").strip().lower()
    channel_filter = raw_channel if raw_channel in VALID_TICKET_CHANNELS else ""
    multiple_only = request.args.get("multiple_only", "") == "1"

    stats = dashboard_stats()
    orders = search_orders(q, status_filter=status_filter or None)
    tickets = open_tickets(channel=channel_filter or None, multiple_only=multiple_only)
    latest_by_phone = latest_orders_for_phones([t["customer_phone"] for t in tickets])
    drafts = get_ticket_drafts()
    flagged = flags()

    suggestions = []
    for ticket in tickets:
        latest = latest_by_phone.get(ticket["customer_phone"])
        tid = ticket["ticket_id"]
        saved_draft = drafts.get(tid)
        suggestions.append(
            {
                "ticket": ticket,
                "order": latest,
                "reply": saved_draft if saved_draft is not None else suggested_reply(latest),
                "has_draft": saved_draft is not None,
            }
        )
    return render_template(
        "index.html",
        q=q,
        status_filter=status_filter,
        channel_filter=channel_filter,
        multiple_only=multiple_only,
        stats=stats,
        orders=orders,
        suggestions=suggestions,
        delayed=flagged["delayed"],
        multiple=flagged["multiple_tickets"],
    )


@app.post("/orders/<order_id>/status")
def change_order_status(order_id: str) -> Response:
    """Validate and persist an order status transition."""
    new_status = request.form.get("new_status", "")
    awb = request.form.get("awb", "")
    courier = request.form.get("courier", "")
    ok, msg = update_order_status(order_id, new_status, awb=awb, courier=courier)
    flash(msg, "success" if ok else "error")
    return _redirect_with_filters()


@app.post("/reply")
def save_reply() -> Response:
    """Persist an edited draft reply locally without claiming any external message was sent."""
    reply = request.form.get("reply", "").strip()
    ticket_id = request.form.get("ticket_id", "").strip()
    if not ticket_id or not reply:
        flash("Please enter a non-empty reply before saving.", "error")
    elif save_ticket_draft(ticket_id, reply):
        flash(
            f"Edited reply draft saved for {ticket_id} "
            "(not sent; no messaging integration is configured).",
            "success",
        )
    else:
        flash(f"Could not save draft: ticket {ticket_id or '(missing)'} was not found.", "error")
    return _redirect_with_filters()


@app.errorhandler(400)
def bad_request_error(exc: HTTPException) -> tuple[str, int]:
    """Render a clean 400 error page."""
    return (
        render_template(
            "error.html",
            code=400,
            title="Bad Request",
            message=exc.description or "The request could not be processed.",
        ),
        400,
    )


@app.errorhandler(404)
def not_found_error(_exc: HTTPException) -> tuple[str, int]:
    """Render a clean 404 error page."""
    return (
        render_template(
            "error.html",
            code=404,
            title="Page Not Found",
            message="The requested support desk page or endpoint does not exist.",
        ),
        404,
    )


@app.errorhandler(500)
def internal_error(_exc: Exception) -> tuple[str, int]:
    """Render a clean 500 error page without exposing internal stack traces."""
    return (
        render_template(
            "error.html",
            code=500,
            title="Internal Server Error",
            message="An unexpected error occurred while processing your request. Please try again.",
        ),
        500,
    )


if __name__ == "__main__":
    initialize()
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=os.getenv("FLASK_DEBUG", "").lower() in ("1", "true"),
    )
