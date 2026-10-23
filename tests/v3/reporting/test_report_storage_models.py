"""发布业务身份不依赖增长的checkpoint或生成时钟。"""

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from packages.core_v3.reporting.report_models import PublicationIdentity, ReportRecord
from packages.core_v3.reporting.snapshot_models import canonical_bytes


def identity() -> PublicationIdentity:
    as_of = datetime(2026, 1, 1, tzinfo=UTC)
    return PublicationIdentity(
        run_id="synthetic-run",
        symbol="BTC-USDT-PERP",
        horizon="4h",
        as_of=as_of,
        target_end=as_of + timedelta(hours=4),
        review_attempt_id="synthetic-review",
        review_input_sha256="a" * 64,
        plan_sha256="b" * 64,
        review_sha256="c" * 64,
    )


def test_report_id_is_canonical_identity_hash_and_utc_equivalent_is_same_business() -> None:
    value = identity()
    expected = hashlib.sha256(canonical_bytes(value.model_dump(mode="json"))).hexdigest()
    assert value.business_sha256 == expected and value.report_id == "report-" + expected
    data = value.model_dump(mode="python")
    data["as_of"] = value.as_of.astimezone(timezone(timedelta(hours=8)))
    data["target_end"] = value.target_end.astimezone(timezone(timedelta(hours=8)))
    assert PublicationIdentity.model_validate(data) == value
    assert PublicationIdentity.model_validate(data).report_id == value.report_id


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "  "),
        ("symbol", "BTC"),
        ("horizon", "1h"),
        ("review_attempt_id", ""),
        ("review_input_sha256", "a" * 63),
        ("plan_sha256", "B" * 64),
        ("review_sha256", "../"),
        ("as_of", "2026-01-01T00:00:00"),
        ("target_end", "2026-01-01T05:00:00Z"),
        ("extra", 1),
    ],
)
def test_invalid_publication_identity_is_rejected(field: str, value: object) -> None:
    data = identity().model_dump(mode="json")
    data[field] = value
    with pytest.raises(ValidationError):
        PublicationIdentity.model_validate_json(json.dumps(data))


def test_report_metadata_is_strict_and_keeps_identity_property() -> None:
    value = identity()
    record = ReportRecord(
        identity=value,
        created_at=value.target_end,
        snapshot_sha256="d" * 64,
        file_sha256="e" * 64,
        byte_length=10,
    )
    assert record.report_id == value.report_id
    assert ReportRecord.model_validate_json(record.model_dump_json()) == record
    for field, item in (("byte_length", True), ("snapshot_sha256", "bad"), ("created_at", "naive")):
        data = record.model_dump(mode="json")
        data[field] = item
        with pytest.raises(ValidationError):
            ReportRecord.model_validate_json(json.dumps(data))
