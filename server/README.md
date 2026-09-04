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

For protected routes, import `CurrentUser` from `server.api.dependencies` and declare it
as an endpoint parameter, e.g. `def endpoint(current_user: CurrentUser): ...`.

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
