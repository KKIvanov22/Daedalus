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
