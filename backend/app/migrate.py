"""Применяет sql/001_init.sql один раз. Идемпотентно через schema_migrations."""

import os
import time
from pathlib import Path

import psycopg

SQL_PATH = Path(os.environ.get("MIGRATION_SQL", "/sql/001_init.sql"))


def connect(retries: int = 30):
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    last = None
    for _ in range(retries):
        try:
            return psycopg.connect(dsn, connect_timeout=3)
        except Exception as exc:  # noqa: BLE001 — ждём контейнер Postgres
            last = exc
            time.sleep(1)
    raise RuntimeError(f"Postgres недоступен: {last}")


def ping() -> None:
    with connect(retries=1) as conn:
        conn.execute("select 1")


def main() -> None:
    sql = SQL_PATH.read_text(encoding="utf-8")
    with connect() as conn:
        conn.execute(
            """
            create table if not exists schema_migrations (
              id text primary key,
              applied_at timestamptz not null default now()
            )
            """
        )
        already = conn.execute(
            "select 1 from schema_migrations where id = %s", ("001_init",)
        ).fetchone()
        if already:
            return
        conn.execute(sql)
        conn.execute(
            "insert into schema_migrations (id) values (%s)", ("001_init",)
        )
        conn.commit()


if __name__ == "__main__":
    main()
