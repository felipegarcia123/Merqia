import { NextRequest, NextResponse } from "next/server";
import { isAgentReply } from "@/lib/businessAi";
import { AI_COOKIE, aiActorForSession, aiConfig, channelIdentity, conversationSession, createAiSession, demoActor, horizonAiRequest, noStoreHeaders, sameOrigin, secureAiSessionCookie, validAiSession } from "@/lib/businessAiServer";
import { demoModeEnabled } from "@/lib/demoAccess";

export const runtime = "nodejs";

export async function POST(request: NextRequest) {
  const config = aiConfig();
  if (horizonAiRequest(request)) {
    if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
    const cookie = request.cookies.get(AI_COOKIE)?.value;
    const sessionCookie = validAiSession(cookie, config.sessionSecret)
      ? cookie! : createAiSession(config.sessionSecret);
    const body: unknown = await request.json().catch(() => null);
    const question = body && typeof body === "object" && "question" in body ? (body as { question: unknown }).question : null;
    if (typeof question !== "string" || question.trim().length < 3 || question.length > 600)
      return NextResponse.json({ error: "Escribe una consulta de 3 a 600 caracteres." }, { status: 400, headers: noStoreHeaders });
    try {
      const base = process.env.MVP_BACKEND_URL
        ? `${process.env.MVP_BACKEND_URL.replace(/\/+$/, "")}/api/v1` : process.env.HORIZON_API_PROXY_URL;
      const upstream = await fetch(`${base}/agent/horizon-chat`, {
        method: "POST", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(45000),
        headers: { "Content-Type": "application/json",
          ...(process.env.MVP_SINGLE_STORE_ENABLED === "true" && process.env.MVP_API_TOKEN
            ? { Authorization: `Bearer ${process.env.MVP_API_TOKEN}` } : {}),
          "X-Conversation-Session": conversationSession(sessionCookie, config.sessionSecret) },
        body: JSON.stringify({ question: question.trim() }),
      });
      if (!upstream.ok) {
        const failure: unknown = await upstream.json().catch(() => null);
        const detail = failure && typeof failure === "object" && "detail" in failure ? failure.detail : null;
        return NextResponse.json({ error: typeof detail === "string" ? detail : "No se pudo analizar la consulta." },
          { status: upstream.status, headers: noStoreHeaders });
      }
      const answer: unknown = await upstream.json();
      if (!isAgentReply(answer)) throw new Error("Invalid agent response");
      const response = NextResponse.json(answer, { headers: noStoreHeaders });
      if (sessionCookie !== cookie) response.cookies.set(AI_COOKIE, sessionCookie, {
        httpOnly: true, sameSite: "strict", secure: secureAiSessionCookie(request),
        path: "/api/business-ai", maxAge: 60 * 60 * 8,
      });
      return response;
    } catch {
      return NextResponse.json({ error: "No se pudo conectar con el análisis local de Horizonte." },
        { status: 502, headers: noStoreHeaders });
    }
  }
  if (!config.enabled) return NextResponse.json({ error: "Comprefácil AI no está disponible." }, { status: 404, headers: noStoreHeaders });
  if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
  const demoMode = demoModeEnabled();
  const cookie = request.cookies.get(AI_COOKIE)?.value;
  if (!demoMode && !validAiSession(cookie, config.sessionSecret)) {
    return NextResponse.json({ error: "La sesión de Comprefácil AI terminó. Ingresa de nuevo." }, { status: 401, headers: noStoreHeaders });
  }
  const actor = demoMode ? demoActor(config) : config.sharedQuotaEnabled ? aiActorForSession(cookie, config) : null;
  if (demoMode && !actor) return NextResponse.json({ error: "Actor demo no configurado." }, { status: 503, headers: noStoreHeaders });
  if (config.sharedQuotaEnabled && !actor) {
    return NextResponse.json({ error: "Ingresa con tu código personal para consultar el negocio." },
      { status: 403, headers: noStoreHeaders });
  }
  const sessionCookie = demoMode && !aiActorForSession(cookie, config)
    ? createAiSession(config.sessionSecret, Date.now(), actor!.id) : cookie!;
  const body: unknown = await request.json().catch(() => null);
  const question = body && typeof body === "object" && "question" in body ? (body as { question: unknown }).question : null;
  if (typeof question !== "string" || question.trim().length < 3 || question.length > 600) {
    return NextResponse.json({ error: "Escribe una consulta de 3 a 600 caracteres." }, { status: 400, headers: noStoreHeaders });
  }
  try {
    const upstream = await fetch(config.backendUrl, {
      method: "POST", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(45000),
      headers: { "Authorization": `Bearer ${config.backendToken}`, "Content-Type": "application/json",
        "X-Conversation-Session": conversationSession(sessionCookie, config.sessionSecret),
        ...(actor ? { "X-Agent-Identity": channelIdentity(actor, config.backendToken) } : {}) },
      body: JSON.stringify({ question: question.trim() }),
    });
    if (!upstream.ok) {
      const failure: unknown = await upstream.json().catch(() => null);
      const detail = failure && typeof failure === "object" && "detail" in failure ? failure.detail : null;
      const specific = detail && typeof detail === "object" && "message" in detail
        && typeof detail.message === "string" ? detail.message : null;
      const message = upstream.status === 429 ? specific || "La consulta alcanzó un límite de ejecución."
        : upstream.status === 401 || upstream.status === 503 ? "Comprefácil AI no está configurado para responder ahora."
        : "No se pudo completar la consulta. Intenta nuevamente.";
      return NextResponse.json({ error: message }, { status: upstream.status === 429 ? 429 : 502, headers: noStoreHeaders });
    }
    const answer: unknown = await upstream.json();
    if (!isAgentReply(answer)) throw new Error("Invalid agent response");
    const response = NextResponse.json({ answer: answer.answer, tools_used: answer.tools_used,
      periods: answer.periods, limitations: answer.limitations, usage: answer.usage,
      duration_ms: answer.duration_ms }, { headers: noStoreHeaders });
    if (demoMode && sessionCookie !== cookie) response.cookies.set(AI_COOKIE, sessionCookie, {
      httpOnly: true, sameSite: "strict", secure: secureAiSessionCookie(request),
      path: "/api/business-ai", maxAge: 60 * 60 * 8,
    });
    return response;
  } catch (error) {
    const timeout = error instanceof Error && error.name === "TimeoutError";
    return NextResponse.json({ error: timeout
      ? "La consulta tardó más de 45 segundos. Prueba un período más corto."
      : "No se pudo conectar con Comprefácil AI. Intenta nuevamente." },
      { status: timeout ? 504 : 502, headers: noStoreHeaders });
  }
}
