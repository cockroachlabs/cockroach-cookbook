"""The races the demo prints and the tests check, the same in every language of this project."""
import os
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import psycopg
from psycopg.errors import SerializationFailure

from oncall import READ_COMMITTED, SERIALIZABLE, request_leave, run_transaction

ABE, BETTY = 1, 2
DEFAULT_URL = "postgresql://root@localhost:26257/txn_patterns?sslmode=disable"
SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"

# name -> (isolation, lock with FOR UPDATE, retry on 40001)
SETUPS = {
    "read-committed": (READ_COMMITTED, False, False),
    "serializable": (SERIALIZABLE, False, False),
    "serializable-retry": (SERIALIZABLE, False, True),
    "read-committed-for-update": (READ_COMMITTED, True, False),
}


def connect(url=None):
    return psycopg.connect(url or os.environ.get("DATABASE_URL", DEFAULT_URL), autocommit=True)


def apply_schema(conn):
    conn.execute(SCHEMA.read_text())


def new_day(conn, doctors):
    """A day no other run uses, with every one of doctors on call."""
    day = date.fromordinal(random.randint(date(2100, 1, 1).toordinal(), date(9000, 1, 1).toordinal()))
    for doctor in doctors:
        conn.execute("INSERT INTO schedules (day, doctor_id, on_call) VALUES (%s, %s, true)", (day, doctor))
    return day


def on_call(conn, day):
    return conn.execute("SELECT count(*) FROM schedules WHERE day = %s AND on_call", (day,)).fetchone()[0]


def leave(conn, day, doctor, setup, after_read=None):
    """One doctor's request: ("granted" | "declined" | "40001", attempts)."""
    isolation, lock, retry = SETUPS[setup]
    attempts = 0

    def fn(c, attempt):
        nonlocal attempts
        attempts = attempt
        return request_leave(c, day, doctor, lock=lock, after_read=after_read if attempt == 1 else None)

    try:
        granted = run_transaction(conn, fn, isolation=isolation, max_retries=10 if retry else 0,
                                  base_delay=0.01)
        return ("granted" if granted else "declined", attempts)
    except SerializationFailure:
        return ("40001", attempts)


def two_doctors(setup, url=None):
    """Betty reads the schedule, then Abe's whole request runs, then Betty decides and writes.

    Abe runs in a thread so that, when Betty holds FOR UPDATE locks, he can wait for her.
    """
    with connect(url) as admin, connect(url) as betty, connect(url) as abe:
        day = new_day(admin, [ABE, BETTY])
        result = {}

        def abe_requests():
            worker = threading.Thread(target=lambda: result.__setitem__("abe", leave(abe, day, ABE, setup)))
            worker.start()
            worker.join(timeout=1.0)  # returns at once, unless Abe is waiting for Betty's locks
            result["worker"] = worker

        result["betty"] = leave(betty, day, BETTY, setup, after_read=abe_requests)
        result.pop("worker").join()
        return {"abe": result["abe"], "betty": result["betty"], "on_call": on_call(admin, day)}


def crowd(setup, doctors=5, url=None):
    """Every doctor asks for the same day off at once. Returns (granted, still on call)."""
    with connect(url) as admin:
        ids = list(range(1, doctors + 1))
        day = new_day(admin, ids)

        def one(doctor):
            with connect(url) as conn:
                return leave(conn, day, doctor, setup)[0]

        with ThreadPoolExecutor(doctors) as pool:
            outcomes = list(pool.map(one, ids))
        return outcomes.count("granted"), on_call(admin, day)
