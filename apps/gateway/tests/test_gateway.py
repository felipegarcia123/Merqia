"""Synthetic-only gateway tests: no Meta, OpenAI or operational database access."""

import asyncio
import hashlib
import hmac
import json
import sqlite3
import time

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from comprefacil_gateway.app import GatewayConfig, Tenant, create_app
from comprefacil_gateway.connector import ConnectorConfig, LocalConnector
from comprefacil_gateway.contracts import ChannelResponse, DocumentBlock, TextBlock, from_agent, whatsapp_text
from comprefacil_gateway.security import GatewayCrypto
from comprefacil_gateway.store import GatewayStore
from comprefacil_gateway.worker import send_one


TOKEN_A = "a" * 48
TOKEN_B = "b" * 48
USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


def setup(tmp_path, *, send=False):
    crypto = GatewayCrypto("s" * 40, "h" * 40, Fernet.generate_key().decode())
    config = GatewayConfig(verify_token="v" * 40, crypto=crypto,
        tenants=(Tenant("shop-a", "10001", TOKEN_A, "meta-a", (USER_A,)),
                 Tenant("shop-b", "20002", TOKEN_B, "meta-b", (USER_B,))),
        db_path=str(tmp_path / "gateway.sqlite"), meta_send_enabled=send)
    store = GatewayStore(config.db_path, crypto)
    app = create_app(config, store)
    return config, store, app


def signed(client, config, phone, sender, event_id, text=None, statuses=None, timestamp=None):
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": phone}}
    if text is not None:
        value["messages"] = [{"from": sender, "id": event_id,
                              "timestamp": str(timestamp or int(time.time())),
                              "type": "text", "text": {"body": text}}]
    if statuses is not None:
        value["statuses"] = statuses
    raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "waba",
        "changes": [{"field": "messages", "value": value}]}]}).encode()
    signature = hmac.new(b"s" * 40, raw, hashlib.sha256).hexdigest()
    return client.post("/webhooks/whatsapp", content=raw,
                       headers={"X-Hub-Signature-256": "sha256=" + signature})


def link(client, config, phone="10001", sender="573001234567", user=USER_A, token=TOKEN_A):
    created = client.post("/connector/link-intents", json={"user_id": user},
                          headers={"Authorization": "Bearer " + token})
    assert created.status_code == 200
    code = created.json()["code"]
    assert signed(client, config, phone, sender, "link-" + config.crypto.digest(sender)[:12],
                  "VINCULAR " + code).status_code == 200
    return code


def test_webhook_verification_signature_pairing_dedup_and_delivery(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        challenge = {"hub.mode": "subscribe", "hub.challenge": "123456",
                     "hub.verify_token": config.verify_token}
        assert client.get("/webhooks/whatsapp", params=challenge).text == "123456"
        assert client.get("/webhooks/whatsapp", params={**challenge,
            "hub.verify_token": "bad"}).status_code == 403
        assert client.post("/webhooks/whatsapp", content=b"{}",
            headers={"X-Hub-Signature-256": "sha256=" + "0" * 64}).status_code == 403
        assert signed(client, config, "10001", "573001234567", "unlinked-1", "Ventas hoy").status_code == 200
        assert store.lease("shop-a") is None
        code = link(client, config)
        assert not store.consume_intent(code, "10001", "573001234567")
        assert signed(client, config, "10001", "573001234567", "m-1", "Ventas hoy").status_code == 200
        assert signed(client, config, "10001", "573001234567", "m-1", "Ventas hoy").status_code == 200
        job = store.lease("shop-a")
        assert job["id"] == "m-1" and job["question"] == "Ventas hoy"
        assert store.lease("shop-a") is None
        response = ChannelResponse(blocks=[TextBlock(text="Ventas verificadas: COP 100")])
        done = client.post("/connector/jobs/m-1/complete", json=response.model_dump(),
            headers={"Authorization": "Bearer " + TOKEN_A})
        assert done.status_code == 200
        assert client.post("/connector/jobs/m-1/complete", json=response.model_dump(),
            headers={"Authorization": "Bearer " + TOKEN_A}).status_code == 409
        assert store.inspect_outbox("m-1")["state"] == "pending"
        # Raw business text and WhatsApp IDs are encrypted, never stored in plaintext.
        raw = (tmp_path / "gateway.sqlite").read_bytes()
        assert b"Ventas verificadas" not in raw and b"573001234567" not in raw


def test_tenant_isolation_permissions_revoke_and_offline_queue(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        assert client.post("/connector/link-intents", json={"user_id": USER_B},
            headers={"Authorization": "Bearer " + TOKEN_A}).status_code == 403
        assert client.get("/connector/jobs/lease", headers={"Authorization": "Bearer wrong"}).status_code == 401
        link(client, config)
        assert signed(client, config, "10001", "573001234567", "m-2", "Informe diario").status_code == 200
        other = client.get("/connector/jobs/lease", headers={"Authorization": "Bearer " + TOKEN_B}).json()
        assert other == {"job": None}
        assert store.heartbeat("shop-a")["pending"] == 1
        assert client.post("/connector/links/revoke", json={"wa_id": "573001234567"},
            headers={"Authorization": "Bearer " + TOKEN_B}).json()["revoked"] is False
        assert client.post("/connector/links/revoke", json={"wa_id": "573001234567"},
            headers={"Authorization": "Bearer " + TOKEN_A}).json()["revoked"] is True
        assert store.lease("shop-a") is None
        assert signed(client, config, "10001", "573001234567", "m-3", "Ventas").status_code == 200
        assert store.lease("shop-a") is None


def test_conversation_context_and_deterministic_report_use_existing_agent_contract(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "m-4", "Informe 18/10/2026")
        signed(client, config, "10001", "573001234567", "m-5", "Y el margen?")
    sessions = []
    async def local_response(request):
        sessions.append(request.headers["x-conversation-session"])
        encoded, supplied = request.headers["x-agent-identity"].rsplit(".", 1)
        assert hmac.compare_digest(supplied,
            hmac.new(("l" * 48).encode(), encoded.encode(), hashlib.sha256).hexdigest())
        import base64
        identity = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        assert identity["business_id"] == "shop-a" and identity["user_id"] == USER_A
        body = "# Informe diario\n| Indicador | Valor |\n| --- | ---: |\n| Ventas | COP 100 |"
        return httpx.Response(200, json={"answer": body, "usage": {"model_calls": 0,
            "total_tokens": 0}, "limitations": [], "tools_used": ["get_daily_commercial_report"],
            "periods": [], "duration_ms": 2})
    async def scenario():
        connector_config = ConnectorConfig("http://gateway", "shop-a", TOKEN_A, (USER_A,),
            "http://local/agent/chat", "l" * 48, "c" * 48, allow_http_for_tests=True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as gateway:
            async with httpx.AsyncClient(transport=httpx.MockTransport(local_response)) as local:
                connector = LocalConnector(connector_config, gateway, local)
                assert await connector.run_once()
                assert await connector.run_once()
                assert not await connector.run_once()
    asyncio.run(scenario())
    assert len(sessions) == 2 and sessions[0] == sessions[1]
    assert store.inspect_outbox("m-4")["state"] == "pending"
    with store._db() as db:
        ciphertext = db.execute("SELECT body_cipher FROM outbox WHERE source_event_id='m-4'").fetchone()[0]
    assert "Valor: COP 100" in store.crypto.decrypt(ciphertext)


def test_relink_does_not_reassign_queued_question(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "old-user", "Ventas privadas")
        assert store.lease("shop-a")["id"] == "old-user"
        # Simulate a locally approved ownership change before the old job completes.
        with store._db() as db:
            db.execute("UPDATE links SET user_id=? WHERE phone_number_id='10001'",
                (USER_B,))
        assert not store.complete("shop-a", "old-user", "Respuesta privada")
        with store._db() as db:
            db.execute("UPDATE inbox SET lease_until=0 WHERE id='old-user'")
        assert store.lease("shop-a") is None
        assert store.inspect_outbox("old-user") is None


def test_meta_send_retry_status_and_ambiguous_delivery(tmp_path):
    config, store, app = setup(tmp_path, send=True)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "m-6", "Ventas")
        store.complete("shop-a", store.lease("shop-a")["id"], "Respuesta sintética")
    async def rate_limit(request):
        return httpx.Response(429, json={"error": {"code": 80008}})
    async def accepted(request):
        assert request.headers["authorization"] == "Bearer meta-a"
        assert request.url.host == "graph.facebook.com"
        return httpx.Response(200, json={"messages": [{"id": "wamid.synthetic"}]})
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limit)) as client:
            assert await send_one(store, config, client)
        assert store.inspect_outbox("m-6")["state"] == "pending"
        with sqlite3.connect(config.db_path) as db:
            db.execute("UPDATE outbox SET next_attempt_at=0 WHERE source_event_id='m-6'")
        async with httpx.AsyncClient(transport=httpx.MockTransport(accepted)) as client:
            assert await send_one(store, config, client)
    asyncio.run(scenario())
    assert store.inspect_outbox("m-6")["state"] == "accepted"
    with TestClient(app) as client:
        signed(client, config, "20002", "573001234567", "wrong-tenant-status",
            statuses=[{"id": "wamid.synthetic", "status": "read", "timestamp": "122"}])
        assert store.inspect_outbox("m-6")["state"] == "accepted"
        statuses = [{"id": "wamid.synthetic", "status": "delivered", "timestamp": "123",
                     "recipient_id": "573001234567"}]
        signed(client, config, "10001", "573001234567", "status-1", statuses=statuses)
        signed(client, config, "10001", "573001234567", "status-1", statuses=statuses)
    assert store.inspect_outbox("m-6")["state"] == "delivered"
    with TestClient(app) as client:
        signed(client, config, "10001", "573001234567", "status-late",
            statuses=[{"id": "wamid.synthetic", "status": "sent", "timestamp": "124"}])
    assert store.inspect_outbox("m-6")["state"] == "delivered"


def test_offline_outbox_expiry_and_ambiguous_restart(tmp_path):
    config, store, app = setup(tmp_path, send=True)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "offline-1", "Ventas")
        store.complete("shop-a", store.lease("shop-a")["id"], "Dato sintético")
    with store._db() as db:
        db.execute("UPDATE outbox SET expires_at=0 WHERE source_event_id='offline-1'")
    assert store.claim_outbox() is not None  # Pairing acknowledgement remains available.
    store.reconcile_in_flight()
    assert store.inspect_outbox("offline-1")["state"] == "expired"


def test_delayed_webhook_does_not_call_agent_outside_service_window(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "old-message", "Ventas",
            timestamp=int(time.time()) - 24 * 3600)
    assert store.lease("shop-a") is None
    assert store.inspect_outbox("old-message") is None


def test_malformed_but_authentic_webhook_is_accepted_without_processing(tmp_path):
    config, store, app = setup(tmp_path)
    raw = json.dumps({"object": "whatsapp_business_account", "entry": [
        {"changes": [{"field": "messages", "value": {"metadata": [],
            "messages": "not-a-list", "statuses": "not-a-list"}}]}]}).encode()
    signature = hmac.new(b"s" * 40, raw, hashlib.sha256).hexdigest()
    with TestClient(app) as client:
        response = client.post("/webhooks/whatsapp", content=raw,
            headers={"X-Hub-Signature-256": "sha256=" + signature})
    assert response.status_code == 200
    assert store.lease("shop-a") is None


def test_agent_disconnect_retries_then_sends_useful_failure(tmp_path):
    config, store, app = setup(tmp_path)
    with TestClient(app) as client:
        link(client, config)
        signed(client, config, "10001", "573001234567", "agent-down", "Ventas")

    async def disconnected(request):
        raise httpx.ConnectError("synthetic local API disconnected")

    async def scenario():
        connector_config = ConnectorConfig("http://gateway", "shop-a", TOKEN_A, (USER_A,),
            "http://local/agent/chat", "l" * 48, "c" * 48, allow_http_for_tests=True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as gateway:
            async with httpx.AsyncClient(transport=httpx.MockTransport(disconnected)) as local:
                connector = LocalConnector(connector_config, gateway, local)
                for attempt in range(3):
                    assert await connector.run_once()
                    if attempt < 2:
                        with store._db() as db:
                            db.execute("UPDATE inbox SET available_at=0 WHERE id='agent-down'")
                status = await gateway.get("http://gateway/connector/status",
                    headers={"Authorization": "Bearer " + TOKEN_A})
                assert status.json()["delivery_states_24h"]["pending"] >= 1
    asyncio.run(scenario())
    with store._db() as db:
        cipher = db.execute("SELECT body_cipher FROM outbox WHERE source_event_id='agent-down'").fetchone()[0]
    assert "Intenta de nuevo" in store.crypto.decrypt(cipher)


def test_document_contract_is_prepared_but_delivery_is_not_enabled():
    reply = ChannelResponse(blocks=[DocumentBlock(format="pdf", artifact_id="synthetic", title="Informe")])
    try:
        whatsapp_text(reply)
    except ValueError:
        pass
    else:
        raise AssertionError("Documents must not be sent before COMP-S2-008")


def test_long_report_is_bounded_and_reports_omitted_content():
    reply = from_agent({"answer": "Dato sintético. " * 1500, "usage": {}, "limitations": []})
    text = whatsapp_text(reply)
    assert len(text) <= 4096
    assert "Respuesta abreviada" in text
    assert "reducida para este canal" in reply.limitations[0]


def test_gateway_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WHATSAPP_GATEWAY_ENABLED", raising=False)
    with TestClient(create_app()) as client:
        assert client.get("/health").json() == {"enabled": False}
        assert client.post("/webhooks/whatsapp", content=b"{}").status_code == 404
