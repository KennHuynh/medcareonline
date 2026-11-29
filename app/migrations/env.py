from alembic import context

from app import models  # noqa: F401  (registers the tables on Base.metadata)
from app.database import Base, engine


def run() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:  # called from app.migrate with an open connection
        context.configure(connection=connection, target_metadata=Base.metadata,
                          render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata,
                          render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


run()
