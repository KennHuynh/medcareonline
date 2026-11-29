"""Bring the database schema up to date at startup (or via `python -m app.migrate`)."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

BASELINE = "0001"


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return cfg


def run_migrations(engine: Engine) -> None:
    cfg = alembic_config()
    with engine.begin() as connection:
        cfg.attributes["connection"] = connection
        tables = set(inspect(connection).get_table_names())
        if "users" in tables and "alembic_version" not in tables:
            # A database created by create_all before migrations existed: it already
            # matches the baseline, so record that instead of recreating the tables.
            command.stamp(cfg, BASELINE)
        command.upgrade(cfg, "head")


if __name__ == "__main__":
    from app.database import engine

    run_migrations(engine)
    print("Database is up to date.")
