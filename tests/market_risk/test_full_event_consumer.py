from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from packages.kernel.decision_hub_kernel.application.positioning_event_context import (
    attach_event_market_context,
)
from packages.kernel.decision_hub_kernel.application.positioning_live_full import (
    bind_unavailable_result,
)
from packages.kernel.decision_hub_kernel.application.positioning_runtime import (
    PositioningRuntimeStore,
    _empty,  # pyright: ignore[reportPrivateUsage] -- original unavailable-row fixture
)

NOW = datetime(2026, 11, 2, tzinfo=UTC)


def test_current_event_v2_never_uses_flat_proxy_crowding(tmp_path: Path) -> None:
    row = _empty("BTCUSDT") | dict(as_of=NOW.isoformat(),
        crowding={"long": .99, "short": .01}, state="A")
    row = bind_unavailable_result(row, tmp_path)
    store = PositioningRuntimeStore(tmp_path)
    store.save([row], as_of=NOW)
    result = attach_event_market_context(dict(events=[dict(event_id="event")]), store, as_of=NOW)
    current = result["events"][0]["market_context"]
    assert current["crowding"] == {"long": None, "short": None}
    assert current["state"] == "unknown"
    assert current["feature_semantics"] == "positioning-live-full.v2"
    assert any("full" in reason for reason in current["gaps"])


def test_current_event_v1_keeps_its_own_proxy_contract(tmp_path: Path) -> None:
    row = _empty("BTCUSDT") | dict(as_of=NOW.isoformat(),
        crowding={"long": .9, "short": .1}, state="A")
    store = PositioningRuntimeStore(tmp_path)
    store.save([row], as_of=NOW)
    current = attach_event_market_context(dict(events=[{}]), store, as_of=NOW)["events"][0][
        "market_context"]
    assert current["crowding"] == {"long": .9, "short": .1}
    assert "feature_semantics" not in current and "state" not in current
