import { NextRequest, NextResponse } from "next/server";
import { DEMO_COOKIE, demoModeEnabled, originalLocalAutoAccessEnabled, originalLocalRequestAllowed, originalProtectedEdgeRequest, validDemoAccess } from "@/lib/demoAccess";

export const runtime = "nodejs";
const noStore = { "Cache-Control": "no-store" };

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const unified = process.env.MVP_SINGLE_STORE_ENABLED === "true";
  const publicDemo = unified && process.env.MVP_PUBLIC_DEPLOYMENT === "true"
    && process.env.MVP_PUBLIC_ACCESS === "true";
  const scenario = unified ? "horizonte" : request.cookies.get("cf_scenario")?.value === "horizonte" ? "horizonte" : "original";
  const base = unified && process.env.MVP_BACKEND_URL
    ? `${process.env.MVP_BACKEND_URL.replace(/\/+$/, "")}/api/v1`
    : scenario === "horizonte" ? process.env.HORIZON_API_PROXY_URL : process.env.DEMO_API_PROXY_URL;
  const demoMode = demoModeEnabled();
  const expected = scenario === "horizonte" ? "http://horizon_api:8000/api/v1" : "http://api:8000/api/v1";
  if (process.env.MVP_PUBLIC_DEPLOYMENT === "true"
      && (!process.env.MVP_BACKEND_URL || (process.env.MVP_API_TOKEN ?? "").length < 32)) {
    return NextResponse.json({ error: "Backend no configurado." }, { status: 503, headers: noStore });
  }
  if ((!publicDemo && !demoMode && process.env.DEMO_ACCESS_ENABLED !== "true") || (!unified && base !== expected)
      || (unified && (!base || (!process.env.MVP_BACKEND_URL && !base.startsWith("https://") && base !== expected)))) {
    return NextResponse.json({ error: "No disponible." }, { status: 404, headers: noStore });
  }
  const protectedEdge = originalProtectedEdgeRequest(request);
  if (originalLocalAutoAccessEnabled() && !originalLocalRequestAllowed(request) && !protectedEdge) {
    return NextResponse.json({ error: "Acceso local requerido." }, { status: 403, headers: noStore });
  }
  if (!publicDemo && !demoMode && !protectedEdge && !validDemoAccess(request.cookies.get(DEMO_COOKIE)?.value)) {
    return NextResponse.json({ error: "Acceso a la demo requerido." }, { status: 401, headers: noStore });
  }
  const { path } = await context.params;
  if (!path?.length || path.some(part => !/^[A-Za-z0-9_-]+$/.test(part))) {
    return NextResponse.json({ error: "Ruta inválida." }, { status: 400, headers: noStore });
  }
  if (!["GET", "HEAD"].includes(request.method)) {
    const origin = request.headers.get("origin");
    if (!origin || new URL(origin).host !== request.headers.get("host")) {
      return NextResponse.json({ error: "Origen no permitido." }, { status: 403, headers: noStore });
    }
  }
  const url = new URL(`${base}/${path.join("/")}`);
  url.search = request.nextUrl.search;
  const contentType = request.headers.get("content-type");
  const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer();
  if (body && body.byteLength > 12_000_000) {
    return NextResponse.json({ error: "Archivo demasiado grande." }, { status: 413, headers: noStore });
  }
  try {
    const upstream = await fetch(url, { method: request.method, body, cache: "no-store", redirect: "manual",
      signal: AbortSignal.timeout(30000), headers: { ...(contentType ? { "Content-Type": contentType } : {}),
        ...(unified && process.env.MVP_API_TOKEN ? { Authorization: `Bearer ${process.env.MVP_API_TOKEN}` } : {}),
        ...(request.headers.get("accept") ? { Accept: request.headers.get("accept")! } : {}) } });
    const responseHeaders = new Headers(noStore);
    for (const name of ["content-type", "content-disposition"]) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    return new NextResponse(request.method === "HEAD" ? null : upstream.body,
      { status: upstream.status, headers: responseHeaders });
  } catch {
    return NextResponse.json({ error: "No se pudo conectar con la demo." }, { status: 502, headers: noStore });
  }
}

export { forward as GET, forward as POST, forward as PUT, forward as PATCH,
  forward as DELETE, forward as HEAD };
