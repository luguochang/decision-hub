from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.monitoring.models import MonitorSpec
from packages.core_v3.monitoring.notification_storage import NotificationStore
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def spec() -> MonitorSpec:
    return MonitorSpec.model_validate(
        {
            "label": "BTC 跌破后提醒",
            "origin": "manual_price",
            "symbol": "BTC-USDT-PERP",
            "horizon": "24h",
            "condition": {
                "kind": "price_crossing",
                "direction": "below",
                "threshold": "80000.000000000000000001",
            },
            "notifications": ({"channel": "email", "profile_id": "desk", "profile_revision": 1},),
            "create_followup": False,
        }
    )


@dataclass
class Environment:
    monitors: MonitorStore
    notifications: NotificationStore
    client: TestClient


def environment(path: Path) -> Environment:
    artifacts = ArtifactStore(path / "api.sqlite3", path / "artifacts")
    monitors = MonitorStore(artifacts.db_path, artifacts=artifacts, clock=lambda: NOW)
    notifications = NotificationStore(monitors)
    app = create_app(db_path=artifacts.db_path, monitors=monitors, notifications=notifications)
    return Environment(monitors, notifications, TestClient(app))
