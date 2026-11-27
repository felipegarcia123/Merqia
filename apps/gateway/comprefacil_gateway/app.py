"""Public Meta webhook and authenticated outbound-only connector API."""

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from hmac import compare_digest

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .contracts import ChannelResponse, whatsapp_text
from .security import GatewayCrypto
from .store import GatewayStore


@dataclass(frozen=True)
class Tenant:
    business_id: str
    phone_number_id: str
    connector_token: str
    meta_access_token: str
    allowed_user_ids: tuple[str, ...]


@dataclass(frozen=True)
class GatewayConfig:
    verify_token: str
    crypto: GatewayCrypto
    tenants: tuple[Tenant, ...]
    db_path: str
    graph_version: str = "v27.0"
    meta_send_enabled: bool = False

    def __post_init__(self):
        if len(self.verify_token) < 32 or not re.fullmatch(r"v\d+\.0", self.graph_version):
            raise ValueError("Invalid gateway configuration")
        if not self.tenants or len({t.business_id for t in self.tenants}) != len(self.tenants):
            raise ValueError("Each connector needs a distinct business")
        if len({t.phone_number_id for t in self.tenants}) != len(self.tenants):
            raise ValueError("Each business needs a distinct Meta phone number")
        if any(len(t.connector_token) < 32 or not t.allowed_user_ids for t in self.tenants):
            raise ValueError("Connector token and allowed users are required")

    @classmethod
    def from_env(cls):
        if os.getenv("WHATSAPP_GATEWAY_ENABLED") != "true":
            return None
        tenants = tuple(Tenant(**{**item, "allowed_user_ids": tuple(item["allowed_user_ids"])})
                        for item in json.loads(os.environ["WHATSAPP_GATEWAY_TENANTS_JSON"]))
        return cls(verify_token=os.environ["WHATSAPP_WEBHOOK_VERIFY_TOKEN"],
            crypto=GatewayCrypto(os.environ["WHATSAPP_APP_SECRET"],
                os.environ["WHATSAPP_HASH_SECRET"], os.environ["WHATSAPP_ENCRYPTION_KEY"]),
            tenants=tenants, db_path=os.environ["WHATSAPP_GATEWAY_DB_PATH"],
            graph_version=os.getenv("WHATSAPP_GRAPH_VERSION", "v27.0"),
            meta_send_enabled=os.getenv("WHATSAPP_META_SEND_ENABLED") == "true")


class LinkIntentIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)


class RevokeIn(BaseModel):
    wa_id: str = Field(pattern=r"^\+?[0-9]{7,20}$")


class FailIn(BaseModel):
    code: str = Field(pattern=r"^[a-z_]{3,64}$")


def create_app(config: GatewayConfig | None = None, store: GatewayStore | None = None) -> FastAPI:
    app = FastAPI(title="Comprefácil AI WhatsApp gateway", docs_url=None, redoc_url=None)
    config = config or GatewayConfig.from_env()
    if config is None:
        @app.get("/health")
        def disabled():
            return {"enabled": False}
        return app
    store = store or GatewayStore(config.db_path, config.crypto)
    by_phone = {tenant.phone_number_id: tenant for tenant in config.tenants}

    def items(value):
        return value[:1000] if isinstance(value, list) else []

    def connector(authorization: str | None) -> Tenant:
        candidate = authorization.removeprefix("Bearer ") if authorization and authorization.startswith("Bearer ") else ""
        for tenant in config.tenants:
            if candidate and compare_digest(candidate, tenant.connector_token):
                return tenant
        raise HTTPException(401, "Connector not authorized")

    @app.get("/health")
    def health():
        return {"enabled": True}

    @app.get("/webhooks/whatsapp")
    def verify(request: Request):
        values = request.query_params
        if (values.get("hub.mode") != "subscribe" or not values.get("hub.verify_token")
                or not compare_digest(values["hub.verify_token"], config.verify_token)
                or not re.fullmatch(r"\d{1,30}", values.get("hub.challenge", ""))):
            raise HTTPException(403, "Invalid verification challenge")
        return PlainTextResponse(values["hub.challenge"])

    @app.post("/webhooks/whatsapp")
    async def webhook(request: Request, x_hub_signature_256: str | None = Header(default=None)):
        body = await request.body()
        if len(body) > 256_000:
            raise HTTPException(413, "Webhook too large")
        if not config.crypto.valid_webhook(body, x_hub_signature_256):
            raise HTTPException(403, "Invalid webhook signature")
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Invalid JSON") from None
        if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
            return {"accepted": True}
        for entry in items(payload.get("entry")):
            if not isinstance(entry, dict):
                continue
            for change in items(entry.get("changes")):
                if not isinstance(change, dict) or change.get("field") != "messages":
                    continue
                value = change.get("value") or {}
                if not isinstance(value, dict):
                    continue
                metadata = value.get("metadata")
                phone_id = metadata.get("phone_number_id") if isinstance(metadata, dict) else None
                if phone_id not in by_phone:
                    continue
                for message in items(value.get("messages")):
                    if not isinstance(message, dict) or message.get("type") != "text":
                        continue
                    event_id, sender = message.get("id"), message.get("from")
                    timestamp = message.get("timestamp")
                    text_part = message.get("text")
                    question = text_part.get("body") if isinstance(text_part, dict) else None
                    if (not isinstance(event_id, str) or len(event_id) > 256
                            or not isinstance(sender, str) or not re.fullmatch(r"\+?[0-9]{7,20}", sender)
                            or not isinstance(timestamp, str) or not re.fullmatch(r"\d{10,12}", timestamp)
                            or int(timestamp) > time.time() + 300
                            or not isinstance(question, str) or not 1 <= len(question) <= 600):
                        continue
                    store.accept_message(event_id, phone_id, sender, question.strip(), int(timestamp))
                for status in items(value.get("statuses")):
                    if not isinstance(status, dict):
                        continue
                    meta_id, state, timestamp = status.get("id"), status.get("status"), status.get("timestamp")
                    if all(isinstance(item, str) and len(item) <= 256 for item in (meta_id, state, timestamp)):
                        errors = items(status.get("errors"))
                        code = str(errors[0].get("code")) if errors and isinstance(errors[0], dict) else None
                        store.delivery_status(phone_id, meta_id, state, timestamp, code)
        return {"accepted": True}

    @app.post("/connector/link-intents")
    def issue_link(body: LinkIntentIn, authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        if body.user_id not in tenant.allowed_user_ids:
            raise HTTPException(403, "User not allowed for this business")
        code = secrets.token_urlsafe(18)
        store.create_intent(code, tenant.business_id, body.user_id, tenant.phone_number_id)
        return {"code": code, "expires_in_seconds": 600}

    @app.post("/connector/links/revoke")
    def revoke(body: RevokeIn, authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        return {"revoked": store.revoke(tenant.business_id, tenant.phone_number_id, body.wa_id)}

    @app.get("/connector/jobs/lease")
    def lease(authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        store.heartbeat(tenant.business_id)
        job = store.lease(tenant.business_id)
        return job or {"job": None}

    @app.post("/connector/jobs/{job_id}/complete")
    def complete(job_id: str, body: ChannelResponse,
                 authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        try:
            text = whatsapp_text(body)
        except ValueError:
            raise HTTPException(422, "Artifact delivery is not yet supported") from None
        if not store.complete(tenant.business_id, job_id, text):
            raise HTTPException(409, "Job no longer available")
        return {"queued": True}

    @app.post("/connector/jobs/{job_id}/fail")
    def fail(job_id: str, body: FailIn, authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        if not store.fail(tenant.business_id, job_id, body.code):
            raise HTTPException(409, "Job no longer available")
        return {"recorded": True}

    @app.get("/connector/status")
    def status(authorization: str | None = Header(default=None)):
        tenant = connector(authorization)
        return store.heartbeat(tenant.business_id)

    app.state.gateway_config = config
    app.state.gateway_store = store
    return app


app = create_app()
