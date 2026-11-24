import logging
from typing import Callable, TypeVar

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy_cockroachdb import run_transaction

from .config import env

T = TypeVar("T")
log = logging.getLogger("ledger")

engine = create_engine(
    env("DATABASE_URL"),
    # A fixed-size pool whose connections are replaced every 5 minutes, as the
    # CockroachDB connection-pooling guidance suggests starting with.
    pool_size=20,
    max_overflow=0,
    pool_recycle=300,
    pool_pre_ping=True,
    # Statement statistics in the DB Console group by application name.
    connect_args={"application_name": "ledger-api"},
)
SessionLocal = sessionmaker(engine)

# run_transaction retries forever with no backoff unless you say otherwise.
MAX_RETRIES = 20
MAX_BACKOFF_SECONDS = 1


def transaction(fn: Callable[[Session], T]) -> T:
    """Run fn in one SERIALIZABLE transaction, retrying it when CockroachDB returns 40001.

    fn can run more than once, so it must do nothing but database work: no HTTP calls,
    no emails, no in-memory state that a retry would see twice.
    """
    attempts = 0

    def attempt(session: Session) -> T:
        nonlocal attempts
        attempts += 1
        return fn(session)

    with SessionLocal() as session:
        result = run_transaction(session, attempt, max_retries=MAX_RETRIES, max_backoff=MAX_BACKOFF_SECONDS)
    if attempts > 1:
        log.info("transaction committed after %d retries", attempts - 1)
    return result
