"""显式 PAPER 假设与原始资金费身份不能在冻结时被改写。"""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from packages.core_v3.feature_store.funding_adapter import funding_data, funding_source_id
from packages.core_v3.forecast.plan_cost_models import (
    FundingQuote,
    PlanCostInputs,
    initial_paper_cost_policy,
)

from ..feature_store.test_funding_quote import KNOWN, RAW, SYMBOL


def quote() -> FundingQuote:
    data = funding_data(SYMBOL, RAW)
    return FundingQuote.model_validate(
        {
            "symbol": SYMBOL,
            "known_at": KNOWN,
            "source_id": funding_source_id(SYMBOL, RAW),
            "funding_rate": data["funding_rate"],
            "funding_time": KNOWN + timedelta(hours=1),
            "next_funding_time": KNOWN + timedelta(hours=2),
            "raw": RAW,
        }
    )


def inputs() -> PlanCostInputs:
    as_of = KNOWN + timedelta(seconds=1)
    return PlanCostInputs(
        run_id="synthetic-cost",
        symbol=SYMBOL,
        horizon="4h",
        as_of=as_of,
        target_end=as_of + timedelta(hours=4),
        policy=initial_paper_cost_policy(KNOWN - timedelta(seconds=1)),
        quote=quote(),
    )


def test_paper_policy_explicit_and_full_manifest_round_trip() -> None:
    frozen = inputs()
    assert frozen.policy.taker_entry_rate == frozen.policy.taker_exit_rate == "0.0005"
    assert frozen.policy.label == "PAPER成本政策，非账户实测费率"
    assert frozen.policy.basis == "paper_cost_policy"
    assert frozen.quote.funding_time > frozen.quote.known_at
    assert len(frozen.manifest_sha256) == 64
    assert "manifest_sha256" not in frozen.model_dump()
    assert PlanCostInputs.model_validate_json(frozen.model_dump_json()) == frozen


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("taker_entry_rate", "NaN"),
        ("taker_exit_rate", "-0.1"),
        ("configured_at", KNOWN.replace(tzinfo=None)),
        ("source_uri", "file:///fake"),
    ],
)
def test_invalid_paper_policy_rejected(field: str, value: object) -> None:
    data = inputs().policy.model_dump()
    data[field] = value
    with pytest.raises((ValidationError, ValueError)):
        type(inputs().policy).model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("funding_rate", "0"),
        ("source_id", "wrong"),
        ("next_funding_time", KNOWN),
        ("symbol", "ETH-USDT-PERP"),
    ],
)
def test_quote_derived_fields_bound_to_actual_raw(field: str, value: object) -> None:
    data = quote().model_dump()
    data[field] = value
    with pytest.raises((ValidationError, ValueError)):
        FundingQuote.model_validate(data)


@pytest.mark.parametrize("damage", ["equal_quote", "equal_policy", "target", "symbol"])
def test_future_policy_quote_or_wrong_target_cannot_backfill_old_run(damage: str) -> None:
    frozen = inputs()
    data = frozen.model_dump()
    if damage == "equal_quote":
        data["as_of"] = KNOWN
        data["target_end"] = KNOWN + timedelta(hours=4)
    elif damage == "equal_policy":
        data["policy"] = initial_paper_cost_policy(frozen.as_of)
    elif damage == "target":
        data["target_end"] = frozen.target_end + timedelta(microseconds=1)
    else:
        data["symbol"] = "ETH-USDT-PERP"
    with pytest.raises((ValidationError, ValueError)):
        PlanCostInputs.model_validate(data)
