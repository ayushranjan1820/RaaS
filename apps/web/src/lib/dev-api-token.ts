import "server-only";

/**
 * Local-only bridge between the demo session and the real API (RAAS_API_MODE=live).
 *
 * Phase 0 has no IdP wired into the web app yet, so in live mode the BFF mints a short-lived HS256
 * token in exactly the shape `raas_api.auth.mint_dev_token` produces. The API accepts it only when
 * it runs with RAAS_AUTH_DEV_MODE=true, which its settings refuse outside local/test. Phase 0b
 * replaces this with the Keycloak access token from the Auth.js session.
 */
import { SignJWT } from "jose";

export const DEV_ISSUER = "raas-dev";
const TTL_SECONDS = 5 * 60;

/** Acme Cloud demo tenant: uuid5(NS, "tenant:acme-cloud"), as in apps/api/src/raas_api/seed.py. */
const ACME_TENANT_ID = "fa4b5fc7-f385-5ee5-8674-c4b471ed2d95";

/** Demo user → OIDC subject (the user ids in deploy/compose/keycloak/raas-realm.json and the seed). */
const DEV_SUBJECTS: Record<string, string> = {
  "u-priya": "d0eee75f-3a1c-5638-9200-e3ad4a9fcbf9",
  "u-daniel": "f56d0729-8c20-5497-9071-36239d0f63af",
  "u-mei": "db44556f-c8b6-54a1-8750-40303ee217f4",
};

type Env = Record<string, string | undefined>;

export interface DevTokenUser {
  id: string;
  name: string;
  email: string;
}

/** True only when the operator explicitly enabled local dev auth with a strong shared secret. */
export function devApiTokensEnabled(env: Env = process.env): boolean {
  return (
    env.RAAS_API_MODE === "live" &&
    env.RAAS_AUTH_DEV_MODE === "true" &&
    (env.RAAS_DEV_AUTH_SECRET?.length ?? 0) >= 32
  );
}

export async function mintDevApiToken(
  user: DevTokenUser,
  env: Env = process.env,
  now: number = Math.floor(Date.now() / 1000),
): Promise<string | undefined> {
  if (!devApiTokensEnabled(env)) return undefined;
  const subject = DEV_SUBJECTS[user.id];
  if (!subject) return undefined;
  const tenantClaim = env.RAAS_OIDC_TENANT_CLAIM ?? "tenant_id";
  return new SignJWT({ email: user.email, name: user.name, [tenantClaim]: ACME_TENANT_ID })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuer(DEV_ISSUER)
    .setAudience(env.RAAS_OIDC_AUDIENCE ?? "raas-api")
    .setSubject(subject)
    .setIssuedAt(now)
    .setExpirationTime(now + TTL_SECONDS)
    .sign(new TextEncoder().encode(env.RAAS_DEV_AUTH_SECRET));
}
