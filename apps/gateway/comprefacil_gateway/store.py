"""Single-node durable gateway queue. No POS tables or commercial database access."""

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .security import GatewayCrypto


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS link_intents (
  code_hash TEXT PRIMARY KEY, business_id TEXT NOT NULL, user_id TEXT NOT NULL,
  phone_number_id TEXT NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
  phone_number_id TEXT NOT NULL, sender_hash TEXT NOT NULL, sender_cipher TEXT NOT NULL,
  business_id TEXT NOT NULL, user_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  linked_at REAL NOT NULL, PRIMARY KEY (phone_number_id, sender_hash)
);
CREATE TABLE IF NOT EXISTS inbound_events (event_id TEXT PRIMARY KEY, received_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS inbox (
  id TEXT PRIMARY KEY, business_id TEXT NOT NULL, user_id TEXT NOT NULL,
  phone_number_id TEXT NOT NULL, sender_hash TEXT NOT NULL, sender_cipher TEXT NOT NULL,
  question_cipher TEXT NOT NULL, state TEXT NOT NULL, received_at REAL NOT NULL,
  available_at REAL NOT NULL, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);
CREATE INDEX IF NOT EXISTS inbox_queue ON inbox(business_id, state, available_at);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, source_event_id TEXT NOT NULL UNIQUE, business_id TEXT NOT NULL,
  phone_number_id TEXT NOT NULL, recipient_cipher TEXT NOT NULL, body_cipher TEXT NOT NULL,
  state TEXT NOT NULL, created_at REAL NOT NULL, next_attempt_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, meta_message_id TEXT UNIQUE, last_error TEXT
);
CREATE INDEX IF NOT EXISTS outbox_queue ON outbox(state, next_attempt_at);
CREATE TABLE IF NOT EXISTS delivery_events (
  phone_number_id TEXT NOT NULL, meta_message_id TEXT NOT NULL,
  status TEXT NOT NULL, event_timestamp TEXT NOT NULL,
  error_code TEXT, PRIMARY KEY(phone_number_id, meta_message_id, status, event_timestamp)
);
CREATE TABLE IF NOT EXISTS connector_heartbeats (
  business_id TEXT PRIMARY KEY, last_seen REAL NOT NULL
);
"""


class GatewayStore:
    def __init__(self, path: str, crypto: GatewayCrypto):
        self.path = path
        self.crypto = crypto
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def create_intent(self, code: str, business_id: str, user_id: str,
                      phone_number_id: str, ttl_seconds: int = 600) -> None:
        with self._db() as db:
            db.execute("DELETE FROM link_intents WHERE expires_at <= ?", (time.time(),))
            db.execute("INSERT INTO link_intents VALUES (?,?,?,?,?)",
                (self.crypto.digest(code), business_id, user_id, phone_number_id,
                 time.time() + ttl_seconds))

    def consume_intent(self, code: str, phone_number_id: str, sender: str) -> bool:
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM link_intents WHERE code_hash=? AND phone_number_id=?"
                " AND expires_at>?", (self.crypto.digest(code), phone_number_id, now)).fetchone()
            if row is None:
                return False
            db.execute("DELETE FROM link_intents WHERE code_hash=?", (row["code_hash"],))
            db.execute("""INSERT INTO links VALUES (?,?,?,?,?,1,?)
                ON CONFLICT(phone_number_id,sender_hash) DO UPDATE SET
                sender_cipher=excluded.sender_cipher, business_id=excluded.business_id,
                user_id=excluded.user_id, active=1, linked_at=excluded.linked_at""",
                (phone_number_id, self.crypto.digest(sender), self.crypto.encrypt(sender),
                 row["business_id"], row["user_id"], now))
            return True

    def revoke(self, business_id: str, phone_number_id: str, sender: str) -> bool:
        sender_hash = self.crypto.digest(sender)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            updated = db.execute("UPDATE links SET active=0 WHERE business_id=? AND phone_number_id=?"
                " AND sender_hash=? AND active=1", (business_id, phone_number_id, sender_hash)).rowcount
            db.execute("UPDATE inbox SET state='revoked' WHERE business_id=? AND phone_number_id=?"
                " AND sender_hash=? AND state IN ('pending','leased')",
                (business_id, phone_number_id, sender_hash))
            db.execute("UPDATE outbox SET state='revoked' WHERE source_event_id IN"
                " (SELECT id FROM inbox WHERE business_id=? AND phone_number_id=? AND sender_hash=?)"
                " AND state='pending'", (business_id, phone_number_id, sender_hash))
            return bool(updated)

    def linked(self, phone_number_id: str, sender: str):
        with self._db() as db:
            row = db.execute("SELECT business_id,user_id FROM links WHERE phone_number_id=?"
                " AND sender_hash=? AND active=1", (phone_number_id, self.crypto.digest(sender))).fetchone()
            return dict(row) if row else None

    def accept_message(self, event_id: str, phone_number_id: str, sender: str,
                       text: str, message_timestamp: float | None = None) -> str:
        """Atomically deduplicate, link or queue a text message after signature verification."""
        now = time.time()
        message_at = min(now, message_timestamp) if message_timestamp is not None else now
        sender_hash = self.crypto.digest(sender)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("INSERT OR IGNORE INTO inbound_events VALUES (?,?)",
                              (event_id, now)).rowcount:
                return "duplicate"
            if text.upper().startswith("VINCULAR "):
                code = text.split(maxsplit=1)[1].strip()
                intent = db.execute("SELECT * FROM link_intents WHERE code_hash=?"
                    " AND phone_number_id=? AND expires_at>?",
                    (self.crypto.digest(code), phone_number_id, now)).fetchone()
                if intent is None:
                    return "invalid_link"
                db.execute("DELETE FROM link_intents WHERE code_hash=?", (intent["code_hash"],))
                db.execute("""INSERT INTO links VALUES (?,?,?,?,?,1,?)
                    ON CONFLICT(phone_number_id,sender_hash) DO UPDATE SET
                    sender_cipher=excluded.sender_cipher, business_id=excluded.business_id,
                    user_id=excluded.user_id, active=1, linked_at=excluded.linked_at""",
                    (phone_number_id, sender_hash, self.crypto.encrypt(sender),
                     intent["business_id"], intent["user_id"], now))
                self._insert_outbox(db, event_id, intent["business_id"], phone_number_id,
                                    sender, "Tu número quedó vinculado a Comprefácil AI.", now)
                return "linked"
            link = db.execute("SELECT business_id,user_id FROM links WHERE phone_number_id=?"
                " AND sender_hash=? AND active=1", (phone_number_id, sender_hash)).fetchone()
            if link is None:
                return "unlinked"
            db.execute("INSERT INTO inbox VALUES (?,?,?,?,?,?,?,?,?,?,NULL,0,NULL)",
                (event_id, link["business_id"], link["user_id"], phone_number_id,
                 sender_hash, self.crypto.encrypt(sender), self.crypto.encrypt(text),
                 "pending", message_at, now))
            return "queued"

    def _insert_outbox(self, db, event_id: str, business_id: str,
                       phone_number_id: str, recipient: str, body: str, now: float) -> None:
        db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,NULL)",
            ("reply:" + event_id, event_id, business_id, phone_number_id,
             self.crypto.encrypt(recipient), self.crypto.encrypt(body), "pending", now, now,
             now + 23 * 3600))

    def first_event(self, event_id: str) -> bool:
        with self._db() as db:
            return bool(db.execute("INSERT OR IGNORE INTO inbound_events VALUES (?,?)",
                (event_id, time.time())).rowcount)

    def enqueue_question(self, event_id: str, business_id: str, user_id: str,
                         phone_number_id: str, sender: str, question: str) -> None:
        now = time.time()
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO inbox VALUES (?,?,?,?,?,?,?,?,?,?,NULL,0,NULL)",
                (event_id, business_id, user_id, phone_number_id, self.crypto.digest(sender),
                 self.crypto.encrypt(sender), self.crypto.encrypt(question), "pending", now, now))

    def enqueue_reply(self, event_id: str, business_id: str, phone_number_id: str,
                      recipient: str, body: str) -> None:
        now = time.time()
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,NULL)",
                ("reply:" + event_id, event_id, business_id, phone_number_id,
                 self.crypto.encrypt(recipient), self.crypto.encrypt(body), "pending", now, now,
                 now + 23 * 3600))

    def lease(self, business_id: str):
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE inbox SET state='expired' WHERE state IN ('pending','leased')"
                " AND received_at<?", (now - 23 * 3600,))
            row = db.execute("""SELECT i.* FROM inbox i JOIN links l
                ON l.phone_number_id=i.phone_number_id AND l.sender_hash=i.sender_hash
                AND l.user_id=i.user_id
                WHERE i.business_id=? AND l.business_id=? AND l.active=1
                AND (i.state='pending' OR (i.state='leased' AND i.lease_until<?))
                AND i.available_at<=? ORDER BY i.received_at LIMIT 1""",
                (business_id, business_id, now, now)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE inbox SET state='leased',lease_until=?,attempts=attempts+1 WHERE id=?",
                (now + 120, row["id"]))
            return {"id": row["id"], "business_id": business_id, "user_id": row["user_id"],
                "sender_hash": row["sender_hash"], "question": self.crypto.decrypt(row["question_cipher"]),
                "attempts": row["attempts"] + 1}

    def complete(self, business_id: str, event_id: str, body: str) -> bool:
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM inbox WHERE id=? AND business_id=? AND state='leased'"
                " AND lease_until>?", (event_id, business_id, now)).fetchone()
            if row is None:
                return False
            link = db.execute("SELECT active FROM links WHERE phone_number_id=? AND sender_hash=?"
                " AND business_id=? AND user_id=?",
                (row["phone_number_id"], row["sender_hash"], business_id, row["user_id"])).fetchone()
            if link is None or not link["active"]:
                return False
            db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,NULL)",
                ("reply:" + event_id, event_id, business_id, row["phone_number_id"],
                 row["sender_cipher"], self.crypto.encrypt(body), "pending", now, now,
                 row["received_at"] + 23 * 3600))
            db.execute("UPDATE inbox SET state='complete',lease_until=NULL WHERE id=?", (event_id,))
            return True

    def fail(self, business_id: str, event_id: str, code: str) -> bool:
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT attempts FROM inbox WHERE id=? AND business_id=? AND state='leased'",
                (event_id, business_id)).fetchone()
            if row is None:
                return False
            retry = row["attempts"] < 3
            db.execute("UPDATE inbox SET state=?,available_at=?,lease_until=NULL,last_error=? WHERE id=?",
                ("pending" if retry else "failed", now + 30 * row["attempts"], code[:64], event_id))
            return True

    def claim_outbox(self):
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE outbox SET state='expired',last_error='service_window_expired'"
                " WHERE state='pending' AND expires_at<=?", (now,))
            row = db.execute("SELECT * FROM outbox WHERE state='pending' AND next_attempt_at<=?"
                " ORDER BY created_at LIMIT 1", (now,)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE outbox SET state='sending',attempts=attempts+1 WHERE id=?", (row["id"],))
            return {"id": row["id"], "phone_number_id": row["phone_number_id"],
                "to": self.crypto.decrypt(row["recipient_cipher"]),
                "body": self.crypto.decrypt(row["body_cipher"]), "attempts": row["attempts"] + 1}

    def reconcile_in_flight(self) -> None:
        """On restart, a send may have reached Meta; never blindly repeat it."""
        with self._db() as db:
            db.execute("UPDATE outbox SET state='unknown',last_error='worker_restarted'"
                " WHERE state='sending'")

    def mark_outbox(self, outbox_id: str, state: str, *, meta_id: str | None = None,
                    error: str | None = None, retry_seconds: int = 0) -> None:
        if state not in {"accepted", "pending", "failed", "unknown"}:
            raise ValueError("Invalid delivery state")
        with self._db() as db:
            db.execute("UPDATE outbox SET state=?,meta_message_id=?,last_error=?,next_attempt_at=?"
                " WHERE id=? AND state='sending'",
                (state, meta_id, error[:64] if error else None, time.time() + retry_seconds, outbox_id))

    def delivery_status(self, phone_number_id: str, meta_id: str, status: str,
                        timestamp: str, error_code: str | None):
        if status not in {"sent", "delivered", "read", "failed"}:
            return
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO delivery_events VALUES (?,?,?,?,?)",
                (phone_number_id, meta_id, status, timestamp, error_code))
            db.execute("UPDATE outbox SET state=?,last_error=? WHERE meta_message_id=?"
                " AND phone_number_id=?"
                " AND (state='accepted' OR (state='sent' AND ? IN ('delivered','read','failed'))"
                " OR (state='delivered' AND ? IN ('read','failed')))",
                (status, error_code, meta_id, phone_number_id, status, status))

    def heartbeat(self, business_id: str) -> dict:
        now = time.time()
        with self._db() as db:
            db.execute("INSERT INTO connector_heartbeats VALUES (?,?) ON CONFLICT(business_id)"
                " DO UPDATE SET last_seen=excluded.last_seen", (business_id, now))
            pending = db.execute("SELECT count(*) FROM inbox WHERE business_id=? AND state IN ('pending','leased')",
                (business_id,)).fetchone()[0]
            states = db.execute("SELECT state,count(*) AS count FROM outbox WHERE business_id=?"
                " AND created_at>=? GROUP BY state", (business_id, now - 24 * 3600)).fetchall()
            return {"pending": pending, "last_seen": now,
                    "delivery_states_24h": {row["state"]: row["count"] for row in states}}

    def inspect_outbox(self, event_id: str):
        with self._db() as db:
            row = db.execute("SELECT state,attempts,meta_message_id,last_error FROM outbox"
                " WHERE source_event_id=?", (event_id,)).fetchone()
            return dict(row) if row else None
