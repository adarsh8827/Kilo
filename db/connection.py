from __future__ import annotations

import psycopg2

from config import get_settings


def get_conn():
    settings = get_settings()
    return psycopg2.connect(settings.postgres_dsn)
