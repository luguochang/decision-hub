from __future__ import annotations

import importlib
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import fmean, pstdev
from typing import Any

import pytest

NOW = datetime(2026, 11, 2, 4, tzinfo=UTC)


def api(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError:
        pytest.fail(f"full funding implementation missing: {name}")


def observation(venue: str, at: datetime, rate: Decimal, **extra: Any) -> Any:
    return api("packages.kernel.decision_hub_kernel.ports.positioning_full").FundingObservationV1(
        symbol="BTCUSDT",
        venue=venue,
        rate=rate,
        period_end=at,
        available_at=at,
        cadence_seconds=28800,
        source_url="https://www.okx.com/api/v5/public/funding-rate-history",
        raw_sha256="a" * 64,
        **extra,
    )


def history(now: datetime = NOW) -> list[Any]:
    rows = []
    # Current t is 04UTC; reference events are the actual 00/08/16 settlement cycle.
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=91)
    for index in range(274):
        at = start + timedelta(hours=index * 8)
        for venue, value in (
            ("binance", (index % 17 - 8) / 10000),
            ("okx", ((index * 7) % 23 - 11) / 2000),
        ):
            rows.append(observation(venue, at, Decimal(str(value)), kind="reference"))
    for venue, value in (("binance", "0.0009"), ("okx", "-0.0015")):
        rows.append(
            observation(
                venue,
                now,
                Decimal(value),
                kind="current",
                settlement_at=now.replace(hour=8, minute=0, second=0, microsecond=0),
            )
        )
    return rows


@pytest.mark.parametrize("point", range(10))
def test_ten_warm_points_match_independent_same_window_oracle(point: int) -> None:
    now = NOW + timedelta(minutes=point * 5)
    rows = history(now)
    result = api(
        "packages.kernel.decision_hub_kernel.application.positioning_funding"
    ).compute_funding(rows, as_of=now)
    values = {}
    for venue in ("binance", "okx"):
        references = [
            float(row.rate)
            for row in rows
            if row.venue == venue
            and row.kind == "reference"
            and now - timedelta(days=90) <= row.period_end < now
        ]
        current = next(
            float(row.rate) for row in rows if row.venue == venue and row.kind == "current"
        )
        values[venue] = (references, fmean(references), pstdev(references), current)
    expected = sum((data[3] - data[1]) / data[2] for data in values.values()) / 2
    paired = [
        sum(
            (values[venue][0][i] - values[venue][1]) / values[venue][2]
            for venue in ("binance", "okx")
        )
        / 2
        for i in range(270)
    ]
    percentile = (
        sum(value < expected for value in paired) + sum(value <= expected for value in paired)
    ) / (2 * len(paired))
    assert result.f3 == pytest.approx(expected, abs=1e-12)
    assert result.f3_percentile == pytest.approx(percentile, abs=1e-12)
    assert result.funding == pytest.approx(-0.0003)
    assert result.per_venue["binance"].reference_count == 270
    assert result.per_venue["okx"].reference_count == 270
    assert not result.missing


@pytest.mark.parametrize("damage", ["no_okx", "hole", "future", "constant", "cadence", "cycle"])
def test_missing_or_incompatible_second_source_never_falls_back_to_binance(damage: str) -> None:
    rows = history()
    if damage == "no_okx":
        rows = [row for row in rows if row.venue != "okx"]
    elif damage == "hole":
        rows = [
            row
            for row in rows
            if not (row.venue == "okx" and row.period_end == NOW.replace(hour=0))
        ]
    else:
        edited = []
        for row in rows:
            changes = {}
            if row.venue == "okx":
                if damage == "future":
                    changes["available_at"] = NOW + timedelta(days=1)
                if damage == "constant" and row.kind == "reference":
                    changes["rate"] = Decimal("0.001")
                if damage == "cadence":
                    changes["cadence_seconds"] = 14400
                if damage == "cycle" and row.kind == "current":
                    changes["settlement_at"] = NOW.replace(hour=16)
            edited.append(row.model_copy(update=changes))
        rows = edited
    result = api(
        "packages.kernel.decision_hub_kernel.application.positioning_funding"
    ).compute_funding(rows, as_of=NOW)
    assert result.f3 is None
    assert result.f3_percentile is None
    assert result.missing


def test_duplicate_poll_has_no_weight_and_conflicting_same_identity_is_rejected() -> None:
    module = api("packages.kernel.decision_hub_kernel.application.positioning_funding")
    rows = history()
    before = module.compute_funding(rows, as_of=NOW)
    duplicate = rows[10].model_copy(update={"available_at": NOW})
    assert module.compute_funding([*rows, duplicate], as_of=NOW) == before
    with pytest.raises(ValueError, match="conflict"):
        module.compute_funding(
            [*rows, rows[10].model_copy(update={"rate": Decimal(99)})], as_of=NOW
        )


def test_mirror_has_complementary_midrank_even_with_ties() -> None:
    module = api("packages.kernel.decision_hub_kernel.application.positioning_funding")
    rows = history()
    before = module.compute_funding(rows, as_of=NOW)
    after = module.compute_funding(
        [row.model_copy(update={"rate": -row.rate}) for row in rows], as_of=NOW
    )
    assert after.f3 == pytest.approx(-before.f3)
    assert after.f3_percentile == pytest.approx(1 - before.f3_percentile)


def legacy() -> Any:
    cls = api(
        "packages.kernel.decision_hub_kernel.application.positioning_features"
    ).PositioningFeaturesV1
    values = dict(
        f3=99.0,
        f3_percentile=1.0,
        funding=-0.01,
        funding_previous_24h=0.01,
        f1_24h=-0.08,
        f4=0.9,
        f1_24h_percentile=0.9,
        f2="down_oi_up",
        f9=None,
        rv_percentile=None,
        oi_percentile=None,
    )
    return cls(NOW, values, 1.0, 0.5, "C", {}, ())


def test_complete_composer_requires_liquidation_and_preserves_legacy_proxy() -> None:
    module = api("packages.kernel.decision_hub_kernel.application.positioning_full_features")
    result = api(
        "packages.kernel.decision_hub_kernel.application.positioning_funding"
    ).compute_funding(history(), as_of=NOW)
    result = result.model_copy(update={"funding": -0.001, "funding_previous_24h": 0.001})
    old = legacy()
    unknown = module.compose_full_features(old, result, {"truth": "unknown", "reason": "cold"})
    confirmed = module.compose_full_features(old, result, {"truth": "true", "source": "current"})
    assert unknown.state_conditions["C"] == "unknown"
    assert unknown.state != "C"
    assert confirmed.state == "C"
    assert confirmed.state_conditions["C"] == "true"
    assert confirmed.values["f3"] != 99.0
    assert old.values["f3"] == 99.0 and old.state == "C"
    assert not isinstance(confirmed, type(old))
    assert confirmed.model_dump(mode="json")["feature_semantics"] == "positioning-live-full.v2"


def test_nonfinite_or_naive_source_observation_is_rejected() -> None:
    with pytest.raises(ValueError):
        observation("okx", NOW, Decimal("NaN"), kind="reference")
    with pytest.raises(ValueError):
        observation("okx", NOW.replace(tzinfo=None), Decimal(1), kind="reference")
    assert math.isfinite(float(Decimal("0.01")))


def test_funding_result_contract_rejects_a_missing_second_source_summary() -> None:
    module = api("packages.kernel.decision_hub_kernel.application.positioning_funding")
    port = api("packages.kernel.decision_hub_kernel.ports.positioning_full")
    body = module.compute_funding(history(), as_of=NOW).model_dump(mode="json")
    del body["per_venue"]["okx"]
    with pytest.raises(ValueError, match="two_source"):
        port.FundingFeaturesV2.model_validate(body)


def test_real_settlement_millisecond_jitter_can_give_271_complete_reference_events() -> None:
    now = NOW.replace(hour=0, microsecond=5000)
    start = now.replace(microsecond=0) - timedelta(days=90)
    rows = []
    for index in range(271):
        at = start + timedelta(hours=index * 8, milliseconds=9 if index == 0 else 2)
        for venue, multiplier in (("binance", 1), ("okx", 3)):
            rows.append(
                observation(
                    venue, at, Decimal((index % 13 - 6) * multiplier) / 10000, kind="reference"
                )
            )
    rows.extend(
        observation(
            venue,
            now,
            Decimal("0.01"),
            kind="current",
            settlement_at=now.replace(hour=8, microsecond=0),
        )
        for venue in ("binance", "okx")
    )
    result = api(
        "packages.kernel.decision_hub_kernel.application.positioning_funding"
    ).compute_funding(rows, as_of=now)
    assert result.f3 is not None and result.f3_percentile is not None
    assert result.per_venue["binance"].reference_count == result.paired_reference_count == 271
    assert not result.missing


def test_paired_reference_uses_complete_common_cycles_when_one_boundary_is_unpaired() -> None:
    now = NOW.replace(hour=0, microsecond=5000)
    start = now.replace(microsecond=0) - timedelta(days=90)
    rows = []
    for index in range(271):
        at = start + timedelta(hours=index * 8, milliseconds=9 if index == 0 else 2)
        for venue, multiplier in (("binance", 1), ("okx", 3)):
            if index == 0 and venue == "okx":
                continue
            rows.append(
                observation(
                    venue, at, Decimal((index % 13 - 6) * multiplier) / 10000, kind="reference"
                )
            )
    rows.extend(
        observation(
            venue,
            now,
            Decimal("0.01"),
            kind="current",
            settlement_at=now.replace(hour=8, microsecond=0),
        )
        for venue in ("binance", "okx")
    )
    result = api(
        "packages.kernel.decision_hub_kernel.application.positioning_funding"
    ).compute_funding(rows, as_of=now)
    assert result.f3 is not None and result.f3_percentile is not None
    assert result.per_venue["binance"].reference_count == 271
    assert result.per_venue["okx"].reference_count == result.paired_reference_count == 270
    assert not result.missing
