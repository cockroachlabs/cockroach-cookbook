"""Why the CHECK constraint matters even though CockroachDB defaults to SERIALIZABLE.

Runs 20 naive transfers at once (read the balance, check it in Python, then write) that each
try to spend 300 of an account's 1,000, in three setups, and prints what happened:

  1. READ COMMITTED, no CHECK constraint
  2. READ COMMITTED, with CHECK (balance >= 0)
  3. SERIALIZABLE, no CHECK constraint, no retries

It uses its own database, ledger_isolation_demo, and drops nothing else.
Run it with: python scripts/isolation-demo.py
"""

import sys
import threading
from collections import Counter
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ledger.config import env  # noqa: E402

url = make_url(env("MIGRATION_DATABASE_URL"))
admin = url.set(drivername="postgresql").render_as_string(hide_password=False)
demo = url.set(drivername="postgresql", database="ledger_isolation_demo").render_as_string(hide_password=False)

with psycopg.connect(admin, autocommit=True) as c:
    c.execute("CREATE DATABASE IF NOT EXISTS ledger_isolation_demo")
with psycopg.connect(demo, autocommit=True) as c:
    c.execute("CREATE TABLE IF NOT EXISTS no_check (id INT PRIMARY KEY, balance INT8 NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS with_check (id INT PRIMARY KEY, balance INT8 NOT NULL CHECK (balance >= 0))")


def run(table: str, isolation: str, workers: int = 20) -> None:
    with psycopg.connect(demo, autocommit=True) as c:
        c.execute(f"UPSERT INTO {table} VALUES (1, 1000), (2, 0)")
    outcomes, lock = Counter(), threading.Lock()
    start = threading.Barrier(workers)

    def naive_transfer() -> None:
        with psycopg.connect(demo) as c:
            c.execute(f"SET default_transaction_isolation = '{isolation}'")
            c.commit()
            start.wait()
            try:
                with c.transaction():
                    balance = c.execute(f"SELECT balance FROM {table} WHERE id = 1").fetchone()[0]
                    if balance < 300:
                        result = "insufficient funds"
                    else:
                        c.execute(f"UPDATE {table} SET balance = balance - 300 WHERE id = 1")
                        c.execute(f"UPDATE {table} SET balance = balance + 300 WHERE id = 2")
                        result = "committed"
            except psycopg.errors.CheckViolation:
                result = "rejected by CHECK"
            except psycopg.errors.SerializationFailure:
                result = "40001, needs a retry"
            with lock:
                outcomes[result] += 1

    threads = [threading.Thread(target=naive_transfer) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with psycopg.connect(demo) as c:
        balance = c.execute(f"SELECT balance FROM {table} WHERE id = 1").fetchone()[0]
    check = "with CHECK" if table == "with_check" else "no CHECK"
    print(f"{isolation.upper():15} {check:11} balance {balance:>6}   {dict(outcomes)}")


run("no_check", "read committed")
run("with_check", "read committed")
run("no_check", "serializable")
