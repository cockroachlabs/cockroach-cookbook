import uuid

from fastapi.testclient import TestClient

from ledger.api import app

client = TestClient(app)


def account(name: str, kind: str = "customer") -> str:
    r = client.post("/accounts", json={"name": name, "currency": "USD", "kind": kind})
    assert r.status_code == 201
    return r.json()["id"]


def pay(key: str, src: str, dst: str, amount: int):
    return client.post("/transfers", headers={"Idempotency-Key": key},
                       json={"from_account_id": src, "to_account_id": dst, "amount": amount, "currency": "USD"})


def test_transfer_then_replay_returns_the_same_transfer():
    bank, alice = account("Bank", "external"), account("Alice")
    key = f"fund-{uuid.uuid4()}"
    first = pay(key, bank, alice, 5_000)
    again = pay(key, bank, alice, 5_000)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert again.json()["replayed"] is True
    assert client.get(f"/accounts/{alice}").json()["balance"] == 5_000


def test_errors_map_to_http_statuses():
    bank, alice, bob = account("Bank", "external"), account("Alice"), account("Bob")
    pay(f"fund-{uuid.uuid4()}", bank, alice, 100)
    assert pay(f"t-{uuid.uuid4()}", alice, bob, 101).status_code == 422          # insufficient funds
    assert pay(f"t-{uuid.uuid4()}", alice, str(uuid.uuid4()), 1).status_code == 404  # unknown account
    assert pay(f"t-{uuid.uuid4()}", alice, alice, 1).status_code == 422          # same account
    assert pay(f"t-{uuid.uuid4()}", alice, bob, 0).status_code == 422            # validation
    r = client.post("/transfers", json={"from_account_id": alice, "to_account_id": bob, "amount": 1, "currency": "USD"})
    assert r.status_code == 422                                                   # missing Idempotency-Key
