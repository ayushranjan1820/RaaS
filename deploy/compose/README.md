# Local stack

The easiest way in is the one-command launcher at the repo root. It drives this compose file:

```bash
./run.sh            # core infra here + api/worker/web natively   (Windows: run.bat)
./run.sh --full     # + keycloak, litellm, mailpit
./run.sh --docker   # everything in containers (profile `app`)
./run.sh stop       # stop the containers
```

Step by step instead:

```bash
cp .env.example .env
make up          # postgres, qdrant, redis, azurite, keycloak, litellm, mailpit
make migrate     # alembic upgrade heads (as raas_migrator)
make seed        # Acme Cloud demo tenant
make dev-api     # http://localhost:8000/docs
make dev-worker
make dev-web     # http://localhost:3000 (mock API mode by default)
```

| Service | URL | Notes |
|---|---|---|
| Postgres | `localhost:5432` | First boot runs `deploy/sql/bootstrap.sql` (roles `raas_migrator`, `raas_app`, `raas_ops`) and creates the `litellm` and `keycloak` databases |
| Qdrant | `localhost:6333` | |
| Redis | `localhost:6379` | Non-persistent by design (cache, rate limits, SSE) |
| Azurite (Blob) | `localhost:10000` | Well-known public Azurite dev key |
| Keycloak | `localhost:8080` | Realm `raas` imported from `keycloak/raas-realm.json`; demo users `priya`, `daniel`, `mei`, `lucas`, `ana` with password `local-demo-only`. The `tenant_id` claim is hardcoded to the Acme Cloud tenant for local single-tenant use; per-tenant mapping via Keycloak Organizations comes with per-tenant SSO (Phase 5). User ids equal `raas_api.seed.subject(handle)`, so seeded memberships match Keycloak subjects |
| LiteLLM | `localhost:4000` | Needs provider keys in `.env` (`ANTHROPIC_API_KEY`, `AZURE_OPENAI_*`) |
| Mailpit | `localhost:8025` | Captures outgoing email |
| ClamAV | `localhost:3310` | `--profile scan` only (large image) |

Everything here is local-only. Shared environments get their secrets from Key Vault through the Secrets Store CSI driver (see `deploy/helm/raas`).
