"""Private in-memory native rows; explicit D candidates with physical Main dependencies."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, cast

MAIN = Path("E:/project/study/codex/dsh/decision-hub")
CANDIDATE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MAIN))

from packages.kernel.decision_hub_kernel.ports.market_path import canonical_hash  # noqa: E402
from sqlalchemy import Engine, Table, create_engine, event  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from packages.kernel.decision_hub_kernel.persistence.db import (  # noqa: E402
    Base,
    RawCaptureRecord,
    SourcePollAttemptRecord,
)

PREFIX = "packages.kernel.decision_hub_kernel."
URL = "https://www.bea.gov/news/2026/personal-income-and-outlays-august-2026"
RSS_URL = "https://apps.bea.gov/rss/rss.xml"
OBSERVED = datetime(2026, 10, 26, 1, tzinfo=UTC)


def load_candidate(name: str, relative: str) -> ModuleType:
    path = CANDIDATE / relative
    importlib.import_module(name.rpartition(".")[0])
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    assert module.__file__ is not None and Path(module.__file__).resolve() == path
    return module


def dispatch() -> ModuleType:
    load_candidate(
        PREFIX + "ports.pce_release", "packages/kernel/decision_hub_kernel/ports/pce_release.py",
    )
    for suffix in ("event_scenario_pce_realization", "event_scenario_realization"):
        relative = "packages/kernel/decision_hub_kernel/application/" + suffix + ".py"
        if (CANDIDATE / relative).exists():
            load_candidate(PREFIX + "application." + suffix, relative)
    module = importlib.import_module(PREFIX + "application.event_scenario_realization")
    db = importlib.import_module(PREFIX + "persistence.db")
    assert db.__file__ is not None
    assert Path(db.__file__).resolve() == (
        MAIN / "packages/kernel/decision_hub_kernel/persistence/db.py"
    )
    return module


def article() -> bytes:
    path = CANDIDATE / "fixtures/sources/pce-release-originals/bea-pio-august-2026.original.html"
    return path.read_bytes()


def feed() -> bytes:
    path = CANDIDATE / "fixtures/sources/pce-actual-adapter/bea-pio-august-2026.controlled.rss"
    return path.read_bytes()


def inputs() -> tuple[dict[str, Any], dict[str, Any]]:
    event_body = dict(
        event_key="controlled:pce:2026-08", family="pce", stage_id="release",
        scheduled_at="2026-09-30T12:30:00Z",
        schedule_ref=dict(ref="schedule", hash="1" * 64),
        event_definition_ref=dict(ref="definition", hash="2" * 64),
        partition_ref=dict(ref="partition", hash="3" * 64),
    )
    rule = dict(
        schema_version="event-scenario-observation-rule.v1", adapter="bea_pce_release_document.v1",
        source_id="bea-news", adapter_version="official-feed.v2", source_url=URL,
        event_key=event_body["event_key"], family="pce", stage_id="release",
        reference_period="2026-08", metrics=[
            dict(metric_id=key, unit="percent", reference_period="2026-08", stage_id="release")
            for key in ("headline_mom", "core_mom", "headline_yoy", "core_yoy")
        ],
    )
    event_body["observation_rule_ref"] = dict(ref="rule", hash=canonical_hash(rule))
    return {"event": event_body}, {"rule": rule}


@dataclass
class Archive:
    values: dict[str, bytes] = field(default_factory=lambda: dict[str, bytes]())

    def add(self, raw: bytes) -> tuple[str, str]:
        digest = hashlib.sha256(raw).hexdigest()
        ref = "raw://sha256/" + digest
        self.values[ref] = raw
        return digest, ref

    def read(self, ref: str) -> bytes:
        return self.values[ref]


@dataclass
class Native:
    session: Session
    archive: Archive
    module: ModuleType
    engine: Engine
    statements: list[str]

    def seed(
        self, *, name: str = "one", raw_article: bytes | None = None,
        raw_feed: bytes | None = None, offset: int = 0,
    ) -> tuple[SourcePollAttemptRecord, RawCaptureRecord, RawCaptureRecord]:
        html = article() if raw_article is None else raw_article
        rss = feed() if raw_feed is None else raw_feed
        at = OBSERVED + timedelta(seconds=offset)
        feed_hash, feed_ref = self.archive.add(rss)
        article_hash, article_ref = self.archive.add(html)
        attempt = SourcePollAttemptRecord(
            attempt_id=name, source_id="bea-news", trigger_type="controlled_private_test",
            status="succeeded", started_at=at, completed_at=at + timedelta(seconds=5),
            received_count=1, content_snapshot_json=json.dumps(dict(
                http_status=200, parser_version="official-feed.v2", content_hash=feed_hash,
                parse_status="valid", parsed_count=1,
            )),
        )
        self.session.add(attempt)
        captures: list[RawCaptureRecord] = []
        for kind, url, raw, digest, ref, start in (
            ("rss", RSS_URL, rss, feed_hash, feed_ref, 0),
            ("article", URL, html, article_hash, article_ref, 2),
        ):
            capture = RawCaptureRecord(
                capture_id=name + "-" + kind, context_id="source:" + name, url=url,
                status_code=200, body_hash=digest, body_ref=ref, byte_count=len(raw),
                media_type="text/xml" if kind == "rss" else "text/html",
                adapter_version="official-feed.v2", error_code=None,
                started_at=at + timedelta(seconds=start),
                completed_at=at + timedelta(seconds=start+1),
                recorded_at=at + timedelta(seconds=start+2),
            )
            self.session.add(capture)
            captures.append(capture)
        self.session.commit()
        return attempt, captures[0], captures[1]

    def read(
        self, *, plan: dict[str, Any] | None = None, originals: dict[str, Any] | None = None,
        cutoff_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        default_plan, default_originals = inputs()
        raw_connection = self.session.connection().connection.driver_connection
        connection = cast(sqlite3.Connection, raw_connection)
        changes = connection.total_changes
        first_statement = len(self.statements)
        try:
            return self.module.read_event_scenario_actual_inputs_in_session(
                self.session, plan=default_plan if plan is None else plan,
                originals=default_originals if originals is None else originals,
                cutoff_at=cutoff_at or OBSERVED + timedelta(seconds=60), archive=self.archive,
            )
        finally:
            assert connection.total_changes == changes
            assert not self.session.new and not self.session.dirty and not self.session.deleted
            assert all(sql.lstrip().upper().startswith("SELECT")
                       for sql in self.statements[first_statement:])


def make_native() -> tuple[Native, list[str]]:
    module = dispatch()
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine, tables=[cast(Table, RawCaptureRecord.__table__),
                        cast(Table, SourcePollAttemptRecord.__table__)],
    )
    statements: list[str] = []

    def trace(
        conn: object, cursor: object, statement: str, parameters: object,
        context: object, executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", trace)
    return Native(Session(engine), Archive(), module, engine, statements), statements
