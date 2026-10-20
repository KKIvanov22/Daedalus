"""Shared SQLAlchemy database objects.

Models can import ``metadata`` when they are added later. Alembic uses the
same metadata to detect future schema changes.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

if os.environ.get("SERVER_LOAD_DOTENV", "true").lower() == "true":
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")

DATABASE_URL = os.environ.get("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. Copy .env.example to .env and add your PostgreSQL URL."
    )

metadata = MetaData()


class Base(DeclarativeBase):
    metadata = metadata
engine = create_engine(DATABASE_URL, pool_pre_ping=True, hide_parameters=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
