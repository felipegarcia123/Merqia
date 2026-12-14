import { NextRequest, NextResponse } from "next/server";
import { DEMO_COOKIE, demoAccessConfigured, demoAccessEnabled, demoModeEnabled, originalLocalAutoAccessEnabled, originalLocalRequestAllowed, originalProtectedEdgeRequest, validDemoAccess } from "@/lib/demoAccess";

export function proxy(request: NextRequest) {
  if (process.env.MVP_PUBLIC_DEPLOYMENT === "true") {
    if (process.env.MVP_PUBLIC_ACCESS !== "true"
        || process.env.MVP_SINGLE_STORE_ENABLED !== "true"
        || process.env.DEMO_MODE_ENABLED === "true"
        || originalLocalAutoAccessEnabled()
        || !process.env.MVP_BACKEND_URL
        || (process.env.MVP_API_TOKEN ?? "").length < 32
        || (process.env.BUSINESS_AI_SESSION_SECRET ?? "").length < 32) {
      return NextResponse.json({ error: "Demostración no configurada." }, { status: 503,
        headers: { "Cache-Control": "no-store" } });
    }
    if (request.nextUrl.pathname === "/demo-access")
      return NextResponse.redirect(new URL("/", request.url));
    if (request.nextUrl.pathname === "/api/demo-access")
      return NextResponse.json({ error: "No disponible." }, { status: 404 });
    return NextResponse.next();
  }
  if (process.env.DEMO_MODE_ENABLED === "true") {
    if (!demoModeEnabled()) return NextResponse.json({ error: "Modo demo mal configurado." }, { status: 503 });
    if (request.nextUrl.pathname === "/demo-access") return NextResponse.redirect(new URL("/", request.url));
    return NextResponse.next();
  }
  const protectedEdge = originalProtectedEdgeRequest(request);
  if (originalLocalAutoAccessEnabled() && !originalLocalRequestAllowed(request) && !protectedEdge) {
    return NextResponse.json({ error: "Acceso local requerido." }, { status: 403,
      headers: { "Cache-Control": "no-store" } });
  }
  if (!demoAccessEnabled()) return NextResponse.next();
  const path = request.nextUrl.pathname;
  if (protectedEdge) {
    if (path === "/demo-access") return NextResponse.redirect(new URL("/", request.url));
    return NextResponse.next();
  }
  if (path === "/demo-access" && originalLocalAutoAccessEnabled()
      && validDemoAccess(request.cookies.get(DEMO_COOKIE)?.value)) {
    return NextResponse.redirect(new URL("/", request.url));
  }
  // The access form and inert app assets must load before authentication.
  if (path === "/demo-access" || path === "/api/demo-access" || path === "/api/local-session"
      || path.startsWith("/_next/")
      || path.startsWith("/icons/") || path === "/manifest.webmanifest" || path === "/sw.js"
      || path === "/favicon.ico") return NextResponse.next();
  if (demoAccessConfigured() && validDemoAccess(request.cookies.get(DEMO_COOKIE)?.value)) return NextResponse.next();
  if (path.startsWith("/api/")) {
    return NextResponse.json({ error: "Acceso a la demo requerido." }, { status: 401,
      headers: { "Cache-Control": "no-store" } });
  }
  const url = new URL("/demo-access", request.url);
  return NextResponse.redirect(url);
}
