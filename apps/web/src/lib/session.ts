import "server-only";

/**
 * Session handling for the BFF. Phase 0 ships a signed dev session (demo users, no IdP) so the UI
 * is reviewable without Keycloak; Phase 0b swaps the issuer for Auth.js + Keycloak OIDC while keeping
 * this interface (getSession / createSession / destroySession) unchanged.
 */
import { jwtVerify, SignJWT } from "jose";
import { cookies } from "next/headers";
import { DEMO_USERS } from "@/lib/api/fixtures";
import { mintDevApiToken } from "@/lib/dev-api-token";
import type { SessionUser } from "@/lib/api/types";

export const SESSION_COOKIE = "raas_session";
const MAX_AGE_SECONDS = 60 * 60 * 8;

export interface Session {
  user: SessionUser;
  accessToken?: string;
}

function secretKey(): Uint8Array {
  const secret = process.env.RAAS_SESSION_SECRET;
  if (!secret || secret.length < 32) {
    if (process.env.NODE_ENV === "production" && process.env.RAAS_API_MODE === "live") {
      throw new Error("RAAS_SESSION_SECRET must be set (>= 32 chars) in production");
    }
    return new TextEncoder().encode("local-dev-only-session-secret-not-for-prod!!");
  }
  return new TextEncoder().encode(secret);
}

export async function createSession(userId: string): Promise<SessionUser | null> {
  const user = DEMO_USERS.find((u) => u.id === userId);
  if (!user) return null;
  const token = await new SignJWT({ uid: user.id })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuedAt()
    .setExpirationTime(`${MAX_AGE_SECONDS}s`)
    .sign(secretKey());
  const jar = await cookies();
  jar.set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production" && process.env.RAAS_INSECURE_COOKIES !== "true",
    path: "/",
    maxAge: MAX_AGE_SECONDS,
  });
  return user;
}

export async function getSession(): Promise<Session | null> {
  const jar = await cookies();
  const token = jar.get(SESSION_COOKIE)?.value;
  if (!token) return null;
  try {
    const { payload } = await jwtVerify(token, secretKey(), { algorithms: ["HS256"] });
    const user = DEMO_USERS.find((u) => u.id === payload.uid);
    return user ? { user, accessToken: await mintDevApiToken(user) } : null;
  } catch {
    return null;
  }
}

export async function destroySession(): Promise<void> {
  const jar = await cookies();
  jar.delete(SESSION_COOKIE);
}
