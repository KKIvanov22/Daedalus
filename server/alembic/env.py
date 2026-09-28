from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from server.database import DATABASE_URL, metadata
# Import model definitions so Alembic's metadata includes every table.
import server.models  # noqa: F401

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = metadata

# These retired tables still contain historical data in deployed databases.
# Exclude them from autogenerate comparisons until a separately reviewed data
# retention migration can remove them; never let `alembic check` suggest an
# implicit drop merely because current ORM code no longer uses them.
LEGACY_RETAINED_TABLES = frozenset({"refresh_tokens", "rate_limit_buckets"})


def include_object(object, name, type_, reflected, compare_to):
    if type_ == "table" and reflected and name in LEGACY_RETAINED_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
