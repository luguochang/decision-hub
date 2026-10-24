from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.evaluator import evaluate
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

from .test_checks import NOW
from .test_evaluator_support import point


def notification_environment(tmp_path: Path, channel: str = "webhook") -> tuple[MonitorStore, str]:
    artifacts = ArtifactStore(tmp_path / "notifications.sqlite3", tmp_path / "artifacts")
    store = MonitorStore(artifacts.db_path, artifacts=artifacts, clock=lambda: NOW)
    monitor_id = str(uuid4())
    spec = MonitorSpec.model_validate(
        {
            "label": "BTC <script> & [复查](javascript:alert(1))\r\nBcc: none",
            "origin": "manual_price",
            "symbol": "BTC-USDT-PERP",
            "horizon": "24h",
            "condition": {"kind": "price_threshold", "operator": "lt", "threshold": "80000"},
            "notifications": (
                {"channel": channel, "profile_id": "explicit", "profile_revision": 1},
            ),
            "create_followup": True,
        }
    )
    store.create(monitor_id, spec, command_id=str(uuid4()))
    view = store.get(monitor_id)
    assert view is not None
    current = point(store, 0, "79999.12345678901234567890123456789")
    store.clock = lambda: NOW + timedelta(seconds=5)
    result = store.record_check(
        monitor_id,
        revision=1,
        generation=1,
        tick_at=NOW,
        evaluation=evaluate(view, tick_at=NOW, checked_at=store.clock(), current=current),
    )
    assert result.trigger is not None
    action = next(item for item in store.pending_actions() if item.kind == "notification")
    return store, action.action_id
