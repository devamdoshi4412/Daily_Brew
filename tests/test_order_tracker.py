import csv
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from order_tracker import app as tracker_app
from order_tracker import db as tracker_db
from order_tracker import generate_data as tracker_gen
from order_tracker import service as tracker_service


DATA_DIR = Path(__file__).resolve().parent.parent / "order_tracker" / "data"


def _extract_csrf(html_bytes: bytes) -> str:
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html_bytes)
    assert match is not None, "CSRF token hidden input not found in rendered HTML"
    return match.group(1).decode("utf-8")


def test_generated_csv_data_is_valid_and_preserves_samples():
    with (DATA_DIR / "orders.csv").open(encoding="utf-8", newline="") as f:
        orders = list(csv.DictReader(f))
    with (DATA_DIR / "tickets.csv").open(encoding="utf-8", newline="") as f:
        tickets = list(csv.DictReader(f))

    assert len(orders) == 1000
    assert len({o["order_id"] for o in orders}) == 1000
    assert {o["status"] for o in orders} <= {"packed", "shipped", "delivered", "returned"}
    assert all(float(o["total"]) > 0 for o in orders)
    assert all(o["customer_phone"] and o["created_at"] for o in orders)

    by_id = {o["order_id"]: o for o in orders}
    assert by_id["DB10231"]["customer_phone"] == "9876500011"
    assert by_id["DB10231"]["awb"] == "DL883201"
    assert by_id["DB10232"]["status"] == "delivered"
    assert by_id["DB10233"]["status"] == "packed"
    assert by_id["DB10234"]["status"] == "returned"

    assert len(tickets) == 80
    assert len({t["ticket_id"] for t in tickets}) == 80
    assert {t["status"] for t in tickets} <= {"open", "closed"}
    ticket_ids = {t["ticket_id"] for t in tickets}
    assert {"T501", "T502"} <= ticket_ids


def test_generator_customer_identity_consistency(tmp_path, monkeypatch):
    temp_data = tmp_path / "gen_data"
    monkeypatch.setattr(tracker_gen, "DATA", temp_data)
    num_orders, num_tickets = tracker_gen.generate()
    assert num_orders == 1000
    assert num_tickets == 80

    with (temp_data / "orders.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    names_by_phone: dict[str, set[str]] = {}
    for row in rows:
        names_by_phone.setdefault(row["customer_phone"], set()).add(row["customer_name"])

    assert all(len(names) == 1 for names in names_by_phone.values())
    assert names_by_phone["9876500011"] == {"Asha R"}
    assert names_by_phone["9876500022"] == {"Rohit K"}
    assert names_by_phone["9876500033"] == {"Meera S"}


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    temp_db = tmp_path / "test_orders.db"
    monkeypatch.setattr(tracker_db, "DB", temp_db)
    monkeypatch.setattr(tracker_app, "DB", temp_db)
    tracker_db.initialize()
    return temp_db


def test_search_by_phone_order_id_and_awb_and_invalid_queries(isolated_db):
    by_phone = tracker_service.search_orders("9876500011")
    assert len(by_phone) >= 2
    created_dates = [o["created_at"] for o in by_phone]
    assert created_dates == sorted(created_dates, reverse=True)

    assert tracker_service.search_orders("+91 9876500011") == by_phone
    assert tracker_service.search_orders("db10231")[0]["order_id"] == "DB10231"
    assert tracker_service.search_orders("dl883201")[0]["order_id"] == "DB10231"

    assert tracker_service.search_orders("") == []
    assert tracker_service.search_orders("   ") == []
    assert tracker_service.search_orders("DB999999") == []
    assert tracker_service.search_orders("' OR 1=1 --") == []
    assert tracker_service.search_orders("", status_filter="invalid_status") == []

    packed_only = tracker_service.search_orders("", status_filter="packed", limit=10)
    assert packed_only
    assert all(o["status"] == "packed" for o in packed_only)


def test_allowed_status_transitions_and_awb_requirement(isolated_db):
    # Shipping without an AWB must be rejected (DB10233 starts as packed with empty AWB)
    ok, msg = tracker_service.update_order_status("DB10233", "shipped", awb="")
    assert ok is False
    assert "awb" in msg.lower()
    assert tracker_service.get_order("DB10233")["status"] == "packed"

    # packed -> shipped with AWB succeeds and records timestamp + history
    ok, _ = tracker_service.update_order_status("DB10233", "shipped", awb="dl990011", courier="Delhivery")
    assert ok is True
    updated = tracker_service.get_order("DB10233")
    assert updated["status"] == "shipped"
    assert updated["awb"] == "DL990011"
    assert updated["courier"] == "Delhivery"
    assert updated["status_updated_at"]

    # shipped -> delivered succeeds
    ok, _ = tracker_service.update_order_status("DB10233", "delivered")
    assert ok is True
    assert tracker_service.get_order("DB10233")["status"] == "delivered"

    # shipped -> returned succeeds (DB10231 starts as shipped)
    ok, _ = tracker_service.update_order_status("DB10231", "returned")
    assert ok is True
    assert tracker_service.get_order("DB10231")["status"] == "returned"

    con = tracker_db.connect()
    try:
        hist = con.execute(
            "SELECT old_status, new_status FROM order_status_history WHERE order_id = 'DB10233' ORDER BY id ASC"
        ).fetchall()
        assert [(r["old_status"], r["new_status"]) for r in hist] == [
            ("packed", "shipped"),
            ("shipped", "delivered"),
        ]
    finally:
        con.close()


def test_rejected_status_transitions(isolated_db):
    # DB10233 is packed; cannot skip straight to delivered, returned, or same status
    for bad_target in ("delivered", "returned", "packed", "cancelled"):
        ok, msg = tracker_service.update_order_status("DB10233", bad_target)
        assert ok is False
        assert msg
        assert tracker_service.get_order("DB10233")["status"] == "packed"

    # DB10231 is shipped; cannot go back to packed or stay shipped
    for bad_target in ("packed", "shipped"):
        ok, _ = tracker_service.update_order_status("DB10231", bad_target)
        assert ok is False
        assert tracker_service.get_order("DB10231")["status"] == "shipped"

    # DB10232 is delivered (terminal); all transitions rejected
    for bad_target in ("packed", "shipped", "returned", "delivered"):
        ok, _ = tracker_service.update_order_status("DB10232", bad_target)
        assert ok is False
        assert tracker_service.get_order("DB10232")["status"] == "delivered"

    # DB10234 is returned (terminal); all transitions rejected
    for bad_target in ("packed", "shipped", "delivered", "returned"):
        ok, _ = tracker_service.update_order_status("DB10234", bad_target)
        assert ok is False
        assert tracker_service.get_order("DB10234")["status"] == "returned"

    # Unknown order rejected
    ok, msg = tracker_service.update_order_status("DB999999", "shipped", awb="DL123")
    assert ok is False
    assert "not found" in msg.lower()


def test_persistence_across_restart_without_overwriting_records(isolated_db):
    ok, _ = tracker_service.update_order_status("DB10233", "shipped", awb="DL777888")
    assert ok is True
    assert tracker_service.save_ticket_draft("T501", "Persisted draft before restart.") is True

    # Simulate application restart calling initialize()
    tracker_db.initialize()

    order = tracker_service.get_order("DB10233")
    assert order["status"] == "shipped"
    assert order["awb"] == "DL777888"
    assert tracker_service.get_ticket_drafts()["T501"] == "Persisted draft before restart."


def test_database_recovery_from_incomplete_and_legacy_schema(tmp_path, monkeypatch):
    # Case 1: 0-byte incomplete DB file recovers cleanly via Flask before_request
    empty_db = tmp_path / "empty.db"
    empty_db.write_bytes(b"")
    monkeypatch.setattr(tracker_db, "DB", empty_db)
    monkeypatch.setattr(tracker_app, "DB", empty_db)
    assert tracker_db.schema_ready() is False

    tracker_app.app.config["TESTING"] = True
    client = tracker_app.app.test_client()
    res = client.get("/")
    assert res.status_code == 200
    assert tracker_db.schema_ready() is True

    # Case 2: Legacy schema missing status_updated_at & FK on ticket_drafts preserves drafts on migration
    legacy_db = tmp_path / "legacy.db"
    con = sqlite3.connect(legacy_db)
    con.executescript(
        """
        CREATE TABLE orders (
          order_id TEXT PRIMARY KEY, customer_phone TEXT NOT NULL, customer_name TEXT NOT NULL,
          created_at TEXT NOT NULL, status TEXT NOT NULL, courier TEXT, awb TEXT,
          pincode TEXT, items TEXT, total REAL
        );
        CREATE TABLE tickets (
          ticket_id TEXT PRIMARY KEY, customer_phone TEXT NOT NULL, created_at TEXT NOT NULL,
          channel TEXT, message TEXT, status TEXT NOT NULL
        );
        CREATE TABLE ticket_drafts (
          ticket_id TEXT PRIMARY KEY, reply_text TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO orders VALUES ('DB10231', '9876500011', 'Asha R', '2026-11-20T10:12:00', 'shipped', 'Delhivery', 'DL883201', '560034', 'Cold Brew 6-pack x1', 540);
        INSERT INTO tickets VALUES ('T501', '9876500011', '2026-11-26T11:00:00', 'whatsapp', 'where is my order??', 'open');
        INSERT INTO ticket_drafts VALUES ('T501', 'Legacy saved draft', '2026-12-11T10:00:00');
        """
    )
    con.commit()
    con.close()

    monkeypatch.setattr(tracker_db, "DB", legacy_db)
    monkeypatch.setattr(tracker_app, "DB", legacy_db)
    assert tracker_db.schema_ready() is False
    tracker_db.initialize()
    assert tracker_db.schema_ready() is True
    assert tracker_service.get_ticket_drafts()["T501"] == "Legacy saved draft"
    assert tracker_service.get_order("DB10231")["status"] == "shipped"


def test_suggested_reply_templates():
    assert "packed" in tracker_service.suggested_reply(
        {"order_id": "DB1", "customer_name": "Asha", "status": "packed"}
    ).lower()
    assert "dl123" in tracker_service.suggested_reply(
        {"order_id": "DB1", "customer_name": "Asha", "status": "shipped", "courier": "Delhivery", "awb": "DL123"}
    ).lower()
    assert "delivered" in tracker_service.suggested_reply(
        {"order_id": "DB1", "customer_name": "Asha", "status": "delivered"}
    ).lower()
    returned = tracker_service.suggested_reply(
        {"order_id": "DB1", "customer_name": "Asha", "status": "returned"}
    ).lower()
    assert "won't assume a refund" in returned
    assert "couldn't locate" in tracker_service.suggested_reply(None).lower()


def test_dashboard_stats_and_flags(isolated_db):
    stats = tracker_service.dashboard_stats(reference_time=datetime(2026, 12, 11, 9, 0))
    assert stats["total_orders"] == 1000
    assert stats["packed"] + stats["shipped"] + stats["delivered"] + stats["returned"] == 1000
    assert stats["delayed"] > 0
    assert stats["open_tickets"] > 0

    flagged = tracker_service.flags(reference_time=datetime(2026, 12, 11, 9, 0))
    delayed_ids = {o["order_id"] for o in flagged["delayed"]}
    assert "DB10231" in delayed_ids
    assert "DB10232" not in delayed_ids
    assert "DB10233" not in delayed_ids
    assert len(delayed_ids) == stats["delayed"]
    assert flagged["multiple_tickets"]
    assert all(row["open_count"] > 1 for row in flagged["multiple_tickets"])


def test_csrf_protection_and_flask_dashboard_workflows(isolated_db):
    tracker_app.app.config["TESTING"] = True
    client = tracker_app.app.test_client()

    home = client.get("/")
    assert home.status_code == 200
    assert b"Total orders" in home.data
    assert b"Delayed shipments" in home.data
    assert b"Multiple open tickets" in home.data
    csrf = _extract_csrf(home.data)

    # POST without CSRF token must be rejected with 400
    no_csrf_reply = client.post("/reply", data={"ticket_id": "T501", "reply": "Hi"})
    assert no_csrf_reply.status_code == 400
    no_csrf_status = client.post("/orders/DB10233/status", data={"new_status": "shipped", "awb": "DL111"})
    assert no_csrf_status.status_code == 400

    # Invalid CSRF token rejected
    bad_csrf = client.post(
        "/reply",
        data={"csrf_token": "wrong-token", "ticket_id": "T501", "reply": "Hi"},
    )
    assert bad_csrf.status_code == 400

    # Search hit displays full details including pincode
    search_hit = client.get("/?q=DB10231")
    assert search_hit.status_code == 200
    assert b"DB10231" in search_hit.data
    assert b"DL883201" in search_hit.data
    assert b"560034" in search_hit.data

    # Search miss & unknown status filter
    search_miss = client.get("/?q=NO_SUCH_ORDER")
    assert search_miss.status_code == 200
    assert b"No matching order found." in search_miss.data

    # Blank reply rejected safely
    blank_post = client.post(
        "/reply",
        data={"csrf_token": csrf, "ticket_id": "T501", "reply": "   "},
        follow_redirects=True,
    )
    assert blank_post.status_code == 200
    assert b"non-empty reply" in blank_post.data

    # Valid reply persists and explicitly states not sent externally
    custom_text = "Hi Asha, checking with Delhivery on DB10231 today."
    saved = client.post(
        "/reply",
        data={"csrf_token": csrf, "ticket_id": "T501", "reply": custom_text, "q": "9876500011"},
        follow_redirects=True,
    )
    assert saved.status_code == 200
    assert b"not sent; no messaging integration is configured" in saved.data
    assert custom_text.encode("utf-8") in saved.data
    assert b"Draft saved" in saved.data
    assert b"DB10231" in saved.data

    # Valid status update via POST /orders/<id>/status
    ship_without_awb = client.post(
        "/orders/DB10233/status",
        data={"csrf_token": csrf, "new_status": "shipped", "awb": "", "q": "DB10233"},
        follow_redirects=True,
    )
    assert ship_without_awb.status_code == 200
    assert b"without an AWB tracking number" in ship_without_awb.data

    ship_ok = client.post(
        "/orders/DB10233/status",
        data={"csrf_token": csrf, "new_status": "shipped", "awb": "DL556677", "courier": "Delhivery", "q": "DB10233"},
        follow_redirects=True,
    )
    assert ship_ok.status_code == 200
    assert b"DL556677" in ship_ok.data
    assert tracker_service.get_order("DB10233")["status"] == "shipped"

    # 404 handler returns clean themed page
    missing_page = client.get("/does-not-exist")
    assert missing_page.status_code == 404
    assert b"Page Not Found" in missing_page.data
