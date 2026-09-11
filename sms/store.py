"""
Local state: idempotency, message caps, opt-out list, escalation queue, digest rows.

GHL remains the source of truth for the conversation transcript. This DB exists
for the things GHL can't do for you: enforcing caps, proving you honored an
opt-out, and building the ranked call list.

SQLite is fine at this volume. Swap for Postgres when you outgrow one box.
"""

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from .schema import LeadTurn

DB = "land_sms.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
  contact_id TEXT PRIMARY KEY,
  opted_out INTEGER DEFAULT 0,
  ai_turns INTEGER DEFAULT 0,
  est_value REAL
);
CREATE TABLE IF NOT EXISTS sends (
  contact_id TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS seen (
  contact_id TEXT, body_hash TEXT, seen_at TEXT,
  PRIMARY KEY (contact_id, body_hash)
);
CREATE TABLE IF NOT EXISTS turns (
  contact_id TEXT, created_at TEXT, turn_json TEXT, priority INTEGER, telemetry TEXT
);
CREATE TABLE IF NOT EXISTS escalations (
  contact_id TEXT, created_at TEXT, reason TEXT, resolved INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS queued (
  contact_id TEXT, body TEXT, send_after TEXT, sent INTEGER DEFAULT 0
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: str = DB):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()

    def _ensure(self, contact_id: str) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO contacts (contact_id) VALUES (?)", (contact_id,)
        )

    def claim(self, contact_id: str, body: str) -> bool:
        """Idempotency: returns False if we've already processed this exact message."""
        h = str(hash(body))
        with _lock:
            try:
                self._db.execute(
                    "INSERT INTO seen (contact_id, body_hash, seen_at) VALUES (?,?,?)",
                    (contact_id, h, _now()),
                )
                self._ensure(contact_id)
                self._db.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    # ---- opt-out

    def mark_opted_out(self, contact_id: str) -> None:
        with _lock:
            self._ensure(contact_id)
            self._db.execute(
                "UPDATE contacts SET opted_out=1 WHERE contact_id=?", (contact_id,)
            )
            self._db.commit()

    def is_opted_out(self, contact_id: str) -> bool:
        row = self._db.execute(
            "SELECT opted_out FROM contacts WHERE contact_id=?", (contact_id,)
        ).fetchone()
        return bool(row and row[0])

    # ---- caps

    def msgs_last_24h(self, contact_id: str) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        row = self._db.execute(
            "SELECT COUNT(*) FROM sends WHERE contact_id=? AND sent_at > ?",
            (contact_id, cutoff),
        ).fetchone()
        return row[0] if row else 0

    def record_send(self, contact_id: str) -> None:
        with _lock:
            self._ensure(contact_id)
            self._db.execute(
                "INSERT INTO sends (contact_id, sent_at) VALUES (?,?)",
                (contact_id, _now()),
            )
            self._db.execute(
                "UPDATE contacts SET ai_turns = ai_turns + 1 WHERE contact_id=?",
                (contact_id,),
            )
            self._db.commit()

    def ai_turns(self, contact_id: str) -> int:
        row = self._db.execute(
            "SELECT ai_turns FROM contacts WHERE contact_id=?", (contact_id,)
        ).fetchone()
        return row[0] if row else 0

    # ---- valuation (wire PRYCD / Regrid / Duval parcel data here later)

    def est_value(self, contact_id: str) -> Optional[float]:
        row = self._db.execute(
            "SELECT est_value FROM contacts WHERE contact_id=?", (contact_id,)
        ).fetchone()
        return row[0] if row and row[0] else None

    def set_est_value(self, contact_id: str, value: float) -> None:
        with _lock:
            self._ensure(contact_id)
            self._db.execute(
                "UPDATE contacts SET est_value=? WHERE contact_id=?", (value, contact_id)
            )
            self._db.commit()

    # ---- turns, escalations, queue

    def save_turn(self, contact_id: str, turn: LeadTurn, priority: int, telemetry: dict) -> None:
        with _lock:
            self._db.execute(
                "INSERT INTO turns (contact_id, created_at, turn_json, priority, telemetry) VALUES (?,?,?,?,?)",
                (contact_id, _now(), turn.model_dump_json(), priority, json.dumps(telemetry)),
            )
            self._db.commit()

    def escalate(self, contact_id: str, reason: str) -> None:
        with _lock:
            self._ensure(contact_id)
            self._db.execute(
                "INSERT INTO escalations (contact_id, created_at, reason) VALUES (?,?,?)",
                (contact_id, _now(), reason),
            )
            self._db.commit()

    def queue_for_window(self, contact_id: str, body: str, send_after: datetime) -> None:
        with _lock:
            self._db.execute(
                "INSERT INTO queued (contact_id, body, send_after) VALUES (?,?,?)",
                (contact_id, body, send_after.isoformat()),
            )
            self._db.commit()

    def due_queued(self) -> list[tuple[int, str, str]]:
        now = datetime.now(timezone.utc).isoformat()
        return self._db.execute(
            "SELECT rowid, contact_id, body FROM queued WHERE sent=0 AND send_after <= ?",
            (now,),
        ).fetchall()

    def mark_queued_sent(self, rowid: int) -> None:
        with _lock:
            self._db.execute("UPDATE queued SET sent=1 WHERE rowid=?", (rowid,))
            self._db.commit()
