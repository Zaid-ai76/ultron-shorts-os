import { NextResponse, type NextRequest } from "next/server";
import { isRequestAuthenticated } from "@/lib/auth";

export const config = {
  matcher: [
    "/api/overview",
    "/api/runs/generate",
    "/api/runs/:runId/approve",
  ],
};

export async function middleware(req: NextRequest) {
  const auth = await isRequestAuthenticated(req);
  if (!auth.ok) {
    return NextResponse.json(
      { error: auth.error || "Unauthorized." },
      { status: auth.status }
    );
  }
  return NextResponse.next();
}
