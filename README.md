# PCB

## Docker Compose

The local stack runs Redis, FastAPI, and Next.js. PostgreSQL remains hosted:
Compose reads its connection string and API secrets from the ignored
`server/.env` file. Add a distinct `SESSION_TOKEN_HASH_SECRET` there before
production use.

```powershell
docker compose up --build
```

Open the client at `http://127.0.0.1:3000` and the API at
`http://127.0.0.1:8000`. Redis is internal-only. Stop services with
`docker compose down`; add `-v` only when intentionally resetting local Redis
session and rate-limit state.

The client validates state-changing requests against its browser-facing origin.
The default Compose configuration permits both `http://127.0.0.1:3000` and
`http://localhost:3000` for local use.
For a reverse proxy, custom hostname, or HTTPS deployment, set `APP_ORIGIN` to
the public URL before starting Compose, for example
`APP_ORIGIN=https://pcb.example.com`. Multiple trusted origins can be supplied
as a comma-separated list when needed.

For an HTTPS self-hosted deployment, use the production overlay and its separate
Compose environment file. It requires a public HTTPS origin and authenticated
TLS Redis, and enables secure browser cookies:

```powershell
Copy-Item .env.production.example .env.production
# Set the public APP_ORIGIN and private REDIS_URL in .env.production.
docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml up -d --build
```

Follow the full [assistant deployment and operations runbook](docs/assistant/OPERATIONS.md)
for migration, database backup, health, provider, and recovery procedures.
