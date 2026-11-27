"""Store-side connector: outbound HTTPS polling, no inbound POS ports."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

import httpx

from .contracts import ChannelResponse, TextBlock, from_agent


@dataclass(frozen=True)
class ConnectorConfig:
    gateway_url: str
    business_id: str
    connector_token: str
    allowed_user_ids: tuple[str, ...]
    local_agent_url: str
    agent_token: str
    session_secret: str
    allow_http_for_tests: bool = False

    def __post_init__(self):
        if not (self.gateway_url.startswith("https://") or self.allow_http_for_tests):
            raise ValueError("Gateway URL must use HTTPS")
        if not (self.local_agent_url.startswith("http://127.0.0.1:")
                or self.local_agent_url.startswith("http://localhost:")
                or self.local_agent_url.startswith("http://api:")
                or self.allow_http_for_tests):
            raise ValueError("Agent URL must stay on the local network")
        if min(len(self.connector_token), len(self.agent_token), len(self.session_secret)) < 32:
            raise ValueError("Connector credentials are too short")
        if not self.business_id or not self.allowed_user_ids:
            raise ValueError("Business and allowed users are required")

    @classmethod
    def from_env(cls):
        if os.getenv("WHATSAPP_LOCAL_CONNECTOR_ENABLED") != "true":
            raise RuntimeError("Local connector is disabled")
        return cls(gateway_url=os.environ["WHATSAPP_GATEWAY_URL"],
            business_id=os.environ["WHATSAPP_BUSINESS_ID"],
            connector_token=os.environ["WHATSAPP_CONNECTOR_TOKEN"],
            allowed_user_ids=tuple(json.loads(os.environ["WHATSAPP_ALLOWED_USER_IDS_JSON"])),
            local_agent_url=os.environ["WHATSAPP_LOCAL_AGENT_URL"],
            agent_token=os.environ["BUSINESS_AGENT_ACCESS_TOKEN"],
            session_secret=os.environ["WHATSAPP_SESSION_SECRET"])


class LocalConnector:
    def __init__(self, config: ConnectorConfig, gateway: httpx.AsyncClient,
                 local_agent: httpx.AsyncClient):
        self.config = config
        self.gateway = gateway
        self.local_agent = local_agent

    def _session(self, user_id: str, sender_hash: str) -> str:
        source = f"whatsapp.{self.config.business_id}.{user_id}.{sender_hash}"
        return hmac.new(self.config.session_secret.encode(), source.encode(), hashlib.sha256).hexdigest()

    def _identity(self, user_id: str) -> str:
        payload = {"business_id": self.config.business_id, "user_id": user_id,
                   "channel": "whatsapp", "expires": int(time.time()) + 300}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.config.agent_token.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    async def run_once(self) -> bool:
        headers = {"Authorization": f"Bearer {self.config.connector_token}"}
        response = await self.gateway.get(self.config.gateway_url + "/connector/jobs/lease",
                                          headers=headers, timeout=15)
        response.raise_for_status()
        job = response.json()
        if job.get("job") is None and "id" not in job:
            return False
        job_id = job["id"]
        if job.get("business_id") != self.config.business_id or job.get("user_id") not in self.config.allowed_user_ids:
            await self.gateway.post(self.config.gateway_url + f"/connector/jobs/{job_id}/fail",
                json={"code": "invalid_identity"}, headers=headers, timeout=15)
            return True
        try:
            result = await self.local_agent.post(self.config.local_agent_url,
                json={"question": job["question"]},
                headers={"Authorization": f"Bearer {self.config.agent_token}",
                         "X-Conversation-Session": self._session(job["user_id"], job["sender_hash"]),
                         "X-Agent-Identity": self._identity(job["user_id"])},
                timeout=45)
            if result.status_code == 429:
                reply = ChannelResponse(blocks=[TextBlock(
                    text="Se alcanzó el límite de consultas. Prueba una pregunta más concreta o vuelve más tarde.")])
            elif result.status_code == 200:
                reply = from_agent(result.json())
            elif int(job["attempts"]) >= 3:
                reply = ChannelResponse(blocks=[TextBlock(
                    text="No pude consultar los datos de la tienda ahora. Intenta de nuevo más tarde.")])
            else:
                raise RuntimeError("local_agent_unavailable")
        except (httpx.RequestError, RuntimeError, ValueError, KeyError):
            if int(job["attempts"]) >= 3:
                reply = ChannelResponse(blocks=[TextBlock(
                    text="No pude consultar los datos de la tienda ahora. Intenta de nuevo más tarde.")])
            else:
                await self.gateway.post(self.config.gateway_url + f"/connector/jobs/{job_id}/fail",
                    json={"code": "agent_unavailable"}, headers=headers, timeout=15)
                return True
        completed = await self.gateway.post(self.config.gateway_url + f"/connector/jobs/{job_id}/complete",
            json=reply.model_dump(mode="json"), headers=headers, timeout=15)
        if completed.status_code != 409:
            completed.raise_for_status()
        return True

    async def issue_link(self, user_id: str) -> str:
        if user_id not in self.config.allowed_user_ids:
            raise ValueError("User is not authorized locally")
        response = await self.gateway.post(self.config.gateway_url + "/connector/link-intents",
            json={"user_id": user_id},
            headers={"Authorization": f"Bearer {self.config.connector_token}"}, timeout=15)
        response.raise_for_status()
        return response.json()["code"]

    async def revoke(self, wa_id: str) -> bool:
        response = await self.gateway.post(self.config.gateway_url + "/connector/links/revoke",
            json={"wa_id": wa_id},
            headers={"Authorization": f"Bearer {self.config.connector_token}"}, timeout=15)
        response.raise_for_status()
        return response.json()["revoked"]


async def run_forever() -> None:
    config = ConnectorConfig.from_env()
    async with httpx.AsyncClient() as gateway, httpx.AsyncClient() as local:
        connector = LocalConnector(config, gateway, local)
        while True:
            try:
                processed = await connector.run_once()
            except httpx.HTTPError:
                processed = False  # Gateway offline; keep all jobs in its durable queue.
            await asyncio.sleep(0.2 if processed else 3)


if __name__ == "__main__":
    asyncio.run(run_forever())
