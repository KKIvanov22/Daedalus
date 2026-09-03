## Database setup

Copy `.env.example` to `.env` and replace `DATABASE_URL` with the PostgreSQL
connection URL from your host. The application uses synchronous SQLAlchemy
with the `psycopg` driver. SQLAdmin is available at `/admin`; it will have no
resources until models are added.

Install dependencies and run migrations with:

```powershell
uv sync
uv run alembic upgrade head
```

When schema models exist, create migrations with:

```powershell
uv run alembic revision --autogenerate -m "describe change"
```
