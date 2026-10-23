"""报告文件先持久化；不可变candidate仅在研究真实完成后公开。"""

import hashlib
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.reporting.report_models import PublicationIdentity, ReportRecord
from packages.core_v3.reporting.snapshot import load_snapshot, write_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.research.review_models import ReviewDecision
from packages.core_v3.research.state_machine import (
    JsonValue,
    ResearchRun,
    ResearchStage,
    ResearchState,
    ResearchStore,
    load_run,
)

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS reports (
        report_id TEXT PRIMARY KEY NOT NULL,
        run_id TEXT UNIQUE NOT NULL REFERENCES research_runs(run_id),
        business_sha256 TEXT UNIQUE NOT NULL CHECK
            (length(business_sha256)=64 AND business_sha256 NOT GLOB '*[^0-9a-f]*'),
        identity_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        snapshot_sha256 TEXT NOT NULL CHECK
            (length(snapshot_sha256)=64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
        file_sha256 TEXT NOT NULL CHECK
            (length(file_sha256)=64 AND file_sha256 NOT GLOB '*[^0-9a-f]*'),
        byte_length INTEGER NOT NULL CHECK(byte_length>0)
    )""",
    """CREATE TRIGGER IF NOT EXISTS reports_reject_duplicate BEFORE INSERT ON reports
        WHEN EXISTS (SELECT 1 FROM reports WHERE report_id=NEW.report_id OR run_id=NEW.run_id
            OR business_sha256=NEW.business_sha256)
        BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END""",
    *(
        f"""CREATE TRIGGER IF NOT EXISTS reports_reject_{operation.lower()}
        BEFORE {operation} ON reports
        BEGIN SELECT RAISE(ABORT, 'feature_immutable_violation'); END"""
        for operation in ("UPDATE", "DELETE")
    ),
)
_COLUMNS = (
    "report_id,run_id,business_sha256,identity_json,created_at,"
    "snapshot_sha256,file_sha256,byte_length"
)
type ReportRow = tuple[str, str, str, str, str, str, str, int]


@dataclass(frozen=True)
class StoredReport:
    record: ReportRecord
    snapshot: ResearchSnapshot


def _mismatch(reason: str = "report_original_mismatch") -> CoreError:
    return CoreError(ErrorCode.REPLAY_MISMATCH, "报告文件或业务身份不一致。", reason=reason)


def _immutable() -> CoreError:
    return CoreError(
        ErrorCode.FEATURE_IMMUTABLE_VIOLATION, "已有报告不可覆盖或替换。", reason="report_immutable"
    )


def _checkpoint(identity: PublicationIdentity, checkpoint: dict[str, JsonValue]) -> None:
    if (
        hashlib.sha256(canonical_bytes(checkpoint.get("plan"))).hexdigest() != identity.plan_sha256
        or hashlib.sha256(canonical_bytes(checkpoint.get("review"))).hexdigest()
        != identity.review_sha256
    ):
        raise _mismatch("report_business_checkpoint_mismatch")
    plan = PlanBundle.model_validate_json(canonical_bytes(checkpoint["plan"]))
    review = ReviewDecision.model_validate_json(canonical_bytes(checkpoint["review"]))
    if (
        canonical_bytes(plan.model_dump(mode="json")) != canonical_bytes(checkpoint["plan"])
        or canonical_bytes(review.model_dump(mode="json")) != canonical_bytes(checkpoint["review"])
        or review.verdict != "approve"
        or review.attempt_id != identity.review_attempt_id
        or review.input_sha256 != identity.review_input_sha256
        or review.plan_sha256 != identity.plan_sha256
        or (plan.run_id, plan.symbol, plan.horizon, plan.as_of, plan.target_end)
        != (identity.run_id, identity.symbol, identity.horizon, identity.as_of, identity.target_end)
    ):
        raise _mismatch("report_approval_binding_mismatch")


def _bound(identity: PublicationIdentity, snapshot: ResearchSnapshot) -> None:
    run = snapshot.body.run
    if (
        (run.run_id, run.symbol, run.horizon, run.as_of)
        != (identity.run_id, identity.symbol, identity.horizon, identity.as_of)
        or run.state is not ResearchState.RUNNING
        or run.stage is not ResearchStage.PUBLISH
    ):
        raise _mismatch("report_snapshot_capture_mismatch")
    _checkpoint(identity, run.checkpoint)


def _authority(identity: PublicationIdentity, run: ResearchRun | None) -> None:
    if run is None or (
        (run.run_id, run.symbol, run.horizon, run.as_of)
        != (identity.run_id, identity.symbol, identity.horizon, identity.as_of)
        or run.state is not ResearchState.RUNNING
        or run.stage is not ResearchStage.PUBLISH
    ):
        raise _mismatch("report_run_not_publishable")
    _checkpoint(identity, run.checkpoint)


class ReportStore:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH, directory: Path | None = None) -> None:
        self.db_path = db_path.resolve()
        self.directory = (
            self.db_path.parent / "reports" if directory is None else directory
        ).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        ResearchStore(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def _path(self, digest: str) -> Path:
        if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise _mismatch()
        path = self.directory / (digest + ".json")
        if path.is_symlink() or path.is_dir():
            raise _mismatch()
        return path

    def _stored(self, row: ReportRow) -> StoredReport:
        try:
            identity = PublicationIdentity.model_validate_json(row[3])
            record = ReportRecord(
                identity=identity,
                created_at=datetime.fromisoformat(row[4]),
                snapshot_sha256=row[5],
                file_sha256=row[6],
                byte_length=row[7],
            )
            if (row[0], row[1], row[2]) != (
                identity.report_id,
                identity.run_id,
                identity.business_sha256,
            ) or row[3] != canonical_bytes(identity.model_dump(mode="json")).decode("utf-8"):
                raise _mismatch()
            path = self._path(record.snapshot_sha256)
            snapshot = load_snapshot(path)
            raw = path.read_bytes()
            if (
                snapshot.body_sha256 != record.snapshot_sha256
                or len(raw) != record.byte_length
                or hashlib.sha256(raw).hexdigest() != record.file_sha256
                or snapshot.body.generated_at != record.created_at
            ):
                raise _mismatch()
            _bound(identity, snapshot)
            return StoredReport(record, snapshot)
        except (ValueError, TypeError, KeyError, ValidationError, UnicodeError) as error:
            raise _mismatch() from error

    def candidate_for_run(self, run_id: str) -> StoredReport | None:
        with closing(sqlite3.connect(self.db_path)) as db:
            row = cast(
                ReportRow | None,
                db.execute(f"SELECT {_COLUMNS} FROM reports WHERE run_id=?", (run_id,)).fetchone(),
            )
        return None if row is None else self._stored(row)

    def put(self, identity: PublicationIdentity, snapshot: ResearchSnapshot) -> StoredReport:
        try:
            identity = PublicationIdentity.model_validate(
                identity.model_dump(mode="python", warnings="error")
            )
            snapshot = ResearchSnapshot.model_validate(
                snapshot.model_dump(mode="python", warnings="error")
            )
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE")
                row = cast(
                    ReportRow | None,
                    db.execute(
                        f"SELECT {_COLUMNS} FROM reports WHERE run_id=?", (identity.run_id,)
                    ).fetchone(),
                )
                if row is not None:
                    stored = self._stored(row)
                    if stored.record.identity != identity:
                        raise _immutable()
                    _bound(identity, snapshot)
                    return stored
                _bound(identity, snapshot)
                _authority(identity, load_run(db, identity.run_id))
                path = self._path(snapshot.body_sha256)
                write_snapshot(snapshot, path)
                raw = path.read_bytes()
                if raw != canonical_bytes(snapshot.model_dump(mode="json")):
                    raise _mismatch("report_file_write_mismatch")
                record = ReportRecord(
                    identity=identity,
                    created_at=snapshot.body.generated_at,
                    snapshot_sha256=snapshot.body_sha256,
                    file_sha256=hashlib.sha256(raw).hexdigest(),
                    byte_length=len(raw),
                )
                db.execute(
                    f"INSERT INTO reports ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        identity.report_id,
                        identity.run_id,
                        identity.business_sha256,
                        canonical_bytes(identity.model_dump(mode="json")).decode("utf-8"),
                        record.created_at.isoformat(timespec="microseconds"),
                        record.snapshot_sha256,
                        record.file_sha256,
                        record.byte_length,
                    ),
                )
            return StoredReport(record, snapshot)
        except sqlite3.IntegrityError as error:
            raise _immutable() from error
        except (ValueError, TypeError, KeyError, ValidationError, UnicodeError) as error:
            raise _mismatch() from error

    def get_published(self, report_id: str) -> StoredReport | None:
        with closing(sqlite3.connect(self.db_path)) as db:
            columns = ",".join("r." + name for name in _COLUMNS.split(","))
            row = cast(
                ReportRow | None,
                db.execute(
                    f"""SELECT {columns} FROM reports r
                JOIN research_runs u ON u.run_id=r.run_id
                WHERE r.report_id=? AND u.state='published' AND u.stage='done'
                AND CASE WHEN json_valid(u.checkpoint_json)
                    THEN json_extract(u.checkpoint_json,'$.report_id') END=r.report_id""",
                    (report_id,),
                ).fetchone(),
            )
            if row is None:
                return None
            stored = self._stored(row)
            run = load_run(db, stored.record.identity.run_id)
            if run is None:
                raise _mismatch()
            _checkpoint(stored.record.identity, run.checkpoint)
            return stored
