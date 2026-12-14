import { NextRequest, NextResponse } from "next/server";
import { DEMO_COOKIE, originalLocalAutoAccessEnabled, originalLocalRequestAllowed, originalProtectedEdgeRequest, validDemoAccess } from "@/lib/demoAccess";

export const runtime = "nodejs";
const noStore = { "Cache-Control": "no-store" };

function authorized(request: NextRequest) {
  return (process.env.MVP_PUBLIC_DEPLOYMENT === "true"
      && process.env.MVP_PUBLIC_ACCESS === "true"
      && process.env.MVP_SINGLE_STORE_ENABLED === "true")
    || (process.env.DEMO_ACCESS_ENABLED === "true"
      && (!originalLocalAutoAccessEnabled() || originalLocalRequestAllowed(request) || originalProtectedEdgeRequest(request))
      && (originalProtectedEdgeRequest(request) || validDemoAccess(request.cookies.get(DEMO_COOKIE)?.value)));
}

export async function GET(request: NextRequest) {
  if (!authorized(request)) return NextResponse.json({ error: "Acceso requerido" }, { status: 403, headers: noStore });
  if (process.env.MVP_SINGLE_STORE_ENABLED === "true") return NextResponse.json({ scenario: "horizonte" }, { headers: noStore });
  return NextResponse.json({ scenario: request.cookies.get("cf_scenario")?.value === "horizonte" ? "horizonte" : "original" }, { headers: noStore });
}

export async function POST(request: NextRequest) {
  if (!authorized(request)) return NextResponse.json({ error: "Acceso requerido" }, { status: 403, headers: noStore });
  if (process.env.MVP_SINGLE_STORE_ENABLED === "true") return NextResponse.json({ error: "Existe un único negocio." }, { status: 410, headers: noStore });
  const origin = request.headers.get("origin");
  if (!origin || new URL(origin).host !== request.headers.get("host")) {
    return NextResponse.json({ error: "Origen no permitido" }, { status: 403, headers: noStore });
  }
  const body = await request.json().catch(() => null);
  if (body?.scenario !== "original" && body?.scenario !== "horizonte") {
    return NextResponse.json({ error: "Escenario inválido" }, { status: 400, headers: noStore });
  }
  const response = NextResponse.json({ scenario: body.scenario }, { headers: noStore });
  response.cookies.set("cf_scenario", body.scenario, {
    httpOnly: true, sameSite: "strict", secure: originalProtectedEdgeRequest(request), path: "/", maxAge: 60 * 60 * 24 * 30,
  });
  return response;
}
