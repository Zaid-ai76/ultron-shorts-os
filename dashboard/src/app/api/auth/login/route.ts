import { NextResponse } from "next/server";
import {
  constantTimeEqualToken,
  createSessionCookieValue,
  getConfiguredDashboardToken,
  isAuthMisconfigured,
  SESSION_COOKIE_NAME,
  SESSION_MAX_AGE_SEC,
  shouldUseSecureCookie,
} from "@/lib/auth";

export async function POST(req: Request) {
  if (isAuthMisconfigured()) {
    return NextResponse.json(
      { ok: false, error: "Server auth misconfigured: DASHBOARD_API_TOKEN is missing on Vercel." },
      { status: 503 }
    );
  }

  const secret = getConfiguredDashboardToken();
  if (!secret) {
    return NextResponse.json({ ok: true, authRequired: false });
  }

  let provided = "";
  try {
    const body = (await req.json()) as { token?: string; password?: string };
    const raw = typeof body.token === "string" ? body.token : body.password;
    provided = typeof raw === "string" ? raw.trim() : "";
  } catch {
    provided = "";
  }

  const valid = await constantTimeEqualToken(provided, secret);
  if (!valid) {
    return NextResponse.json(
      { ok: false, error: "Invalid studio passcode." },
      { status: 401 }
    );
  }

  const cookieValue = await createSessionCookieValue(secret, SESSION_MAX_AGE_SEC);
  const res = NextResponse.json({ ok: true, authRequired: true });
  res.cookies.set(SESSION_COOKIE_NAME, cookieValue, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: SESSION_MAX_AGE_SEC,
    secure: shouldUseSecureCookie(req),
  });
  return res;
}
