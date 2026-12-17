from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.cassette_storage import CassetteStore
from tests.v3.monitoring.test_monitor_plan_v4 import prepare_plan_monitor


async def test_actual_published_template_is_bound_and_missing_report_does_not_block_disable(
    feature_store: FeatureStore, db_path: Path, tmp_path: Path, cassette: CassetteStore
) -> None:
    monitors, _plan, report, _clock, spec, monitor_id = await prepare_plan_monitor(
        feature_store, db_path, tmp_path, cassette
    )
    reports = monitors.reports
    assert reports is not None
    client = TestClient(create_app(monitors=monitors, reports=reports))
    result = client.get(f"/api/v3/monitor-report-template/{report.record.report_id}")
    assert result.status_code == 200, result.text
    assert result.json()["source_report"] == spec.model_dump(mode="json")["source_report"]
    assert result.json()["condition"] == spec.model_dump(mode="json")["condition"]
    invalid = spec.model_dump(mode="json")
    invalid["source_report"]["snapshot_sha256"] = "0" * 64
    body = {"monitor_id": str(uuid4()), "command_id": str(uuid4()), "spec": invalid}
    assert client.post("/api/v3/monitors", json=body).status_code == 409
    original = reports.directory / (report.record.snapshot_sha256 + ".json")
    unavailable = original.with_suffix(".temporarily_unavailable")
    original.rename(unavailable)
    try:
        detail = client.get(f"/api/v3/monitors/{monitor_id}")
        assert detail.status_code == 200 and detail.json()["source_state"] == "unavailable"
        disabled = client.post(
            f"/api/v3/monitors/{monitor_id}/disable",
            json={
                "command_id": str(uuid4()),
                "expected_revision": 1,
                "expected_generation": 1,
            },
        )
        assert disabled.status_code == 200
        assert disabled.json()["current"]["status"] == "disabled"
    finally:
        unavailable.rename(original)
