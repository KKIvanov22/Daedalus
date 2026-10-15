## Database setup

Copy `.env.example` to `.env`, set `DATABASE_URL`, and generate a unique
`JWT_SECRET_KEY`. The application uses synchronous SQLAlchemy with the
`psycopg` driver. SQLAdmin is available at `/admin`, including a users view
that never displays password hashes.

Install dependencies and run migrations with:

```powershell
uv sync
uv run alembic upgrade head
```

## Authentication API

`POST /auth/register` accepts `email`, `username`, `display_name`, and a
12+ character `password`; `POST /auth/login` accepts `email` and `password`.
Both return a 15-minute bearer access token and a 30-day refresh token.
Use `POST /auth/refresh` with `{ "refresh_token": "..." }` to rotate a
refresh token, and `POST /auth/logout` with the same body to revoke it.
`GET /auth/me` requires `Authorization: Bearer <access_token>`.

Refresh tokens are opaque, single-use session credentials. Their keyed hashes
live in Redis with a TTL matching `REFRESH_TOKEN_DAYS`; rotation and logout are
atomic. Configure a durable, authenticated TLS Redis service in production and
set a distinct `SESSION_TOKEN_HASH_SECRET`.

For protected routes, import `CurrentUser` from `server.api.dependencies` and declare it
as an endpoint parameter, e.g. `def endpoint(current_user: CurrentUser): ...`.

## Projects API

All project endpoints require a valid bearer access token. A project is always bound to
the authenticated user; client input can never select `owner_user_id`. The API exposes
`POST /projects`, `GET /projects`, `GET /projects/{project_id}`, `PATCH /projects/{project_id}`
and `DELETE /projects/{project_id}`. `POST /projects` is limited to 30 creations per
user per hour by default (`PROJECT_CREATE_RATE_LIMIT` and
`PROJECT_CREATE_RATE_WINDOW_SECONDS` are configurable). The Redis fixed-window
limiter is atomic across API workers and expires buckets automatically; its
generic `RateLimiter.check()` can be reused for future protected actions.

Editor draft previews share a per-user Redis work budget across boards. A request
costs one credit per started 100 operations (minimum one); the default budget is
600 credits per 60 seconds. Configure `PCB_PREVIEW_RATE_LIMIT` and
`PCB_PREVIEW_RATE_WINDOW_SECONDS` for deployment capacity. Exhaustion returns
HTTP 429 with `Retry-After` and does not modify the board.
Both the direct API and browser proxy bound editor commit bodies to 8 MiB and
preview bodies to 32 MiB before parsing JSON; the editor splits saves by count
and byte size to stay within that contract.

## Project file storage

Project files use a standard S3-compatible API. Set `S3_BUCKET`, `S3_REGION`,
`S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY`; set `S3_ENDPOINT_URL` for Cloudflare R2
(and `S3_ADDRESSING_STYLE=path` only when your provider requires it). The bucket must stay
private, use provider-default encryption at rest, and grant credentials only the required
bucket/prefix actions. Browser clients must be allowed by a deliberately restricted bucket
CORS policy for signed PUT requests.

Files are uploaded directly using `POST /projects/{project_id}/files/upload-url`, then
verified with `POST /projects/{project_id}/files/{file_id}/complete`. List files with
`GET /projects/{project_id}/files`, issue owner-only download URLs with
`POST /projects/{project_id}/files/{file_id}/download-url`, and schedule removal with
`DELETE /projects/{project_id}/files/{file_id}`. Run `uv run storage-cleanup` from a worker
or cron schedule to process durable S3 deletion jobs.

## Admin security

SQLAdmin is disabled by default. To expose `/admin`, set `ADMIN_ENABLED=true` plus
`ADMIN_USERNAME`, an Argon2 `ADMIN_PASSWORD_HASH`, and a distinct random
`ADMIN_SESSION_SECRET`. The admin includes project files and storage cleanup jobs; do not
enable it without HTTPS and your normal network controls.

## Server layout

```
src/server/
  api/          # registered routers and FastAPI dependencies
  core/         # configuration
  schemas/      # request/response contracts
  services/     # registered request-scoped business services
  models.py     # SQLAlchemy persistence models
  admin.py      # SQLAdmin registrations
  main.py       # application composition
```

When schema models exist, create migrations with:

```powershell
uv run alembic revision --autogenerate -m "describe change"
```
