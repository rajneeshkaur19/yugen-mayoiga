
import os
import ssl
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

from backend.app.database.base import Base
import backend.app.models  # noqa: F401 — registers all 15 models with Base.metadata


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Load the database URL from backend/.env.
BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
load_dotenv(BACKEND_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError(
        f"DATABASE_URL is missing. Add it to {BACKEND_DIR / '.env'}"
    )

parsed_url = make_url(DATABASE_URL)
connect_args: dict = {}
if parsed_url.drivername == "postgresql+pg8000":
    filtered_query = {
        k: v
        for k, v in parsed_url.query.items()
        if k not in ("sslmode", "channel_binding")
    }
    parsed_url = parsed_url.set(query=filtered_query)
    connect_args = {"ssl_context": ssl.create_default_context()}

# Supply the URL programmatically instead of storing credentials in alembic.ini.
config.set_main_option(
    "sqlalchemy.url",
    parsed_url.render_as_string(hide_password=False).replace("%", "%%"),
)

# Register SQLAlchemy model metadata for autogeneration.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without creating a database connection."""
    url = config.get_main_option("sqlalchemy.url")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using a live database connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
