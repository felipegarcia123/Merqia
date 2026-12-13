/** One bounded live request through the same Next.js routes used by the app. */
import { createHmac, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const origin = 'http://localhost:3001';
const env = readFileSync(resolve(import.meta.dirname, '../../../.env.original-local'), 'utf8');
const secret = env.split(/\r?\n/).find(line => line.startsWith('ORIGINAL_SESSION_SECRET='))?.split('=', 2)[1];
if (!secret || secret.length < 32) throw new Error('Sesión local no configurada');
const issued = Math.floor(Date.now() / 1000);
const nonce = randomBytes(24).toString('hex');
const payload = `local-start.${issued}.${nonce}`;
const ticket = `${issued}.${nonce}.${createHmac('sha256', secret).update(payload).digest('hex')}`;
const login = await fetch(`${origin}/api/local-session?ticket=${ticket}`, { redirect: 'manual' });
if (login.status !== 307) throw new Error(`Acceso local HTTP ${login.status}`);
const cookie = login.headers.get('set-cookie')?.split(';')[0];
if (!cookie) throw new Error('No se recibió sesión local');
const session = await fetch(`${origin}/api/business-ai/session`, { headers: { Cookie: cookie } });
const state = await session.json();
if (!session.ok || !state.enabled || !state.authenticated)
  throw new Error(`Chat no disponible: HTTP ${session.status}`);
const response = await fetch(`${origin}/api/business-ai/chat`, {
  method: 'POST', headers: { Cookie: cookie, Origin: origin, 'Content-Type': 'application/json' },
  body: JSON.stringify({ question: '¿Cuál fue la utilidad bruta en los 60 días de demostración?' }),
  signal: AbortSignal.timeout(45000),
});
const answer = await response.json();
if (!response.ok) throw new Error(`Chat HTTP ${response.status}: ${answer.error ?? 'sin detalle'}`);
const matched = answer.answer?.replace(/\D/g, '').includes('36459863');
const cost = (answer.usage.input_tokens * .75 + answer.usage.output_tokens * 4.5) / 1_000_000;
console.log(JSON.stringify({ http: response.status, model_mode: answer.model_mode,
  tools: answer.tools_used, expected_fact: matched,
  tokens: answer.usage, duration_ms: answer.duration_ms, estimated_usd: cost }));
if (!matched) console.log(JSON.stringify({ answer: answer.answer }));
if (answer.model_mode !== 'gpt-5.4-mini' || !matched
    || answer.tools_used?.join() !== 'get_synthetic_aggregate_insights') process.exitCode = 1;
