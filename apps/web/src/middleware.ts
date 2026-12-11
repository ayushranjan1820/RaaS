import { jwtVerify } from "jose/jwt/verify";
import { type NextRequest, NextResponse } from "next/server";

const SESSION_COOKIE = "raas_session";
const PROTECTED_PREFIXES = ["/dashboard", "/library", "/questionnaires", "/review", "/connectors", "/settings", "/playground"];

function secretKey(): Uint8Array {
  const secret = process.env.RAAS_SESSION_SECRET;
  return new TextEncoder().encode(
    secret && secret.length >= 32 ? secret : "local-dev-only-session-secret-not-for-prod!!",
  );
}

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const isProtected = PROTECTED_PREFIXES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
  const isBff = pathname.startsWith("/api/v1/");
  if (!isProtected && !isBff) return NextResponse.next();

  const token = request.cookies.get(SESSION_COOKIE)?.value;
  let valid = false;
  if (token) {
    try {
      await jwtVerify(token, secretKey(), { algorithms: ["HS256"] });
      valid = true;
    } catch {
      valid = false;
    }
  }
  if (valid) return NextResponse.next();

  if (isBff) {
    return NextResponse.json(
      { type: "about:blank", title: "Unauthorized", status: 401, detail: "Sign in required." },
      { status: 401, headers: { "Content-Type": "application/problem+json" } },
    );
  }
  const loginUrl = new URL("/login", request.url);
  loginUrl.searchParams.set("next", pathname);
  return NextResponse.redirect(loginUrl);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|api/health|api/auth).*)"],
};
