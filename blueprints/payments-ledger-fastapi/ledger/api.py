import uuid
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

from . import service

app = FastAPI(title="Payments ledger on CockroachDB")

MAX_AMOUNT = 10**15  # minor units; keeps sums far from the INT8 limit


class NewAccount(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    kind: Literal["customer", "external"] = "customer"


class NewTransfer(BaseModel):
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: int = Field(gt=0, le=MAX_AMOUNT)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


def _error(e: Exception) -> HTTPException:
    status = {
        service.NotFound: 404,
        service.InsufficientFunds: 422,
        service.CurrencyMismatch: 422,
        service.IdempotencyKeyReused: 422,
    }[type(e)]
    return HTTPException(status_code=status, detail=str(e))


# Plain `def` routes: FastAPI runs them in its thread pool, which suits the synchronous driver.
@app.post("/accounts", status_code=201)
def create_account(body: NewAccount) -> dict:
    return service.create_account(body.name, body.currency, body.kind)


@app.get("/accounts/{account_id}")
def get_account(account_id: uuid.UUID) -> dict:
    try:
        return service.get_account(account_id)
    except service.NotFound as e:
        raise _error(e)


@app.get("/accounts/{account_id}/entries")
def list_entries(account_id: uuid.UUID, limit: int = 50) -> list[dict]:
    try:
        return service.list_entries(account_id, min(max(limit, 1), 500))
    except service.NotFound as e:
        raise _error(e)


@app.post("/transfers", status_code=201)
def create_transfer(
    body: NewTransfer,
    response: Response,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=255)],
) -> dict:
    if body.from_account_id == body.to_account_id:
        raise HTTPException(status_code=422, detail="from and to must be different accounts")
    try:
        result = service.transfer(idempotency_key, body.from_account_id, body.to_account_id,
                                  body.amount, body.currency)
    except (service.NotFound, service.InsufficientFunds, service.CurrencyMismatch,
            service.IdempotencyKeyReused) as e:
        raise _error(e)
    if result.replayed:
        response.status_code = 200
    return {**result.transfer, "replayed": result.replayed}
