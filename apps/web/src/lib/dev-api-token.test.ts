// @vitest-environment node
import { jwtVerify } from "jose";
import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

const { DEV_ISSUER, devApiTokensEnabled, mintDevApiToken } = await import("./dev-api-token");

const SECRET = "local-dev-only-api-secret-change-me-32b";
const LIVE_ENV = { RAAS_API_MODE: "live", RAAS_AUTH_DEV_MODE: "true", RAAS_DEV_AUTH_SECRET: SECRET };
const MEI = { id: "u-mei", name: "Mei Tanaka", email: "mei.tanaka@acme-cloud.example" };

describe("dev API tokens", () => {
  it("are disabled unless live mode, dev auth and a strong secret are all set", () => {
    expect(devApiTokensEnabled(LIVE_ENV)).toBe(true);
    expect(devApiTokensEnabled({ ...LIVE_ENV, RAAS_API_MODE: "mock" })).toBe(false);
    expect(devApiTokensEnabled({ ...LIVE_ENV, RAAS_AUTH_DEV_MODE: "false" })).toBe(false);
    expect(devApiTokensEnabled({ ...LIVE_ENV, RAAS_DEV_AUTH_SECRET: "too-short" })).toBe(false);
  });

  it("mint the claims the API's mint_dev_token produces", async () => {
    const token = await mintDevApiToken(MEI, LIVE_ENV);
    expect(token).toBeDefined();
    const { payload, protectedHeader } = await jwtVerify(token!, new TextEncoder().encode(SECRET), {
      issuer: DEV_ISSUER,
      audience: "raas-api",
    });
    expect(protectedHeader.alg).toBe("HS256");
    expect(payload.sub).toBe("db44556f-c8b6-54a1-8750-40303ee217f4");
    expect(payload.tenant_id).toBe("fa4b5fc7-f385-5ee5-8674-c4b471ed2d95");
    expect(payload.email).toBe(MEI.email);
    expect(payload.exp! - payload.iat!).toBe(300);
  });

  it("return nothing when disabled or for an unknown user", async () => {
    expect(await mintDevApiToken(MEI, { ...LIVE_ENV, RAAS_API_MODE: "mock" })).toBeUndefined();
    expect(await mintDevApiToken({ ...MEI, id: "u-unknown" }, LIVE_ENV)).toBeUndefined();
  });
});
