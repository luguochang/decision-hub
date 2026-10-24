"""每个账户的初始贷记只出现一次，读取校验包含原始身份与完整哈希前缀。"""

import hashlib
from datetime import datetime
from decimal import localcontext
from typing import Literal, Self, cast

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.models import (
    EMPTY_HASH,
    PAPER_CONTEXT,
    AccountIdentity,
    DecimalText,
    PaperAccount,
    PaperModel,
    Sha256,
    canonical_bytes,
    digest,
    number,
)

type LedgerRow = tuple[str, int, str, str, str, str, str, str]


class LedgerPayload(PaperModel):
    schema_version: Literal[1] = 1
    account_id: str
    sequence: int = Field(ge=0)
    operation_id: str
    kind: Literal["initial_credit", "order_reserve", "order_release", "fill"]
    recorded_at: datetime
    cash_delta: DecimalText
    identity_sha256: Sha256
    previous_hash: Sha256
    reserve_delta: DecimalText | None = None
    order_id: str | None = None
    fill_id: Sha256 | None = None
    fee: DecimalText | None = None
    realized_pnl: DecimalText | None = None

    @model_serializer(mode="wrap")
    def legacy_bytes(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data = cast(dict[str, object], handler(self))
        for key in ("reserve_delta", "order_id", "fill_id", "fee", "realized_pnl"):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    @model_validator(mode="after")
    def delta_identity(self) -> Self:
        if self.kind == "initial_credit":
            if (
                self.cash_delta != "10000"
                or self.sequence != 0
                or self.reserve_delta is not None
                or self.order_id is not None
            ):
                raise ValueError("初始贷记必须保持原身份与字节。")
        elif self.kind == "fill":
            if (
                self.sequence == 0
                or not self.order_id
                or self.fill_id is None
                or self.fee is None
                or self.realized_pnl is None
                or self.reserve_delta is None
            ):
                raise ValueError("成交账本必须绑定明确订单、成交、费用、盈亏和预留释放。")
            with localcontext(PAPER_CONTEXT):
                if (
                    number(self.fee) < 0
                    or number(self.reserve_delta) > 0
                    or number(self.cash_delta) != number(self.realized_pnl) - number(self.fee)
                ):
                    raise ValueError("成交现金只能等于已实现PnL减本次费用。")
        elif (
            self.sequence == 0
            or number(self.cash_delta) != 0
            or self.reserve_delta is None
            or not self.order_id
            or (
                number(self.reserve_delta) <= 0
                if self.kind == "order_reserve"
                else number(self.reserve_delta) >= 0
            )
        ):
            raise ValueError("订单预留和释放不得改变现金，必须有明确方向与归属。")
        return self


class LedgerEntry(LedgerPayload):
    entry_hash: Sha256


def mismatch(reason: str) -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "PAPER 既有账本或持仓记录无法校验。", reason=reason)


def entry_body(entry: LedgerEntry) -> dict[str, object]:
    return entry.model_dump(mode="json", exclude={"entry_hash"})


def initial_entry(identity: AccountIdentity) -> LedgerEntry:
    body: dict[str, object] = {
        "schema_version": 1,
        "account_id": identity.account_id,
        "sequence": 0,
        "operation_id": identity.creation_command_id,
        "kind": "initial_credit",
        "recorded_at": identity.created_at,
        "cash_delta": "10000",
        "identity_sha256": digest(identity.model_dump(mode="json")),
        "previous_hash": EMPTY_HASH,
    }
    payload = LedgerPayload.model_validate(body)
    return LedgerEntry(**payload.model_dump(), entry_hash=digest(payload.model_dump(mode="json")))


def order_entry(
    account: PaperAccount,
    *,
    operation_id: str,
    order_id: str,
    reserve_delta: str,
    recorded_at: datetime,
) -> LedgerEntry:
    body = LedgerPayload(
        account_id=account.account_id,
        sequence=account.ledger_sequence + 1,
        operation_id=operation_id,
        order_id=order_id,
        recorded_at=recorded_at,
        kind="order_reserve" if number(reserve_delta) > 0 else "order_release",
        cash_delta="0",
        reserve_delta=reserve_delta,
        identity_sha256=digest(
            AccountIdentity.model_validate(
                account.model_dump(include=set(AccountIdentity.model_fields))
            ).model_dump(mode="json")
        ),
        previous_hash=account.ledger_hash,
    )
    return LedgerEntry(**body.model_dump(), entry_hash=digest(body.model_dump(mode="json")))


def fill_entry(
    account: PaperAccount,
    *,
    operation_id: str,
    order_id: str,
    fill_id: str,
    fee: str,
    realized_pnl: str,
    reserve_delta: str,
    recorded_at: datetime,
) -> LedgerEntry:
    with localcontext(PAPER_CONTEXT):
        cash = str(number(realized_pnl) - number(fee))
    body = LedgerPayload(
        account_id=account.account_id,
        sequence=account.ledger_sequence + 1,
        operation_id=operation_id,
        order_id=order_id,
        fill_id=fill_id,
        kind="fill",
        cash_delta=cash,
        reserve_delta=reserve_delta,
        fee=fee,
        realized_pnl=realized_pnl,
        recorded_at=recorded_at,
        previous_hash=account.ledger_hash,
        identity_sha256=digest(
            AccountIdentity.model_validate(
                account.model_dump(include=set(AccountIdentity.model_fields))
            ).model_dump(mode="json")
        ),
    )
    return LedgerEntry(**body.model_dump(), entry_hash=digest(body.model_dump(mode="json")))


def entry_row(entry: LedgerEntry) -> LedgerRow:
    raw = canonical_bytes(entry_body(entry))
    return (
        entry.account_id,
        entry.sequence,
        entry.operation_id,
        entry.recorded_at.isoformat(),
        raw.decode("utf-8"),
        hashlib.sha256(raw).hexdigest(),
        entry.previous_hash,
        entry.entry_hash,
    )


def verify_entries(identity: AccountIdentity, rows: list[LedgerRow]) -> tuple[LedgerEntry, ...]:
    result: list[LedgerEntry] = []
    previous = EMPTY_HASH
    for index, row in enumerate(rows):
        account_id, sequence, operation, recorded, raw, payload_sha, prior, entry_hash = row
        try:
            payload = LedgerPayload.model_validate_json(raw)
            entry = LedgerEntry(**payload.model_dump(), entry_hash=entry_hash)
            body = entry_body(entry)
            if (
                hashlib.sha256(raw.encode()).hexdigest() != payload_sha
                or canonical_bytes(body).decode() != raw
                or digest(body) != entry_hash
                or prior != previous
                or entry.previous_hash != prior
                or entry.sequence != index
                or sequence != index
                or entry.account_id != identity.account_id
                or account_id != identity.account_id
                or entry.operation_id != operation
                or recorded != entry.recorded_at.isoformat()
                or entry.identity_sha256 != digest(identity.model_dump(mode="json"))
            ):
                raise mismatch("ledger_identity_or_hash")
            result.append(entry)
            previous = entry.entry_hash
        except (ValueError, TypeError) as error:
            raise mismatch("ledger_payload_invalid") from error
    if (
        not result
        or result[0] != initial_entry(identity)
        or any(a.recorded_at > b.recorded_at for a, b in zip(result, result[1:], strict=False))
        or len({entry.operation_id for entry in result}) != len(result)
    ):
        raise mismatch("initial_credit_not_unique_or_missing")
    with localcontext(PAPER_CONTEXT):
        reserve = sum((number(entry.reserve_delta or "0") for entry in result), start=number("0"))
        if reserve < 0:
            raise mismatch("negative_order_reserve")
    return tuple(result)
