from alembic import context
from sqlalchemy import BigInteger, Integer, create_engine

from ledger.config import env
from ledger.models import Base

target_metadata = Base.metadata


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    # On CockroachDB, INT is INT8, so the dialect reflects a BIGINT column as INTEGER.
    if isinstance(inspected_type, Integer) and isinstance(metadata_type, BigInteger):
        return False
    return None  # let Alembic compare everything else


def include_object(obj, name, type_, reflected, compare_to):
    # CockroachDB sorts NULLs first in ascending indexes, so reflection reports NULLS FIRST where
    # the model says nothing. Compare indexes by name and columns only.
    if type_ == "index" and compare_to is not None:
        return [c.name for c in obj.columns] != [c.name for c in compare_to.columns] or (
            obj.unique != compare_to.unique)
    return True


def run_migrations_online() -> None:
    # Migrations run as the owner (MIGRATION_DATABASE_URL), not as the app's role.
    engine = create_engine(env("MIGRATION_DATABASE_URL"))
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=compare_type,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
