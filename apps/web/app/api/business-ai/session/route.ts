import { NextRequest, NextResponse } from "next/server";
import { AI_COOKIE, aiActorForCode, aiActorForSession, aiConfig, createAiSession, demoActor, horizonAiRequest, noStoreHeaders, safeEqual, sameOrigin, secureAiSessionCookie, validAiSession } from "@/lib/businessAiServer";
import { demoModeEnabled } from "@/lib/demoAccess";

export const runtime = "nodejs";

export function GET(request: NextRequest) {
  const config = aiConfig();
  const cookie = request.cookies.get(AI_COOKIE)?.value;
  if (horizonAiRequest(request)) {
    const response = NextResponse.json({ enabled: true, authenticated: true,
      notifications_enabled: false, demo_mode: false, scenario: "horizonte" }, { headers: noStoreHeaders });
    if (!validAiSession(cookie, config.sessionSecret)) response.cookies.set(AI_COOKIE,
      createAiSession(config.sessionSecret), { httpOnly: true, sameSite: "strict",
        secure: secureAiSessionCookie(request), path: "/api/business-ai", maxAge: 60 * 60 * 8 });
    return response;
  }
  if (demoModeEnabled()) {
    const actor = demoActor(config);
    if (!config.enabled || !actor) return NextResponse.json({ enabled: false, authenticated: false,
      notifications_enabled: false, demo_mode: true }, { headers: noStoreHeaders });
    const response = NextResponse.json({ enabled: true, authenticated: true,
      notifications_enabled: config.notificationsEnabled, demo_mode: true }, { headers: noStoreHeaders });
    if (!aiActorForSession(cookie, config)) {
      response.cookies.set(AI_COOKIE, createAiSession(config.sessionSecret, Date.now(), actor.id), {
        httpOnly: true, sameSite: "strict", secure: secureAiSessionCookie(request),
        path: "/api/business-ai", maxAge: 60 * 60 * 8,
      });
    }
    return response;
  }
  return NextResponse.json({ enabled: config.enabled, authenticated: config.enabled
    && validAiSession(cookie, config.sessionSecret),
    notifications_enabled: config.notificationsEnabled && !!aiActorForSession(cookie, config) }, { headers: noStoreHeaders });
}

export async function POST(request: NextRequest) {
  if (demoModeEnabled()) return NextResponse.json({ error: "No se requiere código en modo demo." }, { status: 404, headers: noStoreHeaders });
  const config = aiConfig();
  if (!config.enabled) return NextResponse.json({ error: "Comprefácil AI no está disponible." }, { status: 404, headers: noStoreHeaders });
  if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
  const body: unknown = await request.json().catch(() => null);
  const code = body && typeof body === "object" && "code" in body ? (body as { code: unknown }).code : null;
  const actor = typeof code === "string" ? aiActorForCode(code, config) : null;
  if (typeof code !== "string" || code.length > 200 || (!actor && !safeEqual(code, config.code))) {
    return NextResponse.json({ error: "Código de acceso incorrecto." }, { status: 401, headers: noStoreHeaders });
  }
  const response = NextResponse.json({ authenticated: true, notifications_enabled: config.notificationsEnabled && !!actor }, { headers: noStoreHeaders });
  response.cookies.set(AI_COOKIE, createAiSession(config.sessionSecret, Date.now(), actor?.id), {
    httpOnly: true, sameSite: "strict",
    secure: secureAiSessionCookie(request),
    path: "/api/business-ai", maxAge: 60 * 60 * 8,
  });
  return response;
}

export function PATCH(request: NextRequest) {
  const config = aiConfig();
  if (horizonAiRequest(request)) {
    if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
    const response = NextResponse.json({ reset: true, notifications_enabled: false }, { headers: noStoreHeaders });
    response.cookies.set(AI_COOKIE, createAiSession(config.sessionSecret), { httpOnly: true,
      sameSite: "strict", secure: secureAiSessionCookie(request), path: "/api/business-ai",
      maxAge: 60 * 60 * 8 });
    return response;
  }
  if (!config.enabled) return NextResponse.json({ error: "Comprefácil AI no está disponible." }, { status: 404, headers: noStoreHeaders });
  if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
  if (demoModeEnabled()) {
    const actor = demoActor(config);
    if (!actor) return NextResponse.json({ error: "Actor demo no configurado." }, { status: 503, headers: noStoreHeaders });
    const response = NextResponse.json({ reset: true, notifications_enabled: config.notificationsEnabled }, { headers: noStoreHeaders });
    response.cookies.set(AI_COOKIE, createAiSession(config.sessionSecret, Date.now(), actor.id), {
      httpOnly: true, sameSite: "strict", secure: secureAiSessionCookie(request),
      path: "/api/business-ai", maxAge: 60 * 60 * 8,
    });
    return response;
  }
  const cookie = request.cookies.get(AI_COOKIE)?.value;
  if (!validAiSession(cookie, config.sessionSecret)) {
    return NextResponse.json({ error: "La sesión terminó. Ingresa de nuevo." }, { status: 401, headers: noStoreHeaders });
  }
  const actor = aiActorForSession(cookie, config);
  const response = NextResponse.json({ reset: true, notifications_enabled: config.notificationsEnabled && !!actor }, { headers: noStoreHeaders });
  response.cookies.set(AI_COOKIE, createAiSession(config.sessionSecret, Date.now(), actor?.id), {
    httpOnly: true, sameSite: "strict",
    secure: secureAiSessionCookie(request),
    path: "/api/business-ai", maxAge: 60 * 60 * 8,
  });
  return response;
}

export function DELETE(request: NextRequest) {
  if (demoModeEnabled()) return NextResponse.json({ error: "No se requiere cerrar acceso en modo demo." }, { status: 404, headers: noStoreHeaders });
  if (!sameOrigin(request)) return NextResponse.json({ error: "Solicitud no permitida." }, { status: 403, headers: noStoreHeaders });
  const response = NextResponse.json({ authenticated: false }, { headers: noStoreHeaders });
  response.cookies.set(AI_COOKIE, "", { httpOnly: true, sameSite: "strict", path: "/api/business-ai", maxAge: 0 });
  return response;
}
