from __future__ import annotations

import argparse
import csv
import sqlite3
from pathlib import Path
from typing import Optional

DB = Path(__file__).resolve().parent / "data" / "orders.db"
DATA = Path(__file__).resolve().parent / "data"
REQUIRED_TABLES = frozenset({"orders", "tickets", "ticket_drafts", "order_status_history"})


def connect() -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and foreign-key enforcement."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON;")
    return con


def backup_database(backup_path: Optional[Path] = None) -> Path:
    """Create a consistent SQLite backup of the active database file."""
    target = backup_path or (DB.parent / "orders.backup.db")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not DB.exists():
        raise FileNotFoundError(f"Database file not found: {DB}")
    src = sqlite3.connect(DB)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def schema_ready() -> bool:
    """Return True when the database exists and all required tables, columns, and FKs are present."""
    if not DB.exists() or DB.stat().st_size == 0:
        return False
    con = connect()
    try:
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not REQUIRED_TABLES.issubset(tables):
            return False
        order_cols = {r["name"] for r in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "status_updated_at" not in order_cols:
            return False
        draft_fks = con.execute("PRAGMA foreign_key_list(ticket_drafts)").fetchall()
        if not draft_fks:
            return False
        return True
    except sqlite3.DatabaseError:
        return False
    finally:
        con.close()


def ensure_schema() -> None:
    """Create missing tables/indexes and run non-destructive schema migrations."""
    con = connect()
    try:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
              order_id TEXT PRIMARY KEY,
              customer_phone TEXT NOT NULL,
              customer_name TEXT NOT NULL,
              created_at TEXT NOT NULL,
              status TEXT NOT NULL,
              courier TEXT,
              awb TEXT,
              pincode TEXT,
              items TEXT,
              total REAL,
              status_updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS tickets (
              ticket_id TEXT PRIMARY KEY,
              customer_phone TEXT NOT NULL,
              created_at TEXT NOT NULL,
              channel TEXT,
              message TEXT,
              status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ticket_drafts (
              ticket_id TEXT PRIMARY KEY,
              reply_text TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS order_status_history (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              order_id TEXT NOT NULL,
              old_status TEXT NOT NULL,
              new_status TEXT NOT NULL,
              awb TEXT,
              courier TEXT,
              changed_at TEXT NOT NULL,
              FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
            );
            """
        )

        order_cols = {r["name"] for r in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "status_updated_at" not in order_cols:
            con.execute("ALTER TABLE orders ADD COLUMN status_updated_at TEXT")

        # Migrate pre-existing ticket_drafts tables that lacked a foreign-key constraint.
        draft_fks = con.execute("PRAGMA foreign_key_list(ticket_drafts)").fetchall()
        if not draft_fks:
            con.execute("PRAGMA foreign_keys = OFF;")
            con.executescript(
                """
                CREATE TABLE ticket_drafts_migrated (
                  ticket_id TEXT PRIMARY KEY,
                  reply_text TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id) ON DELETE CASCADE
                );
                INSERT INTO ticket_drafts_migrated (ticket_id, reply_text, updated_at)
                SELECT d.ticket_id, d.reply_text, d.updated_at
                FROM ticket_drafts d
                INNER JOIN tickets t ON t.ticket_id = d.ticket_id;
                DROP TABLE ticket_drafts;
                ALTER TABLE ticket_drafts_migrated RENAME TO ticket_drafts;
                """
            )
            con.execute("PRAGMA foreign_keys = ON;")

        con.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders(customer_phone);
            CREATE INDEX IF NOT EXISTS idx_orders_awb ON orders(awb);
            CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_orders_status_created ON orders(status, created_at);
            CREATE INDEX IF NOT EXISTS idx_tickets_phone_status ON tickets(customer_phone, status);
            CREATE INDEX IF NOT EXISTS idx_tickets_status_created ON tickets(status, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_status_history_order ON order_status_history(order_id, changed_at DESC);
            """
        )
        con.commit()
    finally:
        con.close()


def import_fixtures(
    overwrite: bool = False, tables: tuple[str, ...] = ("orders", "tickets")
) -> None:
    """Load orders and/or tickets CSV fixtures into SQLite.

    When ``overwrite`` is False, existing rows are preserved via INSERT OR IGNORE.
    """
    verb = "INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE"
    con = connect()
    try:
        for table in tables:
            csv_path = DATA / f"{table}.csv"
            if not csv_path.exists():
                continue
            with csv_path.open(encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            if rows:
                cols = list(rows[0])
                placeholders = ",".join("?" for _ in cols)
                con.executemany(
                    f"{verb} INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
                    [[r[c] for c in cols] for r in rows],
                )
        con.commit()
    finally:
        con.close()


def seed_if_empty() -> None:
    """Seed orders or tickets from CSV fixtures only when the corresponding table is empty."""
    con = connect()
    try:
        empty_tables: list[str] = []
        for table in ("orders", "tickets"):
            count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if count == 0:
                empty_tables.append(table)
    finally:
        con.close()

    if empty_tables:
        import_fixtures(overwrite=False, tables=tuple(empty_tables))


def initialize(overwrite_fixtures: bool = False) -> None:
    """Ensure schema is up to date and seed empty tables without overwriting existing data."""
    ensure_schema()
    if overwrite_fixtures:
        import_fixtures(overwrite=True)
    else:
        seed_if_empty()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Initialize/migrate Daily Brew SQLite database.")
    parser.add_argument(
        "--reset-fixtures",
        action="store_true",
        help="Re-import orders.csv and tickets.csv using INSERT OR REPLACE (overwrites orders/tickets).",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Back up existing orders.db to orders.backup.db before migrating.",
    )
    args = parser.parse_args()
    if args.backup and DB.exists():
        bpath = backup_database()
        print(f"Database backup written: {bpath}")
    initialize(overwrite_fixtures=args.reset_fixtures)
    print(f"SQLite database ready: {DB}")
