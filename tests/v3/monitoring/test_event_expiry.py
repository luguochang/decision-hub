from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.records import ConditionEvaluation

from .test_checks import NOW
from .test_storage import make_store


def test_unconnected_event_can_expire_without_pretending_event_match(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.clock = lambda: NOW
    monitor_id = str(uuid4())
    spec = MonitorSpec.model_validate(
        {
            "label": "synthetic event expiry",
            "origin": "event",
            "symbol": "BTC-USDT-PERP",
            "horizon": "24h",
            "expires_at": NOW + timedelta(minutes=2),
            "condition": {
                "kind": "event_phase",
                "event_id": "synthetic",
                "pack_id": "cpi-v1",
                "family": "CPI",
                "phase": "release",
            },
        }
    )
    store.create(monitor_id, spec, command_id=str(uuid4()))
    store.clock = lambda: NOW + timedelta(minutes=3)
    result = store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=store.clock(),
        evaluation=ConditionEvaluation(
            result="expired", checked_at=store.clock(), evaluation_version="synthetic"
        ),
    )
    assert result.trigger is None and store.pending_actions() == ()
    view = store.get(monitor_id)
    assert view is not None and view.status == "expired"
