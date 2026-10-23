"""渲染测试走完整临时发布主链，行情和原生模型事件均为合成材料。"""

import base64
import hashlib
from dataclasses import asdict
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

from packages.core_v3.reporting.snapshot_models import (
    ResearchSnapshot,
    SnapshotArtifact,
    canonical_bytes,
)
from packages.core_v3.reporting.storage import ReportStore, StoredReport
from packages.core_v3.research.runner import ResearchRunner
from packages.core_v3.research.stage_publish import PublishStage
from packages.core_v3.research.state_machine import ResearchStage

from ..research.test_review_stage import review_runner
from ..research.test_review_stage_support import ReviewHarness


async def stored_case(value: ReviewHarness, tmp_path: Path) -> StoredReport:
    env = value.forecast.env
    await review_runner(value).run_until("r1", ResearchStage.REVIEW)
    reports = ReportStore(env.runs.db_path, tmp_path / "html-reports")
    stage = PublishStage(
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        reports,
        workspace_path=value.workspace,
        session_logs=env.logs,
    )
    complete = await ResearchRunner(env.runs, {ResearchStage.PUBLISH: stage}).run_until(
        "r1", ResearchStage.PUBLISH
    )
    report_id = complete.checkpoint["report_id"]
    assert isinstance(report_id, str)
    stored = reports.get_published(report_id)
    assert stored is not None
    return stored


def with_sources(
    stored: StoredReport, value: ReviewHarness, uris: tuple[str, ...]
) -> ResearchSnapshot:
    artifacts = value.forecast.env.artifacts
    originals: list[SnapshotArtifact] = []
    for index, uri in enumerate(uris):
        raw = f"synthetic source {index}".encode()
        observation = artifacts.put(
            raw,
            source_id=f"synthetic:uri:{index}",
            source_uri=uri,
            known_at=stored.snapshot.body.run.as_of - timedelta(seconds=1),
            media_type="text/plain",
        )
        metadata = asdict(observation)
        originals.append(
            SnapshotArtifact.model_validate(
                {
                    **metadata,
                    "byte_length": len(raw),
                    "content_b64": base64.b64encode(raw).decode(),
                }
            )
        )
    body = stored.snapshot.body.model_copy(
        update={
            "artifacts": (*stored.snapshot.body.artifacts, *originals),
        }
    )
    return ResearchSnapshot(
        schema_version=1,
        body=body,
        body_sha256=hashlib.sha256(canonical_bytes(body.model_dump(mode="json"))).hexdigest(),
    )


class Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.links: list[str] = []
        self.attributes: list[tuple[str, str | None]] = []
        self.snapshot_text: list[str] = []
        self.in_snapshot = False
        self.scripts: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        self.attributes.extend(attrs)
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href") is not None:
            self.links.append(str(attributes["href"]))
        if tag == "script":
            self.scripts.append(attributes)
        if tag == "script" and attributes.get("id") == "report-snapshot":
            self.in_snapshot = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self.in_snapshot = False

    def handle_data(self, data: str) -> None:
        if self.in_snapshot:
            self.snapshot_text.append(data)
