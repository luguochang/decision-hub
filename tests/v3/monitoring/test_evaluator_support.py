from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from packages.core_v3.monitoring.evaluator_models import (
    EPOCH,
    MINUTE,
    MinuteObservation,
    minute_url,
)
from packages.core_v3.monitoring.models import MonitorSpec, MonitorView, canonical, digest
from packages.core_v3.monitoring.records import ObservationReference
from packages.core_v3.monitoring.storage import MonitorStore
from packages.core_v3.research.artifacts import ArtifactStore

from .test_checks import NOW
from .test_models import manual_spec


def setup(tmp_path: Path, *, kind: str = "price_crossing") -> tuple[MonitorStore, MonitorView]:
    artifacts = ArtifactStore(tmp_path / "eval.sqlite3", tmp_path / "originals")
    store = MonitorStore(artifacts.db_path, artifacts=artifacts, clock=lambda: NOW)
    raw = manual_spec()
    if kind == "price_threshold":
        raw["condition"] = {"kind": kind, "operator": "lt", "threshold": "80000"}
    monitor_id = str(uuid4())
    store.create(monitor_id, MonitorSpec.model_validate(raw), command_id=str(uuid4()))
    view = store.get(monitor_id)
    assert view is not None
    return store, view


def point(
    store: MonitorStore, minute: int, price: str, *, symbol: str = "BTC-USDT-PERP"
) -> MinuteObservation:
    closed = NOW + minute * MINUTE
    raw = [
        str((closed - MINUTE - EPOCH) // timedelta(milliseconds=1)),
        price,
        price,
        price,
        price,
        "1",
        "1",
        "1",
        "1",
    ]
    asset = "BTC" if symbol.startswith("BTC") else "ETH"
    source = f"okx:history-candles:{asset}-USDT-SWAP:{digest(raw)}"
    uri = minute_url("BTC-USDT-PERP" if symbol.startswith("BTC") else "ETH-USDT-PERP", closed)
    observation = store.artifacts.put(
        canonical(raw).encode(),
        source_id=source,
        source_uri=uri,
        known_at=closed + timedelta(seconds=1),
        media_type="application/json",
    )
    return MinuteObservation.model_validate(
        {
            "symbol": symbol,
            "raw": tuple(raw),
            "source_uri": uri,
            "reference": ObservationReference.from_observation(observation, event_at=closed),
        }
    )
