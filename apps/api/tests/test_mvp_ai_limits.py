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
