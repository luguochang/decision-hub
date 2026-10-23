"""HTML下载只走真实发布门禁，并可脱库重新取出完整快照。"""

import json
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from apps.api_v3.main import create_app
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot
from packages.core_v3.research.state_machine import ResearchStage

from .research.test_publish_stage import publish_runner
from .research.test_publish_stage_support import PublicationHarness
from .research.test_publish_stage_support import plan_harness as plan_harness
from .research.test_publish_stage_support import publication_harness as publication_harness
from .research.test_publish_stage_support import review_harness as review_harness
from .test_report_api import no_database


class EmbeddedSnapshot(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inside = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        properties = dict(attrs)
        self.inside = tag == "script" and properties.get("id") == "report-snapshot"
        if self.inside:
            assert properties.get("type") == "application/json"

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self.inside = False

    def handle_data(self, data: str) -> None:
        if self.inside:
            self.parts.append(data)


async def test_html_gate_and_full_offline_payload(
    publication_harness: PublicationHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    value, env = publication_harness, publication_harness.review.forecast.env
    with TestClient(create_app(db_path=env.runs.db_path, reports=value.reports)) as client:
        assert client.get("/api/v3/reports/report-" + "0" * 64 + "/html").status_code == 404
    run = await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    report_id = run.checkpoint["report_id"]
    assert isinstance(report_id, str)
    with TestClient(create_app(db_path=env.runs.db_path, reports=value.reports)) as client:
        response = client.get(f"/api/v3/reports/{report_id}/html")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["content-type"].startswith("text/html")
    assert "PAPER" in response.text and "独立审核" in response.text
    assert "<script src=" not in response.text and 'href="https://fonts.' not in response.text
    parser = EmbeddedSnapshot()
    parser.feed(response.text)
    assert parser.parts
    with monkeypatch.context() as isolated:
        isolated.setattr("sqlite3.connect", no_database)
        snapshot = ResearchSnapshot.model_validate_json("".join(parser.parts))
    assert snapshot.body.run.run_id == "r1" and len(snapshot.body.session_logs) == 5
    assert json.loads("".join(parser.parts))["body_sha256"] == snapshot.body_sha256
