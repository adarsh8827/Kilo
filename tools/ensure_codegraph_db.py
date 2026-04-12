"""Create the codegraph database on localhost if missing (dev helper)."""
from __future__ import annotations

import sys

import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT


def main() -> int:
    admin = "postgresql://postgres:postgres@localhost:5432/postgres"
    try:
        c = psycopg2.connect(admin)
    except psycopg2.Error as e:
        print(e, file=sys.stderr)
        return 1
    c.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    cur = c.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = 'codegraph'")
    if cur.fetchone():
        print("codegraph already exists")
    else:
        cur.execute("CREATE DATABASE codegraph")
        print("created database codegraph")
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
