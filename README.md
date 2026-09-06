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
