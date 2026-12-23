"""Connect Alembic using the application's PostgreSQL settings."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from strataseek.infra.settings import get_settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Migrations are written in SQL, so there is no ORM metadata for autogeneration.
target_metadata = None


def run_migrations_offline() -> None:
    """Render SQL without connecting to the database."""
    context.configure(
        url=get_settings().alembic_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply migrations using a PostgreSQL connection."""
    engine = create_engine(get_settings().alembic_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
