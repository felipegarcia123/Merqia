import "server-only";

import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import type { NextRequest } from "next/server";

export const DEMO_COOKIE = "cf_demo_access";
const SESSION_SECONDS = 60 * 60 * 8;

export function demoAccessEnabled(): boolean {
  return process.env.DEMO_ACCESS_ENABLED === "true";
}

export function originalLocalAutoAccessEnabled(): boolean {
  return process.env.ORIGINAL_LOCAL_AUTO_ACCESS === "true"
    && process.env.NEXT_PUBLIC_ORIGINAL_LOCAL_ENABLED === "true"
    && process.env.DEMO_MODE_ENABLED !== "true"
    && demoAccessEnabled()
    && process.env.DEMO_API_PROXY_URL === "http://api:8000/api/v1"
    && secret().length >= 32;
}

export function originalLocalRequestAllowed(request: NextRequest): boolean {
  if (!originalLocalAutoAccessEnabled()) return false;
  const host = request.headers.get("host");
  if (host !== "localhost:3001" && host !== "127.0.0.1:3001") return false;
  if (request.nextUrl.protocol !== "http:") return false;
  // Next supplies these headers for direct requests. A proxy chain or a
  // Cloudflare request must never be treated as local browser traffic.
  if (request.headers.get("x-forwarded-host") !== host
      || request.headers.get("x-forwarded-proto") !== "http"
      || request.headers.get("x-forwarded-for")?.includes(",")) return false;
  for (const name of ["forwarded", "cf-connecting-ip", "cf-ray", "cf-visitor",
    "cf-ipcountry", "true-client-ip"]) {
    if (request.headers.has(name)) return false;
  }
  return true;
}

export function originalProtectedEdgeRequest(request: NextRequest): boolean {
  if (!originalLocalAutoAccessEnabled()) return false;
  const edgeSecret = process.env.ORIGINAL_EDGE_SECRET ?? "";
  if (edgeSecret.length < 32) return false;
  const host = request.headers.get("host") ?? "";
  if (!host || host === "localhost:3001" || host === "127.0.0.1:3001"
      || request.headers.get("x-forwarded-host") !== host) return false;
  const protocol = request.headers.get("x-forwarded-proto");
  if (protocol !== "https" && !(host === "127.0.0.1:3004" && protocol === "http")) return false;
  const stamp = request.headers.get("x-original-edge-time") ?? "";
  const nonce = request.headers.get("x-original-edge-nonce") ?? "";
  const provided = request.headers.get("x-original-edge-signature") ?? "";
  if (!/^\d{10}$/.test(stamp) || !/^[a-f0-9]{32}$/.test(nonce)
      || !/^[a-f0-9]{64}$/.test(provided)
      || Math.abs(Math.floor(Date.now() / 1000) - Number(stamp)) > 30) return false;
  const expected = createHmac("sha256", edgeSecret).update(`${stamp}.${nonce}.${host}`).digest("hex");
  return equal(provided, expected);
}

export function validOriginalLocalTicket(ticket: string | null): boolean {
  if (!originalLocalAutoAccessEnabled() || !ticket) return false;
  const match = /^(\d{10})\.([a-f0-9]{48})\.([a-f0-9]{64})$/.exec(ticket);
  if (!match) return false;
  const age = Math.floor(Date.now() / 1000) - Number(match[1]);
  if (age < 0 || age > 120) return false;
  return equal(match[3], signature(`local-start.${match[1]}.${match[2]}`));
}

export function demoModeEnabled(): boolean {
  return process.env.DEMO_MODE_ENABLED === "true"
    && process.env.DEMO_PROJECT_ID === "comprefacil-dd001"
    && process.env.DEMO_API_PROXY_URL === "http://api:8000/api/v1"
    && process.env.NEXT_PUBLIC_API_URL === "/api/v1"
    && process.env.BUSINESS_NOTIFICATIONS_BUSINESS_ID === "comprefacil-demo";
}

function secret(): string {
  return process.env.BUSINESS_AI_SESSION_SECRET ?? "";
}

export function demoAccessConfigured(): boolean {
  return (process.env.BUSINESS_AI_UI_ACCESS_CODE ?? "").length >= 32 && secret().length >= 32;
}

function equal(a: string, b: string): boolean {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

function signature(payload: string): string {
  return createHmac("sha256", secret()).update(payload).digest("hex");
}

export function demoAccessCodeValid(code: string): boolean {
  return demoAccessConfigured() && equal(code, process.env.BUSINESS_AI_UI_ACCESS_CODE ?? "");
}

export function createDemoAccess(): string {
  const payload = `${Math.floor(Date.now() / 1000) + SESSION_SECONDS}.${randomBytes(24).toString("hex")}`;
  return `${payload}.${signature(payload)}`;
}

export function validDemoAccess(cookie: string | undefined): boolean {
  if (!demoAccessConfigured() || !cookie) return false;
  const parts = cookie.split(".");
  if (parts.length !== 3 || !/^\d{10}$/.test(parts[0]) || !/^[a-f0-9]{48}$/.test(parts[1])
      || !/^[a-f0-9]{64}$/.test(parts[2])) return false;
  const remaining = Number(parts[0]) - Math.floor(Date.now() / 1000);
  return remaining > 0 && remaining <= SESSION_SECONDS && equal(parts[2], signature(`${parts[0]}.${parts[1]}`));
}
