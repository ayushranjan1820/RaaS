# ADR-0009: Own MCP gateway built on FastMCP

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Live verification against customer systems (GitHub, Entra ID, Azure) is our differentiator and our biggest trust risk.

## Decision
We build our own gateway on **FastMCP**: Streamable HTTP, ClusterIP only. Its pipeline:
1. A run-scoped JWT minted by the api.
2. `tools/list` filtering by connector, the `readonly` tag and role.
3. A Redis rate limit per tenant and connector.
4. Credentials decrypted per call into a contextvar. Module-level SDK clients and token caches are banned.
5. Redaction and size caps.
6. A cache keyed by tenant + connector + credential_version + tool + args.
7. An async audit record in `tool_calls`.

Servers (github, entra, azure) are separate FastMCP modules, mounted in-process by default and switchable to remote. Tools return typed `Evidence`.

## Consequences
- Tenant OAuth vaulting, RBAC and audit are under our control.
- A two-tenant crossover test is a CI gate.

## Alternatives considered
- Off-the-shelf MCP gateways: they don't cover our tenant model and audit requirements.
- Direct tool calls from the agent: no central governance.
