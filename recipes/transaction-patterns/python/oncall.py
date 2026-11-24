"""Request leave on CockroachDB without breaking the on-call rule."""
import random
import time

from psycopg import IsolationLevel
from psycopg.errors import SerializationFailure

SERIALIZABLE = IsolationLevel.SERIALIZABLE
READ_COMMITTED = IsolationLevel.READ_COMMITTED


def run_transaction(conn, fn, *, isolation=SERIALIZABLE, max_retries=10,
                    base_delay=0.1, max_delay=3.0):
    """Run fn(conn, attempt) in one transaction; on SQLSTATE 40001, run it again from the start.

    fn may only change the database, because it can run more than once. Any other error,
    including 40003 (the commit's result is unknown), is raised at once.
    """
    conn.isolation_level = isolation
    attempt = 0
    while True:
        attempt += 1
        try:
            with conn.transaction():
                return fn(conn, attempt)
        except SerializationFailure:
            if attempt > max_retries:
                raise
            delay = min(max_delay, base_delay * 2 ** (attempt - 1))
            time.sleep(delay + random.uniform(0, base_delay))


def request_leave(conn, day, doctor_id, *, lock=False, after_read=None):
    """Take doctor_id off call on day if another doctor stays on call. Returns True if granted.

    lock=True reads the day's rows with FOR UPDATE, which READ COMMITTED needs to keep the rule.
    after_read, if given, runs between the read and the write: the demo and tests use it to
    start the other doctor's request at exactly that moment.
    """
    sql = "SELECT doctor_id, on_call FROM schedules WHERE day = %s ORDER BY doctor_id"
    if lock:
        sql += " FOR UPDATE"
    on_call = {doctor for doctor, on in conn.execute(sql, (day,)) if on}
    if after_read:
        after_read()
    if doctor_id not in on_call or len(on_call) < 2:
        return False
    conn.execute("UPDATE schedules SET on_call = false WHERE day = %s AND doctor_id = %s",
                 (day, doctor_id))
    return True
