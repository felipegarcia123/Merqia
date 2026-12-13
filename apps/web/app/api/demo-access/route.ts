import { NextRequest, NextResponse } from "next/server";
import { DEMO_COOKIE, createDemoAccess, demoAccessCodeValid, demoAccessEnabled, demoModeEnabled, originalLocalAutoAccessEnabled } from "@/lib/demoAccess";

export const runtime = "nodejs";
const headers = { "Cache-Control": "no-store" };

export async function POST(request: NextRequest) {
  if (demoModeEnabled()) return NextResponse.json({ error: "No disponible en modo demo." }, { status: 404, headers });
  if (originalLocalAutoAccessEnabled()) return NextResponse.json({ error: "El acceso local se abre desde el script de inicio." }, { status: 404, headers });
  if (!demoAccessEnabled()) return NextResponse.json({ error: "No disponible." }, { status: 404, headers });
  const origin = request.headers.get("origin");
  if (!origin || new URL(origin).host !== request.headers.get("host")) {
    return NextResponse.json({ error: "Origen no permitido." }, { status: 403, headers });
  }
  const body: unknown = await request.json().catch(() => null);
  const code = body && typeof body === "object" && "code" in body ? (body as { code: unknown }).code : null;
  if (typeof code !== "string" || code.length > 200 || !demoAccessCodeValid(code)) {
    return NextResponse.json({ error: "Código de acceso incorrecto." }, { status: 401, headers });
  }
  const response = NextResponse.json({ ok: true }, { headers });
  const forwarded = request.headers.get("x-forwarded-proto");
  const secure = forwarded === "https" || request.nextUrl.protocol === "https:";
  response.cookies.set(DEMO_COOKIE, createDemoAccess(), {
    httpOnly: true, sameSite: "strict", secure, path: "/", maxAge: 60 * 60 * 8,
  });
  return response;
}

export async function DELETE(request: NextRequest) {
  const response = NextResponse.json({ ok: true }, { headers });
  response.cookies.set(DEMO_COOKIE, "", { httpOnly: true, sameSite: "strict", path: "/", maxAge: 0 });
  return response;
}
