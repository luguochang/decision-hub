"""CPI两轴不冒充五族，事件目标不借普通asof+H或未来价格。"""

from datetime import timedelta
from itertools import product

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.event_family import build_event_target, load_cpi_pack, match_scenario
from tests.v3.forecast.test_event_support import NOW, RELATIONS


def test_cpi_pack_is_an_unverified_hypothesis_and_partition_is_exhaustive() -> None:
    pack = load_cpi_pack()
    assert pack.family == "CPI" and pack.metric_ids == ("cpi_headline_mom", "cpi_core_mom")
    assert pack.known_at is None and pack.primary_refs == ()
    assert len(pack.template.nodes) == 5 and len(pack.template.edges) == 4
    assert pack.template.causal_established is False
    assert {match_scenario(pack.partition, atom) for atom in product(RELATIONS, repeat=2)} == {
        "both_above",
        "both_below",
        "other",
    }
    assert match_scenario(pack.partition, (None, "above_consensus")) is None
    with pytest.raises(CoreError):
        match_scenario(pack.partition, ("above_consensus",))


@pytest.mark.parametrize("horizon,hours", [("4h", 4), ("24h", 24), ("72h", 72)])
def test_release_target_has_no_future_price_and_differs_from_prepare_window(
    horizon: str, hours: int
) -> None:
    scheduled = NOW + timedelta(days=2)
    target = build_event_target(
        symbol="BTC-USDT-PERP", horizon=horizon, scheduled_at=scheduled, pre_cutoff=NOW
    )
    assert target.reference_open_at == scheduled - timedelta(minutes=1)
    assert target.reference_close_at == scheduled and target.target_end == scheduled + timedelta(
        hours=hours
    )
    assert target.reference_price is None and target.reference_observation_id is None
    assert target.neutral_threshold == "0.005"
    with pytest.raises(ValueError):
        type(target).model_validate(
            {**target.model_dump(mode="python"), "target_end": NOW + timedelta(hours=hours)}
        )
    with pytest.raises(ValueError):
        type(target).model_validate({**target.model_dump(mode="python"), "reference_price": "100"})


@pytest.mark.parametrize("damage", ["equal_cutoff", "seconds", "naive", "unknown_horizon"])
def test_bad_event_target_is_rejected(damage: str) -> None:
    scheduled = NOW + timedelta(days=2)
    with pytest.raises(CoreError):
        build_event_target(
            symbol="BTC-USDT-PERP",
            horizon="1h" if damage == "unknown_horizon" else "4h",
            scheduled_at=scheduled.replace(tzinfo=None)
            if damage == "naive"
            else scheduled + timedelta(seconds=1)
            if damage == "seconds"
            else scheduled,
            pre_cutoff=scheduled if damage == "equal_cutoff" else NOW,
        )
