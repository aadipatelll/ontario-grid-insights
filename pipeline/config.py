"""Runtime configuration read from environment variables (optionally via a local .env file)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DEFAULT_DATABASE_URL = "postgresql+psycopg://grid:grid@localhost:5432/grid"
DEFAULT_USER_AGENT = "ontario-grid-insights/0.1"


@dataclass(frozen=True)
class Settings:
    database_url: str
    user_agent: str
    http_timeout_s: float = 60.0
    http_max_attempts: int = 4
    http_backoff_s: float = 2.0


def get_settings() -> Settings:
    return Settings(
        database_url=normalize_database_url(os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)),
        user_agent=os.getenv("IESO_USER_AGENT", DEFAULT_USER_AGENT),
    )


def normalize_database_url(url: str) -> str:
    """Hosted providers hand out ``postgres://`` URLs; SQLAlchemy needs an explicit driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url
