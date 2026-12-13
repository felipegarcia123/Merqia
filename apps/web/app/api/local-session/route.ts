import { NextRequest, NextResponse } from "next/server";
import { DEMO_COOKIE, createDemoAccess, originalLocalRequestAllowed, validOriginalLocalTicket } from "@/lib/demoAccess";

export const runtime = "nodejs";

export function GET(request: NextRequest) {
  if (!originalLocalRequestAllowed(request)
      || !validOriginalLocalTicket(request.nextUrl.searchParams.get("ticket"))) {
    return NextResponse.json({ error: "Acceso local no autorizado." }, { status: 403,
      headers: { "Cache-Control": "no-store" } });
  }
  const response = NextResponse.redirect(new URL("/", request.url));
  response.headers.set("Cache-Control", "no-store");
  response.headers.set("Referrer-Policy", "no-referrer");
  response.cookies.set(DEMO_COOKIE, createDemoAccess(), {
    httpOnly: true, sameSite: "strict", secure: false, path: "/", maxAge: 60 * 60 * 8,
  });
  return response;
}
