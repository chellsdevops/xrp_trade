"""Database settings shared by the XRP scripts.

Credentials come from the environment or the project .env file. They are
never logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extensions import connection as PgConnection


@dataclass(frozen=True)
class DbConfig:
    host: str
    port: int
    database: str
    user: str
    password: str


def load_db_config() -> DbConfig:
    """Load connection settings from the environment or the project .env file."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    port_text = os.getenv("POSTGRES_PORT", "5400")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ValueError("POSTGRES_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ValueError("POSTGRES_PORT must be between 1 and 65535")

    password = os.getenv("POSTGRES_PASSWORD")
    if not password:
        raise ValueError("POSTGRES_PASSWORD is not set")

    return DbConfig(
        host=_required_text("POSTGRES_HOST", os.getenv("POSTGRES_HOST", "127.0.0.1")),
        port=port,
        database=_required_text("POSTGRES_DB", os.getenv("POSTGRES_DB", "nse_ai")),
        user=_required_text("POSTGRES_USER", os.getenv("POSTGRES_USER", "nse_user")),
        password=password,
    )


def _required_text(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned or any(char in cleaned for char in "\r\n\x00"):
        raise ValueError(f"{name} is missing or invalid")
    return cleaned


def connect(config: DbConfig) -> PgConnection:
    """Open a database connection. The password is never included in errors."""
    try:
        return psycopg2.connect(
            host=config.host,
            port=config.port,
            dbname=config.database,
            user=config.user,
            password=config.password,
            connect_timeout=10,
        )
    except psycopg2.OperationalError as exc:
        raise ConnectionError(
            "Could not connect to PostgreSQL at "
            f"{config.host}:{config.port}/{config.database}"
        ) from exc
