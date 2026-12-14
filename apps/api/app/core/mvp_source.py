"""Identify the isolated demo ledger without permitting the original database."""
import os

from sqlalchemy.engine import make_url

from app.core.config import settings


def demo_ledger_enabled() -> bool:
    if not settings.commercial_horizon_enabled:
        return False
    url = make_url(settings.database_url)
    if (url.host, url.database, url.username) == (
        "horizon_db", "horizonte_simulado", "horizonte_admin"
    ):
        return True
    return (os.getenv("MVP_PUBLIC_DEPLOYMENT") == "true"
            and url.host == "ep-lingering-dew-awdzl8ih-pooler.c-12.us-east-1.aws.neon.tech"
            and url.database == "comprefacil" and url.username == "comprefacil_owner"
            and len(os.getenv("MVP_API_TOKEN", "")) >= 32)
