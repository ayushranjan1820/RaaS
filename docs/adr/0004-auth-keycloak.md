# ADR-0004: Authentication with Keycloak 26 + Auth.js

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Enterprise buyers require SSO with their own IdP (Entra, Okta, Google), MFA and per-customer configuration.

## Decision
- **Keycloak 26** runs self-hosted on AKS, using the existing Postgres (`keycloak` DB). It provides:
  - Organizations, one per tenant
  - IdP brokering over SAML and OIDC
  - MFA
- **The web tier** uses Auth.js (Keycloak provider) in the Next.js BFF, with an httpOnly session.
- **The api** validates JWTs against the JWKS and maps claims to `TenantContext`: tenant, user and role.

## Consequences
- No per-seat SSO fee, but Keycloak needs a named owner: upgrades, realm config as code.
- No native SCIM; add a plugin when a customer requires it.

## Alternatives considered
- WorkOS: fastest enterprise SSO, but a per-connection fee.
- Entra External ID: Azure-native, but less flexible per-customer federation.
