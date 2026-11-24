import psycopg
import pytest
from psycopg.errors import SerializationFailure

from oncall import run_transaction
from scenarios import apply_schema, connect, crowd, two_doctors


@pytest.fixture(scope="session", autouse=True)
def schema():
    with connect() as conn:
        apply_schema(conn)


def test_read_committed_allows_write_skew():
    r = two_doctors("read-committed")
    assert r["abe"][0] == r["betty"][0] == "granted"
    assert r["on_call"] == 0


def test_serializable_rejects_the_second_writer():
    r = two_doctors("serializable")
    assert r["abe"][0] == "granted"
    assert r["betty"] == ("40001", 1)
    assert r["on_call"] == 1


def test_retry_rereads_and_declines():
    r = two_doctors("serializable-retry")
    assert r["abe"][0] == "granted"
    assert r["betty"] == ("declined", 2)
    assert r["on_call"] == 1


def test_for_update_keeps_the_rule_at_read_committed():
    r = two_doctors("read-committed-for-update")
    assert r["betty"] == ("granted", 1)
    assert r["abe"] == ("declined", 1)
    assert r["on_call"] == 1


@pytest.mark.parametrize("setup", ["serializable-retry", "read-committed-for-update"])
def test_five_doctors_at_once_leave_one_on_call(setup):
    assert crowd(setup) == (4, 1)


def test_other_errors_are_not_retried():
    attempts = []
    with connect() as conn, pytest.raises(psycopg.errors.DivisionByZero):
        run_transaction(conn, lambda c, n: attempts.append(n) or c.execute("SELECT 1 / 0"))
    assert attempts == [1]


def test_gives_up_after_max_retries():
    attempts = []
    with connect() as conn, pytest.raises(SerializationFailure):
        conn.execute("SET inject_retry_errors_enabled = true")
        run_transaction(conn, lambda c, n: attempts.append(n) or c.execute("SELECT 1"),
                        max_retries=3, base_delay=0.001)
    assert attempts == [1, 2, 3, 4]
