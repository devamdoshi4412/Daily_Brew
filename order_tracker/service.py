from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Optional

from .db import connect

VALID_ORDER_STATUSES = ("packed", "shipped", "delivered", "returned")
ALLOWED_STATUS_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "packed": ("shipped",),
    "shipped": ("delivered", "returned"),
    "delivered": (),
    "returned": (),
}
VALID_TICKET_CHANNELS = ("whatsapp", "email", "web")


def _normalize_phone(query: str) -> str:
    digits = re.sub(r"\D", "", query)
    if len(digits) == 12 and digits.startswith("91"):
        return digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        return digits[1:]
    return digits or query


def search_orders(
    query: str,
    status_filter: Optional[str] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search orders by phone, order ID, or AWB, with optional status filtering, newest first."""
    q = query.strip()
    sf = (status_filter or "").strip().lower()
    if sf and sf not in VALID_ORDER_STATUSES:
        sf = ""

    if not q and not sf:
        return []

    con = connect()
    try:
        if q:
            phone_q = _normalize_phone(q)
            code_q = q.upper()
            if sf:
                rows = con.execute(
                    """
                    SELECT * FROM orders
                    WHERE (customer_phone = ? OR order_id = ? OR awb = ?)
                      AND status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (phone_q, code_q, code_q, sf, limit),
                ).fetchall()
            else:
                rows = con.execute(
                    """
                    SELECT * FROM orders
                    WHERE customer_phone = ? OR order_id = ? OR awb = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (phone_q, code_q, code_q, limit),
                ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT * FROM orders
                WHERE status = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (sf, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def get_order(order_id: str) -> Optional[dict[str, Any]]:
    """Fetch a single order by order_id."""
    oid = order_id.strip().upper()
    if not oid:
        return None
    con = connect()
    try:
        row = con.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def customer_orders(phone: str) -> list[dict[str, Any]]:
    """Return all orders for a customer phone number, sorted newest first."""
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM orders WHERE customer_phone = ? ORDER BY created_at DESC",
            (phone,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def latest_orders_for_phones(phones: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch the newest order for each phone number in a single indexed SQL query."""
    unique_phones = sorted({p.strip() for p in phones if p and p.strip()})
    if not unique_phones:
        return {}
    placeholders = ",".join("?" for _ in unique_phones)
    con = connect()
    try:
        rows = con.execute(
            f"""
            SELECT * FROM orders
            WHERE customer_phone IN ({placeholders})
            ORDER BY created_at DESC
            """,
            unique_phones,
        ).fetchall()
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            phone = row["customer_phone"]
            if phone not in latest:
                latest[phone] = dict(row)
        return latest
    finally:
        con.close()


def update_order_status(
    order_id: str,
    new_status: str,
    awb: Optional[str] = None,
    courier: Optional[str] = None,
) -> tuple[bool, str]:
    """Validate and persist an order status transition in SQLite."""
    oid = order_id.strip().upper()
    target = new_status.strip().lower()
    if not oid:
        return False, "Order ID is required."
    if target not in VALID_ORDER_STATUSES:
        return (
            False,
            f"Invalid order status '{new_status}'. Allowed values: {', '.join(VALID_ORDER_STATUSES)}.",
        )

    con = connect()
    try:
        row = con.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return False, f"Order {oid} was not found."

        current = (row["status"] or "").strip().lower()
        allowed = ALLOWED_STATUS_TRANSITIONS.get(current, ())
        if target == current:
            return False, f"Order {oid} is already '{current}'."
        if target not in allowed:
            allowed_desc = ", ".join(allowed) if allowed else "none (terminal status)"
            return (
                False,
                f"Invalid status transition for {oid}: cannot move from '{current}' to '{target}'. "
                f"Allowed next status(es): {allowed_desc}.",
            )

        final_awb = (row["awb"] or "").strip()
        final_courier = (row["courier"] or "").strip()
        if target == "shipped":
            candidate_awb = (awb or "").strip().upper()
            final_awb = candidate_awb or final_awb.upper()
            if not final_awb:
                return (
                    False,
                    f"Cannot mark order {oid} as shipped without an AWB tracking number.",
                )
            candidate_courier = (courier or "").strip()
            if candidate_courier:
                final_courier = candidate_courier

        now_iso = datetime.now().isoformat(timespec="seconds")
        con.execute(
            """
            UPDATE orders
            SET status = ?, awb = ?, courier = ?, status_updated_at = ?
            WHERE order_id = ?
            """,
            (target, final_awb, final_courier, now_iso, oid),
        )
        con.execute(
            """
            INSERT INTO order_status_history (order_id, old_status, new_status, awb, courier, changed_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (oid, current, target, final_awb, final_courier, now_iso),
        )
        con.commit()
        return True, f"Order {oid} updated from '{current}' to '{target}'."
    finally:
        con.close()


def suggested_reply(order: Optional[dict[str, Any]]) -> str:
    """Generate an editable draft reply based on the customer's latest order status."""
    if not order:
        return "We couldn't locate a recent order. Please verify the order number and contact support."
    status = order["status"].lower()
    templates = {
        "packed": (
            f"Hi {order['customer_name']}, your order {order['order_id']} has been packed "
            "and is being prepared for dispatch. We'll share tracking details once it ships."
        ),
        "shipped": (
            f"Hi {order['customer_name']}, your order {order['order_id']} has been shipped "
            f"via {order.get('courier') or 'our courier partner'}. "
            f"Tracking/AWB: {order.get('awb') or 'being updated'}."
        ),
        "delivered": (
            f"Hi {order['customer_name']}, our records show order {order['order_id']} as delivered. "
            "If you haven't received it, please let us know so our support team can investigate."
        ),
        "returned": (
            f"Hi {order['customer_name']}, order {order['order_id']} is marked as returned. "
            "Our support team will review the return and contact you about the next steps. "
            "We won't assume a refund has been issued."
        ),
    }
    return templates.get(status, "Hi, our team is checking your order and will update you shortly.")


def open_tickets(
    phone: Optional[str] = None,
    channel: Optional[str] = None,
    multiple_only: bool = False,
) -> list[dict[str, Any]]:
    """Return open support tickets, optionally filtered by phone, channel, or multi-ticket customers."""
    ch = (channel or "").strip().lower()
    if ch and ch not in VALID_TICKET_CHANNELS:
        ch = ""

    clauses = ["status = 'open'"]
    params: list[Any] = []
    if phone:
        clauses.append("customer_phone = ?")
        params.append(phone.strip())
    if ch:
        clauses.append("LOWER(channel) = ?")
        params.append(ch)
    if multiple_only:
        clauses.append(
            "customer_phone IN (SELECT customer_phone FROM tickets WHERE status = 'open' GROUP BY customer_phone HAVING COUNT(*) > 1)"
        )

    where_sql = " AND ".join(clauses)
    con = connect()
    try:
        rows = con.execute(
            f"SELECT * FROM tickets WHERE {where_sql} ORDER BY created_at DESC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def get_ticket_drafts() -> dict[str, str]:
    """Return saved edited reply drafts keyed by ticket_id."""
    con = connect()
    try:
        rows = con.execute("SELECT ticket_id, reply_text FROM ticket_drafts").fetchall()
        return {r["ticket_id"]: r["reply_text"] for r in rows}
    finally:
        con.close()


def save_ticket_draft(ticket_id: str, reply_text: str) -> bool:
    """Save an edited draft reply for an existing ticket without sending any external message."""
    tid = ticket_id.strip()
    text = reply_text.strip()
    if not tid or not text:
        return False
    con = connect()
    try:
        exists = con.execute("SELECT 1 FROM tickets WHERE ticket_id = ?", (tid,)).fetchone()
        if not exists:
            return False
        now_iso = datetime.now().isoformat(timespec="seconds")
        con.execute(
            """
            INSERT INTO ticket_drafts (ticket_id, reply_text, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(ticket_id) DO UPDATE SET
              reply_text = excluded.reply_text,
              updated_at = excluded.updated_at
            """,
            (tid, text, now_iso),
        )
        con.commit()
        return True
    finally:
        con.close()


def dashboard_stats(reference_time: Optional[datetime] = None) -> dict[str, int]:
    """Return summary counts for orders by status, delayed shipments, and open support tickets."""
    con = connect()
    try:
        counts = {status: 0 for status in VALID_ORDER_STATUSES}
        for row in con.execute(
            "SELECT LOWER(status) AS st, COUNT(*) AS cnt FROM orders GROUP BY LOWER(status)"
        ).fetchall():
            if row["st"] in counts:
                counts[row["st"]] = int(row["cnt"])
        total_orders = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        ref = reference_time or datetime.now()
        cutoff = (ref - timedelta(days=7)).isoformat(timespec="minutes")
        delayed_count = con.execute(
            "SELECT COUNT(*) FROM orders WHERE status = 'shipped' AND created_at < ?",
            (cutoff,),
        ).fetchone()[0]
        open_ticket_count = con.execute(
            "SELECT COUNT(*) FROM tickets WHERE status = 'open'"
        ).fetchone()[0]
        return {
            "total_orders": int(total_orders),
            "packed": counts["packed"],
            "shipped": counts["shipped"],
            "delivered": counts["delivered"],
            "returned": counts["returned"],
            "delayed": int(delayed_count),
            "open_tickets": int(open_ticket_count),
        }
    finally:
        con.close()


def flags(reference_time: Optional[datetime] = None) -> dict[str, list[dict[str, Any]]]:
    """Return delayed shipments (>7 days old and still shipped) and customers with >1 open ticket."""
    con = connect()
    try:
        ref = reference_time or datetime.now()
        cutoff = (ref - timedelta(days=7)).isoformat(timespec="minutes")
        delayed = con.execute(
            """
            SELECT * FROM orders
            WHERE status = 'shipped' AND created_at < ?
            ORDER BY created_at ASC
            """,
            (cutoff,),
        ).fetchall()
        multiple = con.execute(
            """
            SELECT customer_phone, COUNT(*) AS open_count
            FROM tickets
            WHERE status = 'open'
            GROUP BY customer_phone
            HAVING COUNT(*) > 1
            ORDER BY open_count DESC, customer_phone ASC
            """
        ).fetchall()
        return {
            "delayed": [dict(r) for r in delayed],
            "multiple_tickets": [dict(r) for r in multiple],
        }
    finally:
        con.close()
