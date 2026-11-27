"""Local operator actions. Keep pairing codes and credentials off command lines."""

import argparse
import asyncio

import httpx

from .connector import ConnectorConfig, LocalConnector


async def main() -> None:
    parser = argparse.ArgumentParser(description="Comprefácil AI WhatsApp local connector")
    parser.add_argument("action", choices=("run", "link", "revoke"))
    parser.add_argument("--user-id", help="Locally approved merchant user ID")
    parser.add_argument("--wa-id", help="WhatsApp ID to revoke, digits only")
    args = parser.parse_args()
    config = ConnectorConfig.from_env()
    async with httpx.AsyncClient() as gateway, httpx.AsyncClient() as local:
        connector = LocalConnector(config, gateway, local)
        if args.action == "run":
            while True:
                try:
                    processed = await connector.run_once()
                except httpx.HTTPError:
                    processed = False
                await asyncio.sleep(0.2 if processed else 3)
        elif args.action == "link":
            if not args.user_id:
                parser.error("--user-id is required")
            code = await connector.issue_link(args.user_id)
            print("Send this one-time code from your own WhatsApp within 10 minutes:")
            print("VINCULAR " + code)
        else:
            if not args.wa_id:
                parser.error("--wa-id is required")
            print("Revoked" if await connector.revoke(args.wa_id) else "No active link")


if __name__ == "__main__":
    asyncio.run(main())
