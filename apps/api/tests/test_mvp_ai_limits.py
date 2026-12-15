from app.api.business_agent import _env_limit


def test_env_limit_defaults_when_unset_or_invalid(monkeypatch):
    monkeypatch.delenv("MVP_AI_DAILY_LIMIT", raising=False)
    assert _env_limit("MVP_AI_DAILY_LIMIT", 30) == 30
    for bad in ("", "abc", "0", "-4"):
        monkeypatch.setenv("MVP_AI_DAILY_LIMIT", bad)
        assert _env_limit("MVP_AI_DAILY_LIMIT", 30) == 30


def test_env_limit_reads_positive_value(monkeypatch):
    monkeypatch.setenv("MVP_AI_SESSION_DAILY_LIMIT", "60")
    assert _env_limit("MVP_AI_SESSION_DAILY_LIMIT", 10) == 60


def _horizon_call(monkeypatch, reserve, run_agent=None):
    import asyncio
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.api import business_agent as api
    from app.schemas.business_agent import BusinessAgentRequest
    from app.services import horizon_advisor

    calls = {"local": 0, "model": 0}

    def fake_local(question, analytics, history=None):
        calls["local"] += 1
        return SimpleNamespace(model_mode="local", limitations=[], answer="local")

    async def fake_model(question, analytics, history=None):
        calls["model"] += 1
        return SimpleNamespace(model_mode="gpt-5.4-mini", limitations=[], answer="modelo")

    monkeypatch.setattr(api, "demo_ledger_enabled", lambda: True)
    monkeypatch.setattr(api, "reserve_public_mvp_ai_call", reserve)
    monkeypatch.setattr(api, "PosBusinessAnalytics", lambda db: object())
    monkeypatch.setattr(api, "run_business_agent", run_agent or fake_model)
    monkeypatch.setattr(horizon_advisor, "advise_horizon", fake_local)
    db = SimpleNamespace(execute=lambda *args, **kwargs: None)
    body = BusinessAgentRequest(question="¿Cuánto vendí en los últimos 60 días?")
    return asyncio.run(api.horizon_chat(body, db=db, x_conversation_session=None)), calls, HTTPException


def test_daily_quota_answers_locally_instead_of_429(monkeypatch):
    from fastapi import HTTPException

    def exhausted(session_id):
        raise HTTPException(429, "Límite diario de consultas de IA alcanzado")

    answer, calls, _ = _horizon_call(monkeypatch, exhausted)
    assert calls == {"local": 1, "model": 0}
    assert answer.model_mode == "local_fallback"
    assert any("límite diario" in item for item in answer.limitations)


def test_quota_available_still_uses_the_model(monkeypatch):
    answer, calls, _ = _horizon_call(monkeypatch, lambda session_id: None)
    assert calls == {"local": 0, "model": 1}
    assert answer.answer == "modelo"


def test_other_quota_errors_are_not_swallowed(monkeypatch):
    import pytest
    from fastapi import HTTPException

    def no_session(session_id):
        raise HTTPException(401, "Sesión requerida")

    with pytest.raises(HTTPException) as caught:
        _horizon_call(monkeypatch, no_session)
    assert caught.value.status_code == 401
