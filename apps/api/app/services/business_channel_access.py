"""Opt-in channel identity and durable shared quotas for one local business installation."""

import base64
import hashlib
import hmac
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ChannelIdentity:
    business_id: str
    user_id: str
    channel: str


def sign_identity(identity: ChannelIdentity, secret: str, now: int | None = None) -> str:
    timestamp = int(time.time()) if now is None else now
    payload = {"business_id": identity.business_id, "user_id": identity.user_id,
               "channel": identity.channel, "expires": timestamp + 300}
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def verify_identity(value: str | None, secret: str, business_id: str,
                    allowed_users: set[str], now: int | None = None) -> ChannelIdentity | None:
    if not value or len(value) > 1000 or len(secret) < 32 or "." not in value:
        return None
    encoded, supplied = value.rsplit(".", 1)
    expected = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (ValueError, UnicodeDecodeError):
        return None
    timestamp = int(time.time()) if now is None else now
    if (not isinstance(payload, dict) or payload.get("business_id") != business_id
            or not isinstance(payload.get("user_id"), str)
            or payload["user_id"] not in allowed_users
            or payload.get("channel") not in {"web", "whatsapp"}
            or not isinstance(payload.get("expires"), int)
            or not timestamp < payload["expires"] <= timestamp + 300):
        return None
    return ChannelIdentity(business_id, payload["user_id"], payload["channel"])


class QuotaExceeded(RuntimeError):
    def __init__(self, kind: str):
        self.kind = kind
        super().__init__(kind)


SCHEMA = """PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS channel_quota (
  day TEXT NOT NULL, business_id TEXT NOT NULL, user_id TEXT NOT NULL,
  requests INTEGER NOT NULL, tokens INTEGER NOT NULL,
  PRIMARY KEY(day,business_id,user_id)
);"""


class SharedQuota:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def reserve(self, identity: ChannelIdentity, token_budget: int, *,
                user_requests: int, business_requests: int,
                user_tokens: int, business_tokens: int) -> tuple[str, int]:
        day = datetime.now(ZoneInfo("America/Bogota")).date().isoformat()
        if not 0 <= token_budget <= 100_000:
            raise ValueError("Invalid token budget")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for user, max_requests, max_tokens in (
                (identity.user_id, user_requests, user_tokens),
                ("*", business_requests, business_tokens)):
                row = db.execute("SELECT requests,tokens FROM channel_quota WHERE day=?"
                    " AND business_id=? AND user_id=?", (day, identity.business_id, user)).fetchone()
                current_requests, current_tokens = row or (0, 0)
                if current_requests + 1 > max_requests:
                    raise QuotaExceeded("requests")
                if current_tokens + token_budget > max_tokens:
                    raise QuotaExceeded("tokens")
            for user in (identity.user_id, "*"):
                db.execute("""INSERT INTO channel_quota VALUES (?,?,?,?,?)
                    ON CONFLICT(day,business_id,user_id) DO UPDATE SET
                    requests=requests+1,tokens=tokens+excluded.tokens""",
                    (day, identity.business_id, user, 1, token_budget))
        return day, token_budget

    def settle(self, identity: ChannelIdentity, reservation: tuple[str, int], actual_tokens: int) -> None:
        day, reserved = reservation
        adjustment = reserved - max(0, actual_tokens)
        if not adjustment:
            return
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for user in (identity.user_id, "*"):
                db.execute("UPDATE channel_quota SET tokens=max(0,tokens-?) WHERE day=?"
                    " AND business_id=? AND user_id=?", (adjustment, day, identity.business_id, user))

    def snapshot(self, identity: ChannelIdentity) -> tuple[int, int]:
        day = datetime.now(ZoneInfo("America/Bogota")).date().isoformat()
        with self._db() as db:
            return db.execute("SELECT requests,tokens FROM channel_quota WHERE day=?"
                " AND business_id=? AND user_id=?",
                (day, identity.business_id, identity.user_id)).fetchone() or (0, 0)
