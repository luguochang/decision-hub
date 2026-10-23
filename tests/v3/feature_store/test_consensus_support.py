"""完整的合成 TE REST 形状；不冒充真实经济学家调查。"""

from datetime import UTC, date, datetime
from pathlib import Path

from packages.core_v3.feature_store.consensus_models import ConsensusQuery, MetricSpec
from packages.core_v3.research.artifacts import ArtifactStore

KNOWN = datetime(2026, 10, 24, 1, tzinfo=UTC)
METRIC = MetricSpec(
    metric_id="us.cpi.headline.yoy",
    family="CPI",
    country="United States",
    ticker="SYNTHETIC-CPI-YOY",
    category="Inflation Rate",
    event="Inflation Rate YoY",
    unit="%",
)
RAW: dict[str, object] = {
    "CalendarId": "synthetic-123",
    "Date": "2026-11-12T13:30:00",
    "Country": "United States",
    "Category": "Inflation Rate",
    "Event": "Inflation Rate YoY",
    "Reference": "Oct",
    "ReferenceDate": "2026-10-31T00:00:00",
    "Source": "Synthetic statistical agency",
    "SourceURL": "https://example.com/synthetic-cpi",
    "Actual": "",
    "Previous": "3.1%",
    "Forecast": "3.2%",
    "TEForecast": "3.3%",
    "URL": "/synthetic/inflation-rate",
    "DateSpan": "0",
    "Importance": 3,
    "LastUpdate": "2026-10-23T12:00:00",
    "Revised": "3.0%",
    "Currency": "",
    "Unit": "%",
    "Ticker": "SYNTHETIC-CPI-YOY",
    "Symbol": "SYNTHETIC-CPI-YOY",
}


def query(*metrics: MetricSpec) -> ConsensusQuery:
    return ConsensusQuery(
        start=date(2026, 10, 1), end=date(2026, 11, 30), metrics=metrics or (METRIC,)
    )


def artifacts(root: Path, db_path: Path | None = None) -> ArtifactStore:
    return ArtifactStore(db_path or root / "features.db", root / "artifacts")
