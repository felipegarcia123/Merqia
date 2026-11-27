"""Durable Meta outbox worker. Disabled by default; no send occurs on import."""

import asyncio
import logging

import httpx

from .app import GatewayConfig
from .store import GatewayStore


logger = logging.getLogger(__name__)


async def send_one(store: GatewayStore, config: GatewayConfig, client: httpx.AsyncClient) -> bool:
    if not config.meta_send_enabled:
        return False
    item = store.claim_outbox()
    if item is None:
        return False
    tenant = next((value for value in config.tenants
                   if value.phone_number_id == item["phone_number_id"]), None)
    if tenant is None or not tenant.meta_access_token:
        store.mark_outbox(item["id"], "failed", error="missing_tenant_token")
        return True
    url = f"https://graph.facebook.com/{config.graph_version}/{tenant.phone_number_id}/messages"
    body = {"messaging_product": "whatsapp", "recipient_type": "individual",
            "to": item["to"], "type": "text", "text": {"preview_url": False, "body": item["body"]}}
    try:
        response = await client.post(url, json=body,
            headers={"Authorization": f"Bearer {tenant.meta_access_token}"}, timeout=15)
    except httpx.ConnectError:
        if item["attempts"] >= 5:
            store.mark_outbox(item["id"], "failed", error="connect_error")
        else:
            store.mark_outbox(item["id"], "pending", error="connect_error",
                retry_seconds=min(60 * 2 ** min(item["attempts"], 5), 1800))
        return True
    except (httpx.TimeoutException, httpx.TransportError):
        # Meta may have accepted the request. An automatic retry could duplicate a reply.
        store.mark_outbox(item["id"], "unknown", error="ambiguous_transport")
        return True
    if response.status_code == 429:
        if item["attempts"] >= 5:
            store.mark_outbox(item["id"], "failed", error="meta_rate_limit")
        else:
            store.mark_outbox(item["id"], "pending", error="meta_rate_limit",
                retry_seconds=min(60 * 2 ** min(item["attempts"], 5), 1800))
    elif response.status_code >= 500:
        store.mark_outbox(item["id"], "unknown", error="ambiguous_meta_5xx")
    elif response.is_error:
        store.mark_outbox(item["id"], "failed", error=f"meta_http_{response.status_code}")
    else:
        try:
            meta_id = response.json()["messages"][0]["id"]
        except (KeyError, IndexError, TypeError, ValueError):
            store.mark_outbox(item["id"], "unknown", error="missing_meta_message_id")
        else:
            store.mark_outbox(item["id"], "accepted", meta_id=meta_id)
    return True


async def run_worker() -> None:
    config = GatewayConfig.from_env()
    if config is None or not config.meta_send_enabled:
        raise RuntimeError("Meta delivery is disabled; set WHATSAPP_META_SEND_ENABLED only after approval")
    store = GatewayStore(config.db_path, config.crypto)
    store.reconcile_in_flight()
    async with httpx.AsyncClient() as client:
        while True:
            try:
                processed = await send_one(store, config, client)
            except Exception:
                logger.exception("whatsapp_outbox_worker_failure")
                processed = False
            await asyncio.sleep(0.2 if processed else 2)


if __name__ == "__main__":
    asyncio.run(run_worker())
