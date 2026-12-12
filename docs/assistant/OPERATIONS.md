# Assistant deployment and operations

This runbook covers the repository's single-host Docker Compose deployment. PostgreSQL, S3-compatible object storage, production Redis, and HTTPS termination are external services. The Compose stack binds the client and API to host loopback; place a host-level reverse proxy in front of the client and do not publish the API directly to the Internet.

## Configure a release

Copy `server/.env.example` to the ignored `server/.env`. Set the PostgreSQL DSN, a unique `JWT_SECRET_KEY`, a distinct `SESSION_TOKEN_HASH_SECRET`, private S3-compatible bucket credentials, and the selected inference provider/model. Keep all credentials out of the repository, browser environment, command output, and support logs. `server/.env` is read by backend containers only; the client receives no provider key.

For HTTPS deployment, copy the root `.env.production.example` to the ignored `.env.production` and set `APP_ORIGIN` to the exact public HTTPS origin and `REDIS_URL` to an authenticated TLS Redis URL. Percent-encode special characters in Redis credentials. The production overlay sets `SESSION_COOKIE_SECURE=true`, requires both values, and omits the local Redis service. Local development continues to use the base `compose.yaml` and its loopback Redis default.

The host reverse proxy should forward the original `Host` and HTTPS scheme to `127.0.0.1:3000`, preserve `Set-Cookie`, and allow streamed assistant responses without buffering them. The API remains available only on `127.0.0.1:8000`; the Next.js server reaches it over the private Compose network. The repository does not include proxy certificates or provider-specific proxy configuration.

Before a release, make a recoverable PostgreSQL backup or confirm the managed database's point-in-time recovery window, and verify object-store recovery/versioning for the private bucket. The assistant and project-file services do not create backups of those external services.

## Deploy and migrate

Run the production commands from the repository root in PowerShell:

```powershell
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml config -q
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml build
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml run --rm --no-deps api .venv/bin/python -m alembic upgrade head
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml run --rm --no-deps api .venv/bin/python -m alembic current
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml up -d
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml exec -T api .venv/bin/python -m alembic check
```

Use `config -q`; an unfiltered Compose configuration dump can include resolved secrets from `server/.env`. The API image also runs `alembic upgrade head` before starting FastAPI. Keep one API instance during migration and startup. This deployment is single-host and does not provide zero-downtime rolling upgrades. Review each migration and its compatibility with the deployed application version before release; do not automatically downgrade PostgreSQL after an application rollback.

The local stack uses the base file only:

```powershell
docker compose config -q
docker compose up -d --build
```

## Check service health

```powershell
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/healthz
docker compose logs --since 10m api assistant-worker analysis-worker assistant-retention-worker
```

Confirm the API health check is healthy and the required workers remain running. A process being up does not prove a worker is making progress. In particular, monitor the `pcb:assistant:retention:heartbeat` Redis key and its failed/backlog counts as described in [RETENTION.md](RETENTION.md). PostgreSQL job rows remain authoritative if a Redis wake hint is lost. Worker-specific privileges, memory/PID limits, health checks, and shutdown grace periods are defined in `compose.yaml`.

Provider and model availability are separate from API health. On a staging deployment, verify real function calling from the running worker:

```powershell
docker compose exec -T assistant-worker .venv/bin/python tools/verify_provider_capability.py
```

This makes a small real provider request. For a full acceptance run, use an isolated staging database; `server/tools/verify_assistant_analysis.py --with-model` creates QA accounts, boards, scenarios, and persisted assistant history. Do not run that verifier against production user data. Provider selection, consent, retry/billing uncertainty, and the task-specific gates are documented in [PROVIDERS.md](PROVIDERS.md) and [TICKETS.md](TICKETS.md).

## Stop, restart, and recover

To restart without rebuilding, run `docker compose ... restart <service>`. To apply a reviewed application release, rebuild and recreate the required services with the same Compose files and `.env.production` arguments. `docker compose down` stops the stack while retaining named volumes; `docker compose down -v` deletes Redis state and is not an ordinary deployment or recovery command.

If the database migration or API fails, stop rollout, retain logs privately, and use the database provider's tested restore procedure or a forward migration after review. Do not delete queue rows, Redis state, assistant audit rows, or analysis artifacts to make health checks pass. Lost Redis wake hints can be recovered from PostgreSQL; consult the relevant worker runbook before intervention. Browser-level release acceptance, screenshots, and remaining plan work stay tracked in [TICKETS.md](TICKETS.md).
