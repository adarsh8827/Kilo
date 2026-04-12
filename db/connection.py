from __future__ import annotations

import psycopg2

from config import get_settings


def get_conn():
    settings = get_settings()
    try:
        return psycopg2.connect(settings.postgres_dsn)
    except psycopg2.Error as e:
        raise RuntimeError(
            f"PostgreSQL connection failed ({e!s}). Check POSTGRES_DSN and that the server is reachable."
        ) from e
