import os
from hmac import compare_digest

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.routes import router
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.mvp_source import demo_ledger_enabled

app = FastAPI(title="POS Colombia API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","),
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(router, prefix="/api/v1")


def reserve_public_mvp_api_call(method: str) -> bool:
    """Bound public demo traffic across all serverless instances in Neon."""
    scopes = [("api:all", 6000)]
    if method not in {"GET", "HEAD", "OPTIONS"}:
        scopes.append(("api:write", 300))
    with SessionLocal() as storage:
        for scope, limit in scopes:
            used = storage.execute(text("""
                INSERT INTO mvp_api_quota (day, scope, used)
                VALUES ((now() AT TIME ZONE 'America/Bogota')::date, :scope, 1)
                ON CONFLICT (day, scope) DO UPDATE SET used = mvp_api_quota.used + 1
                WHERE mvp_api_quota.used < :limit
                RETURNING used
            """), {"scope": scope, "limit": limit}).scalar()
            if used is None:
                storage.rollback()
                return False
        storage.commit()
    return True


@app.middleware("http")
async def private_mvp_backend(request: Request, call_next):
    if os.getenv("MVP_PUBLIC_DEPLOYMENT") == "true":
        if not demo_ledger_enabled():
            return JSONResponse(status_code=503, content={"detail": "Base de demostración no configurada"},
                                headers={"Cache-Control": "no-store"})
        token = os.getenv("MVP_API_TOKEN", "")
        candidate = request.headers.get("authorization", "")
        if len(token) < 32 or not candidate.startswith("Bearer ") \
                or not compare_digest(candidate.removeprefix("Bearer "), token):
            return JSONResponse(status_code=401, content={"detail": "No autorizado"},
                                headers={"Cache-Control": "no-store"})
        try:
            if not await run_in_threadpool(reserve_public_mvp_api_call, request.method):
                return JSONResponse(status_code=429, content={"detail": "Límite diario de la demo alcanzado"},
                                    headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse(status_code=503, content={"detail": "Protección de la demo no disponible"},
                                headers={"Cache-Control": "no-store"})
    return await call_next(request)


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception):
    import logging
    logging.getLogger(__name__).exception("Unhandled API error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})
