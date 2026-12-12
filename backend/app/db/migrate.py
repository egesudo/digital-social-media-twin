"""Minimal additive schema upgrades for existing SQLite files.

`create_all` creates new tables but never alters existing ones. Until Alembic is
introduced (before the PostgreSQL move), new *columns* on existing tables are added here.
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

# table -> [(column, SQL type + default)]
ADDED_COLUMNS = {
    "personas": [("allow_general_knowledge", "BOOLEAN NOT NULL DEFAULT 1")],
}


def upgrade(engine: Engine) -> None:
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in ADDED_COLUMNS.items():
            if not insp.has_table(table):
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                    log.info("schema upgrade: added %s.%s", table, name)
