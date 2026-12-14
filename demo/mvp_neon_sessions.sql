-- Run only against the dedicated, sanitized Neon demonstration database.
CREATE TABLE IF NOT EXISTS agent_conversation_sessions (
  business_id text NOT NULL,
  session_id char(64) NOT NULL,
  expires_at timestamptz NOT NULL,
  messages jsonb NOT NULL DEFAULT '[]'::jsonb,
  PRIMARY KEY (business_id, session_id)
);
CREATE INDEX IF NOT EXISTS ix_agent_conversation_sessions_expiry
  ON agent_conversation_sessions (expires_at);

CREATE TABLE IF NOT EXISTS mvp_ai_quota (
  day date NOT NULL,
  scope text NOT NULL,
  used integer NOT NULL CHECK (used >= 0),
  PRIMARY KEY (day, scope)
);

CREATE TABLE IF NOT EXISTS mvp_api_quota (
  day date NOT NULL,
  scope text NOT NULL,
  used integer NOT NULL CHECK (used >= 0),
  PRIMARY KEY (day, scope)
);
