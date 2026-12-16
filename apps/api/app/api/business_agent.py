"""Experimental, authenticated channel-independent conversation endpoint."""

from hmac import compare_digest
import os
import json
import logging
import re
import sqlite3

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.mvp_source import demo_ledger_enabled
from app.core.db import get_db
from app.core.db import SessionLocal
from app.schemas.business_agent import BusinessAgentRequest, BusinessAgentResponse
from app.services.business_agent import (AgentLimitError, AgentProviderError,
                                         reservation_tokens, run_business_agent)
from app.services.business_agent_conversations import conversations
from app.services.business_analytics import BusinessAnalyticsSource, PosBusinessAnalytics
from app.services.business_channel_access import QuotaExceeded, SharedQuota, verify_identity


router = APIRouter(prefix="/agent", tags=["experimental-business-agent"])
logger = logging.getLogger(__name__)


def _env_limit(name: str, default: int) -> int:
    """Daily AI cap from the environment (raise it for a live demo without a deploy); bad values keep the default."""
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def reserve_public_mvp_ai_call(session_id: str | None) -> None:
    """Persistent cap for paid model calls, shared by all Vercel instances."""
    if os.getenv("MVP_PUBLIC_DEPLOYMENT") != "true":
        return
    if not session_id:
        raise HTTPException(401, "Sesión requerida")
    _reserve_public_quota((("global", _env_limit("MVP_AI_DAILY_LIMIT", 30)),
                           (f"session:{session_id}", _env_limit("MVP_AI_SESSION_DAILY_LIMIT", 10))))


def reserve_public_mvp_ai_request(session_id: str | None) -> None:
    """Bound local and model reads against the public Neon database."""
    if os.getenv("MVP_PUBLIC_DEPLOYMENT") != "true":
        return
    if not session_id:
        raise HTTPException(401, "Sesión requerida")
    _reserve_public_quota((("request:global", _env_limit("MVP_AI_REQUEST_DAILY_LIMIT", 300)),
                           (f"request:session:{session_id}", _env_limit("MVP_AI_REQUEST_SESSION_DAILY_LIMIT", 100))))


def _reserve_public_quota(scopes: tuple[tuple[str, int], ...]) -> None:
    with SessionLocal() as storage:
        for scope, limit in scopes:
            used = storage.execute(text("""
                INSERT INTO mvp_ai_quota (day, scope, used)
                VALUES ((now() AT TIME ZONE 'America/Bogota')::date, :scope, 1)
                ON CONFLICT (day, scope) DO UPDATE SET used = mvp_ai_quota.used + 1
                WHERE mvp_ai_quota.used < :limit
                RETURNING used
            """), {"scope": scope, "limit": limit}).scalar()
            if used is None:
                storage.rollback()
                raise HTTPException(429, "Límite diario de consultas de IA alcanzado")
        storage.commit()
LIMIT_MESSAGES = {
    "turns": "El agente alcanzó el máximo de turnos del modelo. Divide el informe en partes.",
    "tools": "El agente alcanzó el máximo de consultas analíticas. Acota los indicadores solicitados.",
    "tokens": "La consulta alcanzó el presupuesto de tokens. Reduce el contexto o inicia una conversación nueva.",
    "timeout": "La consulta tardó más que el tiempo permitido. Prueba un período más corto.",
    "history": "El contexto conversacional es demasiado largo. Inicia una conversación nueva.",
}


def require_agent_auth(authorization: str | None = Header(default=None)) -> None:
    if not settings.business_agent_enabled:
        raise HTTPException(404, "No disponible")
    token = settings.business_agent_access_token
    if len(token) < 32:
        raise HTTPException(503, "Agente no configurado")
    candidate = authorization.removeprefix("Bearer ") if authorization else ""
    if not authorization or not authorization.startswith("Bearer ") or not compare_digest(candidate, token):
        raise HTTPException(401, "No autorizado", headers={"WWW-Authenticate": "Bearer"})


def readonly_analytics_source():
    """Require a distinct PostgreSQL role with no write grants, plus read-only transaction."""
    raw_url = settings.business_agent_database_url
    if not raw_url or raw_url == settings.database_url:
        raise HTTPException(503, "Base de lectura no configurada")
    try:
        if make_url(raw_url).drivername != "postgresql+psycopg":
            raise ValueError("PostgreSQL requerido")
        engine = create_engine(raw_url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    except Exception as exc:
        raise HTTPException(503, "Base de lectura no configurada") from exc
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            connection.execute(text("SET LOCAL statement_timeout = '5000ms'"))
            privileged = connection.scalar(text("""
                SELECT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)
                    OR has_database_privilege(current_user, current_database(), 'CREATE')
                    OR has_schema_privilege(current_user, 'public', 'CREATE')
                    OR EXISTS (
                        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
                          AND ((c.relkind IN ('r', 'p') AND (
                                  has_table_privilege(current_user, c.oid, 'INSERT')
                               OR has_table_privilege(current_user, c.oid, 'UPDATE')
                               OR has_table_privilege(current_user, c.oid, 'DELETE')
                               OR has_table_privilege(current_user, c.oid, 'TRUNCATE')))
                            OR (c.relkind = 'S' AND has_sequence_privilege(current_user, c.oid, 'UPDATE')))
                    )
            """))
            if privileged:
                raise HTTPException(503, "El rol analitico requiere permisos de solo lectura")
            try:
                with Session(bind=connection, autoflush=False) as db:
                    yield PosBusinessAnalytics(db)
            finally:
                transaction.rollback()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Base de lectura no disponible") from exc
    finally:
        engine.dispose()


def get_agent_source(_: None = Depends(require_agent_auth)):
    yield from readonly_analytics_source()


@router.post("/horizon-chat", response_model=BusinessAgentResponse)
async def horizon_chat(body: BusinessAgentRequest,
                       db: Session = Depends(get_db),
                       x_conversation_session: str | None = Header(default=None)):
    """Private scenario route. All queries run in a read-only Horizonte transaction."""
    if not demo_ledger_enabled():
        raise HTTPException(404, "No disponible")
    if x_conversation_session is not None and not re.fullmatch(r"[a-f0-9]{64}", x_conversation_session):
        raise HTTPException(400, "Sesion de conversacion invalida")
    reserve_public_mvp_ai_request(x_conversation_session)
    db.execute(text("SET TRANSACTION READ ONLY"))
    analytics = PosBusinessAnalytics(db)
    before_provider = lambda: reserve_public_mvp_ai_call(x_conversation_session)
    try:
        if x_conversation_session:
            return await conversations.run("supermercado_horizonte", x_conversation_session,
                                           body.question.strip(), analytics,
                                           before_provider=before_provider)
        return await run_business_agent(body.question.strip(), analytics,
                                        before_provider=before_provider)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        logger.warning("horizon_agent_fallback reason=daily_quota")
        return _local_horizon_answer(body.question.strip(), analytics,
            "Se alcanzó el límite diario del modelo externo; esta respuesta se calculó localmente.")
    except (AgentProviderError, AgentLimitError) as exc:
        logger.warning("horizon_agent_fallback reason=%s", type(exc).__name__)
        return _local_horizon_answer(body.question.strip(), analytics,
            "El modelo externo no estuvo disponible; esta respuesta se calculó localmente.")


def _local_horizon_answer(question: str, analytics: BusinessAnalyticsSource,
                          reason: str) -> BusinessAgentResponse:
    from app.services.horizon_advisor import advise_horizon
    local = advise_horizon(question, analytics)
    local.model_mode = "local_fallback"
    local.limitations.append(reason)
    return local


@router.post("/chat", response_model=BusinessAgentResponse)
async def chat(body: BusinessAgentRequest,
               _: None = Depends(require_agent_auth),
               analytics: BusinessAnalyticsSource = Depends(get_agent_source),
               x_conversation_session: str | None = Header(default=None),
               x_agent_identity: str | None = Header(default=None)):
    if not settings.business_agent_openai_api_key and not (
            settings.business_agent_use_receipt_ai_key and settings.receipt_ai_openai_api_key):
        raise HTTPException(503, "Modelo no configurado")
    if x_conversation_session is not None and not re.fullmatch(r"[a-f0-9]{64}", x_conversation_session):
        raise HTTPException(400, "Sesion de conversacion invalida")
    identity = None
    quota = None
    reservation = None
    if settings.business_agent_shared_quota_enabled:
        try:
            allowed = json.loads(settings.business_agent_allowed_users_json)
            if (not isinstance(allowed, list) or len(allowed) > 100
                    or not all(isinstance(user, str) and user != "*" for user in allowed)
                    or not settings.business_agent_business_id or not settings.business_agent_quota_db_path):
                raise ValueError("Invalid channel configuration")
            identity = verify_identity(x_agent_identity, settings.business_agent_access_token,
                settings.business_agent_business_id, set(allowed))
            if identity is None:
                raise HTTPException(403, "Identidad del canal no autorizada")
            if x_conversation_session is None:
                raise HTTPException(400, "Sesion de conversacion requerida")
            quota = SharedQuota(settings.business_agent_quota_db_path)
            reservation = quota.reserve(identity, reservation_tokens(body.question),
                user_requests=settings.business_agent_user_daily_requests,
                business_requests=settings.business_agent_business_daily_requests,
                user_tokens=settings.business_agent_user_daily_tokens,
                business_tokens=settings.business_agent_business_daily_tokens)
        except QuotaExceeded as exc:
            message = ("Límite diario de consultas alcanzado para este usuario o negocio."
                       if exc.kind == "requests" else
                       "Presupuesto diario de tokens alcanzado para este usuario o negocio.")
            raise HTTPException(429, {"code": "daily_" + exc.kind, "message": message}) from exc
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "Control de canales no configurado") from exc
    try:
        if x_conversation_session is not None:
            result = await conversations.run(
                f"{identity.business_id}:{identity.user_id}" if identity else "comprefacil_pos",
                x_conversation_session, body.question.strip(), analytics)
        else:
            result = await run_business_agent(body.question.strip(), analytics)
        if identity and quota and reservation:
            quota.settle(identity, reservation, result.usage.total_tokens)
        return result
    except AgentLimitError as exc:
        logger.info("business_agent_limit reason=%s", exc.reason)
        raise HTTPException(429, {"code": exc.reason,
            "message": LIMIT_MESSAGES.get(exc.reason, "La consulta alcanzó un límite de ejecución.")}) from exc
    except AgentProviderError as exc:
        raise HTTPException(502, "El proveedor de IA no esta disponible") from exc
    except RuntimeError as exc:
        logger.info("business_agent_limit reason=capacity")
        raise HTTPException(429, {"code": "capacity",
            "message": "Hay demasiadas conversaciones activas. Intenta nuevamente en unos minutos."}) from exc
