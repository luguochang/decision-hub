"""每个账户的初始贷记只出现一次，读取校验包含原始身份与完整哈希前缀。"""

import hashlib
from datetime import datetime
from typing import Literal

from pydantic import Field

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.models import (
    EMPTY_HASH,
    AccountIdentity,
    PaperModel,
    Sha256,
    canonical_bytes,
    digest,
)

type LedgerRow = tuple[str, int, str, str, str, str, str, str]


class LedgerPayload(PaperModel):
    schema_version: Literal[1] = 1
    account_id: str
    sequence: int = Field(ge=0)
    operation_id: str
    kind: Literal["initial_credit"]
    recorded_at: datetime
    cash_delta: Literal["10000"]
    identity_sha256: Sha256
    previous_hash: Sha256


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
    if tuple(result) != (initial_entry(identity),):
        raise mismatch("initial_credit_not_unique_or_missing")
    return tuple(result)
