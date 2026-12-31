export const SESSION_COOKIE_NAME = "ultron_session";
export const SESSION_MAX_AGE_SEC = 60 * 60 * 24 * 30; // 30 days

const encoder = new TextEncoder();

export function getConfiguredDashboardToken(): string {
  return process.env.DASHBOARD_API_TOKEN?.trim() || "";
}

export function isVercelEnvironment(): boolean {
  return process.env.VERCEL === "1";
}

export function isAuthMisconfigured(): boolean {
  return isVercelEnvironment() && !getConfiguredDashboardToken();
}

export function isAuthEnforced(): boolean {
  return Boolean(getConfiguredDashboardToken() || isVercelEnvironment());
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function base64UrlToBytes(b64url: string): Uint8Array | null {
  try {
    const padded = b64url.replace(/-/g, "+").replace(/_/g, "/");
    const padLen = (4 - (padded.length % 4)) % 4;
    const binary = atob(padded + "=".repeat(padLen));
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      out[i] = binary.charCodeAt(i);
    }
    return out;
  } catch {
    return null;
  }
}

function timingSafeEqualBytes(a: Uint8Array, b: Uint8Array): boolean {
  let diff = a.length ^ b.length;
  const maxLen = Math.max(a.length, b.length);
  for (let i = 0; i < maxLen; i++) {
    diff |= (a[i] ?? 0) ^ (b[i] ?? 0);
  }
  return diff === 0;
}

async function sha256(value: string): Promise<Uint8Array> {
  const buf = await globalThis.crypto.subtle.digest("SHA-256", encoder.encode(value));
  return new Uint8Array(buf);
}

async function hmacSha256(secret: string, message: string): Promise<Uint8Array> {
  const key = await globalThis.crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await globalThis.crypto.subtle.sign("HMAC", key, encoder.encode(message));
  return new Uint8Array(sig);
}

export async function constantTimeEqualToken(
  provided: string,
  expected: string
): Promise<boolean> {
  if (!provided || !expected) return false;
  const [a, b] = await Promise.all([sha256(provided), sha256(expected)]);
  return timingSafeEqualBytes(a, b);
}

export async function createSessionCookieValue(
  secret: string,
  ttlSec: number = SESSION_MAX_AGE_SEC
): Promise<string> {
  const exp = Math.floor(Date.now() / 1000) + ttlSec;
  const payload = `v1:${exp}`;
  const sig = await hmacSha256(secret, `ultron-shorts-os:session:${payload}`);
  return `${exp}.${bytesToBase64Url(sig)}`;
}

export async function verifySessionCookieValue(
  cookieVal: string,
  secret: string
): Promise<boolean> {
  if (!cookieVal || !secret) return false;
  const parts = cookieVal.split(".");
  if (parts.length !== 2) return false;
  const [expStr, sigB64] = parts;
  if (!/^\d+$/.test(expStr)) return false;
  const exp = Number(expStr);
  if (!Number.isFinite(exp) || exp <= Math.floor(Date.now() / 1000)) return false;

  const providedSig = base64UrlToBytes(sigB64);
  if (!providedSig) return false;
  const expectedSig = await hmacSha256(secret, `ultron-shorts-os:session:v1:${expStr}`);
  return timingSafeEqualBytes(providedSig, expectedSig);
}

export function extractCookieValue(cookieHeader: string | null, name: string): string {
  if (!cookieHeader) return "";
  const pairs = cookieHeader.split(";");
  for (const rawPair of pairs) {
    const idx = rawPair.indexOf("=");
    if (idx <= 0) continue;
    const k = rawPair.slice(0, idx).trim();
    if (k === name) {
      return decodeURIComponent(rawPair.slice(idx + 1).trim());
    }
  }
  return "";
}

export function extractCliToken(req: Request): string {
  const direct = req.headers.get("x-dashboard-token")?.trim();
  if (direct) return direct;
  const auth = req.headers.get("authorization")?.trim() || "";
  const match = auth.match(/^Bearer\s+(.+)$/i);
  return match ? match[1].trim() : "";
}

export function shouldUseSecureCookie(req: Request): boolean {
  if (isVercelEnvironment()) return true;
  const forwardedProto = req.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (forwardedProto) return forwardedProto === "https";
  return req.url.startsWith("https://");
}

export async function isRequestAuthenticated(req: Request): Promise<{
  ok: boolean;
  status: number;
  error?: string;
  via?: "cookie" | "header" | "dev_open";
}> {
  if (isAuthMisconfigured()) {
    return {
      ok: false,
      status: 503,
      error: "Server auth misconfigured: DASHBOARD_API_TOKEN is required on Vercel.",
    };
  }

  const secret = getConfiguredDashboardToken();
  if (!secret) {
    return { ok: true, status: 200, via: "dev_open" };
  }

  const sessionCookie = extractCookieValue(req.headers.get("cookie"), SESSION_COOKIE_NAME);
  if (sessionCookie && (await verifySessionCookieValue(sessionCookie, secret))) {
    return { ok: true, status: 200, via: "cookie" };
  }

  const cliToken = extractCliToken(req);
  if (cliToken && (await constantTimeEqualToken(cliToken, secret))) {
    return { ok: true, status: 200, via: "header" };
  }

  return {
    ok: false,
    status: 401,
    error: "Unauthorized. Sign in to Studio or provide a valid x-dashboard-token header.",
  };
}
