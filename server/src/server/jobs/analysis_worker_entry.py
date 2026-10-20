"""Exec the solver controller with only analysis/database/queue settings."""
import os
from pathlib import Path
import sys


def run():
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3]/".env")
    database_url = os.environ.get("ASSISTANT_ANALYSIS_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Configure a database URL for the analysis worker")
    allowed = {"PATH", "LANG", "LC_ALL", "REDIS_URL", "PGSSLROOTCERT", "PGSSLCERT", "PGSSLKEY", "PGSSLMODE", "PGPASSWORD", "PGCHANNELBINDING", "PGCONNECT_TIMEOUT"}
    environment = {key: value for key, value in os.environ.items() if key in allowed or key.startswith("ASSISTANT_ANALYSIS_")}
    environment.update(DATABASE_URL=database_url, SERVER_LOAD_DOTENV="false", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    os.execve(sys.executable, [sys.executable, "-m", "server.jobs.analysis_worker"], environment)


if __name__ == "__main__":
    run()
