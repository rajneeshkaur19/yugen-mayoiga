import os
import ssl
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


# Resolve the backend directory independently of the terminal's location.
BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"

# Load environment variables from backend/.env.
load_dotenv(ENV_FILE)

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError(
        f"DATABASE_URL is missing. Add it to {ENV_FILE}"
    )

_parsed_url = make_url(DATABASE_URL)
_connect_args: dict = {}
if _parsed_url.drivername == "postgresql+pg8000":
    _filtered_query = {
        k: v
        for k, v in _parsed_url.query.items()
        if k not in ("sslmode", "channel_binding")
    }
    _parsed_url = _parsed_url.set(query=_filtered_query)
    _connect_args = {"ssl_context": ssl.create_default_context()}

engine = create_engine(
    _parsed_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    connect_args=_connect_args,
)
