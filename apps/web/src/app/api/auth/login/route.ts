import { NextResponse } from "next/server";
import { createSession } from "@/lib/session";

/** Dev sign-in: issues a signed session for a demo user. Replaced by Auth.js + Keycloak in Phase 0b. */
export async function POST(request: Request) {
  const form = await request.formData();
  const userId = String(form.get("userId") ?? "");
  const nextPath = String(form.get("next") ?? "/dashboard");
  const safeNext = nextPath.startsWith("/") && !nextPath.startsWith("//") ? nextPath : "/dashboard";

  const user = await createSession(userId);
  if (!user) {
    return NextResponse.redirect(new URL("/login?error=unknown_user", request.url), { status: 303 });
  }
  return NextResponse.redirect(new URL(safeNext, request.url), { status: 303 });
}
