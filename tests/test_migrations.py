from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.database import Base
from app.migrate import alembic_config, run_migrations


def test_migrations_match_models(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/fresh.db")
    run_migrations(engine)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"models and migrations differ; add a migration: {diff}"


def test_legacy_database_is_adopted_and_upgraded(tmp_path):
    """A database made by create_all before migrations existed keeps its data."""
    engine = create_engine(f"sqlite:///{tmp_path}/legacy.db")
    with engine.begin() as conn:  # the pre-migration schema, built the old way
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL, "
            "name VARCHAR(120) NOT NULL, password_hash VARCHAR(255) NOT NULL, "
            "created_at DATETIME NOT NULL)"))
        conn.execute(text(
            "CREATE TABLE doctors (id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, "
            "specialty VARCHAR(80) NOT NULL, location VARCHAR(120) NOT NULL, bio TEXT NOT NULL)"))
        conn.execute(text(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, "
            "doctor_id INTEGER NOT NULL, sender VARCHAR(10) NOT NULL, body TEXT NOT NULL, "
            "created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO messages VALUES "
                          "(1, 1, 1, 'patient', 'hi', '2026-01-01'), "
                          "(2, 1, 1, 'system', 'auto', '2026-01-01')"))

    run_migrations(engine)
    run_migrations(engine)  # idempotent

    with engine.connect() as conn:
        assert "read_at" in {c["name"] for c in inspect(conn).get_columns("messages")}
        rows = dict(conn.execute(text("SELECT sender, read_at FROM messages")).all())
        assert rows["patient"] is None and rows["system"] is not None  # old replies: read
        head = ScriptDirectory.from_config(alembic_config()).get_current_head()
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == head
