"""Synthetic-only channel identity and shared budget tests."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services.business_channel_access import (
    ChannelIdentity, QuotaExceeded, SharedQuota, sign_identity, verify_identity,
)


SECRET = "s" * 48
ALICE = ChannelIdentity("shop-a", "alice", "web")
WHATSAPP_ALICE = ChannelIdentity("shop-a", "alice", "whatsapp")
BOB = ChannelIdentity("shop-b", "bob", "whatsapp")


def test_signed_identity_is_scoped_and_expires():
    signed = sign_identity(ALICE, SECRET, now=1000)
    assert verify_identity(signed, SECRET, "shop-a", {"alice"}, now=1000) == ALICE
    assert verify_identity(signed, SECRET, "shop-b", {"alice"}, now=1000) is None
    assert verify_identity(signed, SECRET, "shop-a", {"bob"}, now=1000) is None
    assert verify_identity(signed, SECRET, "shop-a", {"alice"}, now=1300) is None
    assert verify_identity(signed + "x", SECRET, "shop-a", {"alice"}, now=1000) is None
    assert verify_identity("bad", SECRET, "shop-a", {"alice"}) is None
    import base64, hashlib, hmac, json
    malicious = base64.urlsafe_b64encode(json.dumps({"business_id": "shop-a",
        "user_id": ["alice"], "channel": "web", "expires": 1100}).encode()).decode().rstrip("=")
    signature = hmac.new(SECRET.encode(), malicious.encode(), hashlib.sha256).hexdigest()
    assert verify_identity(malicious + "." + signature, SECRET, "shop-a", {"alice"}, now=1000) is None


def test_quota_shared_across_channels_but_isolated_by_business(tmp_path):
    ledger = SharedQuota(str(tmp_path / "quota.sqlite"))
    limits = dict(user_requests=2, business_requests=3, user_tokens=100,
                  business_tokens=130)
    first = ledger.reserve(ALICE, 60, **limits)
    ledger.settle(ALICE, first, 15)
    ledger.reserve(WHATSAPP_ALICE, 60, **limits)
    assert ledger.snapshot(ALICE) == (2, 75)
    with pytest.raises(QuotaExceeded, match="requests"):
        ledger.reserve(ALICE, 1, **limits)
    assert ledger.snapshot(ALICE) == (2, 75)
    assert ledger.reserve(BOB, 100, **limits)
    assert ledger.snapshot(BOB) == (1, 100)


def test_quota_token_limit_and_atomicity(tmp_path):
    ledger = SharedQuota(str(tmp_path / "quota.sqlite"))
    limits = dict(user_requests=50, business_requests=50,
                  user_tokens=20, business_tokens=20)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(ledger.reserve, ALICE, 5, **limits) for _ in range(8)]
        results = [future.exception() for future in futures]
    assert sum(error is None for error in results) == 4
    assert all(error is None or isinstance(error, QuotaExceeded) for error in results)
    assert ledger.snapshot(ALICE) == (4, 20)


def test_actual_usage_above_reservation_is_recorded(tmp_path):
    ledger = SharedQuota(str(tmp_path / "quota.sqlite"))
    limits = dict(user_requests=3, business_requests=3,
                  user_tokens=10, business_tokens=10)
    reservation = ledger.reserve(ALICE, 5, **limits)
    ledger.settle(ALICE, reservation, 12)
    assert ledger.snapshot(ALICE) == (1, 12)
    with pytest.raises(QuotaExceeded, match="tokens"):
        ledger.reserve(WHATSAPP_ALICE, 1, **limits)


def test_deterministic_daily_report_reserves_no_model_tokens(monkeypatch):
    from app.core.config import settings
    from app.services.business_agent import reservation_tokens
    monkeypatch.setattr(settings, "business_agent_detailed_reports_enabled", True)
    assert reservation_tokens("Informe detallado del 18/10/2026") == 0
    assert reservation_tokens("¿Cuánto vendimos este mes?") > 0


def test_agent_endpoint_applies_shared_limit_and_user_isolation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.business_agent import get_agent_source
    from app.core.config import settings
    from app.main import app
    from app.schemas.business_agent import BusinessAgentResponse, AgentTokenUsage
    from app.services.business_agent import reservation_tokens

    token = "t" * 48
    monkeypatch.setattr(settings, "business_agent_enabled", True)
    monkeypatch.setattr(settings, "business_agent_access_token", token)
    monkeypatch.setattr(settings, "business_agent_openai_api_key", "synthetic-only")
    monkeypatch.setattr(settings, "business_agent_shared_quota_enabled", True)
    monkeypatch.setattr(settings, "business_agent_business_id", "shop-a")
    monkeypatch.setattr(settings, "business_agent_allowed_users_json", '["alice","bob"]')
    monkeypatch.setattr(settings, "business_agent_quota_db_path", str(tmp_path / "api-quota.sqlite"))
    monkeypatch.setattr(settings, "business_agent_user_daily_requests", 2)
    monkeypatch.setattr(settings, "business_agent_business_daily_requests", 3)
    monkeypatch.setattr(settings, "business_agent_user_daily_tokens", 100_000)
    monkeypatch.setattr(settings, "business_agent_business_daily_tokens", 100_000)
    calls = []
    async def fake_run(scope, session, question, analytics):
        calls.append((scope, session, question))
        return BusinessAgentResponse(answer="Dato sintético", tools_used=[], periods=[],
            limitations=[], usage=AgentTokenUsage(total_tokens=0), duration_ms=1)
    monkeypatch.setattr("app.api.business_agent.conversations.run", fake_run)
    app.dependency_overrides[get_agent_source] = lambda: object()
    client = TestClient(app)
    def ask(identity, session):
        return client.post("/api/v1/agent/chat", json={"question": "Ventas ayer"}, headers={
            "Authorization": "Bearer " + token,
            "X-Conversation-Session": session,
            "X-Agent-Identity": sign_identity(identity, token)})
    try:
        assert ask(ALICE, "a" * 64).status_code == 200
        assert ask(WHATSAPP_ALICE, "b" * 64).status_code == 200
        limited = ask(ALICE, "a" * 64)
        assert limited.status_code == 429
        assert limited.json()["detail"]["code"] == "daily_requests"
        bob = ChannelIdentity("shop-a", "bob", "whatsapp")
        assert ask(bob, "c" * 64).status_code == 200
        assert ask(bob, "c" * 64).status_code == 429  # Business-wide budget.
        assert [item[0] for item in calls] == ["shop-a:alice", "shop-a:alice", "shop-a:bob"]
        assert SharedQuota(str(tmp_path / "api-quota.sqlite")).snapshot(ALICE) == (2, 0)
        assert reservation_tokens("Ventas ayer") > 0
        forged = client.post("/api/v1/agent/chat", json={"question": "Ventas ayer"}, headers={
            "Authorization": "Bearer " + token, "X-Conversation-Session": "d" * 64,
            "X-Agent-Identity": sign_identity(BOB, token)})
        assert forged.status_code == 403
    finally:
        app.dependency_overrides.clear()
