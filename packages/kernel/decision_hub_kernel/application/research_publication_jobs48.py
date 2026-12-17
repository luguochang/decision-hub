"""Durable publication jobs and serving head; uninstalled production candidate.

Publication enqueue shares the original publication transaction. Preparation
and file validation never happen in a writer. Internal worker ownership is
separate from Run leases and from the existing product read policy.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from contextlib import nullcontext
import logging
import json
import re
from typing import Callable
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from ..persistence.db import RunRecord, RunRoleOutputRecord, as_utc
from ..persistence.research_publication_bundle_records import (
    PublicationBundleJobRecord as Job, PublicationBundleStateEventRecord as Event,
    PublicationBundleRecord as Saved, PublicationBundleConfirmationRecord as Ack,
)
from .research_publication_bundle_lifecycle import (
    PublicationBundleLifecycle, BundleClaim, BundleCommitUnconfirmed, BundleWriterBeginBusy, encoded, sha,
)

PUBLICATION_SOURCE_ROLE = "research_publication_source"
READER_VERSION = "frozen-publication-reader.v1"
DIAGNOSTIC_GAP_RECOVERY_MODE = "diagnostic_gap_all_owned_archives.v1"
CURRENT_READER_ABI = "publication-source-snapshot-read.v2"
CANCEL_REASONS = frozenset({"publication_bundle_preparation_cancelled",
    "publication_execution_compute_budget_exceeded", "publication_execution_total_budget_exceeded",
    "publication_execution_stop_requested"})
NATIVE_FIELDS = ("output_id", "run_id", "role", "schema_version", "payload_json", "payload_hash", "created_at")
EVENT_PHASES49 = frozenset({"claimed", "prepared", "confirmed", "enqueued", "cancelled",
    "unconfirmed", "revoked", "retry_queued", "lease_renewed"})


def _failure_metadata49(value: dict) -> None:
    if (type(value) is not dict or set(value) != {"status", "sha256"}
            or type(value["status"]) is not str or value["status"] not in {"saved", "unavailable"}
            or (value["status"] == "saved" and (type(value["sha256"]) is not str
                or not re.fullmatch(r"[a-f0-9]{64}", value["sha256"])))
            or value["status"] == "unavailable" and value["sha256"] is not None):
        raise ValueError("publication_retry_diagnostic_metadata_invalid")


def exact_selection(session: Session, run_id: str) -> str:
    rows = session.connection().exec_driver_sql(
        "SELECT output_id,run_id,role,schema_version,payload_json,payload_hash,created_at "
        "FROM run_role_outputs WHERE run_id=? AND role=?", (run_id, "graph_recipe_selection")
    ).fetchall()
    if len(rows) != 1 or len(rows[0]) != 7 or any(type(v) is not str for v in rows[0]):
        raise ValueError("publication_job_selection_native_identity_invalid")
    value = dict(zip(NATIVE_FIELDS, rows[0]))
    body = json.loads(value["payload_json"])
    if (not value["output_id"] or value["role"] != "graph_recipe_selection"
            or value["run_id"] != run_id or value["schema_version"] not in {
                "research-graph-recipe-selection.v2","research-graph-recipe-selection.v3"}
            or type(body) is not dict or body.get("schema_version") != value["schema_version"]
            or encoded(body).decode() != value["payload_json"]
            or sha(value["payload_json"].encode()) != value["payload_hash"]):
        raise ValueError("publication_job_selection_native_identity_invalid")
    return encoded(value).decode()


def append_event(session: Session, job: Job, *, occurred_at: datetime, transition_phase: str | None = None,
                 failure_diagnostic: dict | None = None) -> None:
    payload = {"schema_version":"publication-bundle-state-event.v1", "run_id":job.run_id,
        "request_id":job.request_id, "version":job.state_version, "generation":job.generation,
        "state":job.state, "reason_code":job.reason_code, "bundle_hash":job.bundle_hash,
        "occurred_at":occurred_at.isoformat()}
    if transition_phase is not None:
        if type(transition_phase) is not str or transition_phase not in EVENT_PHASES49:
            raise ValueError("publication_job_transition_phase_unknown")
        payload.update(schema_version="publication-bundle-state-event.v2",transition_phase=transition_phase)
        if failure_diagnostic is not None:
            if transition_phase != "unconfirmed":
                raise ValueError("publication_retry_diagnostic_metadata_invalid")
            _failure_metadata49(failure_diagnostic)
            payload["failure_diagnostic"]=failure_diagnostic
    raw = encoded(payload)
    session.add(Event(event_id=sha(raw),run_id=job.run_id,request_id=job.request_id,
        version=job.state_version,generation=job.generation,state=job.state,
        reason_code=job.reason_code,bundle_hash=job.bundle_hash,occurred_at=occurred_at,payload_json=raw.decode()))


def enqueue_in_publication_transaction(session: Session, run_id: str, *, now: datetime) -> str:
    """Normal registered publisher only. No COMMIT, file IO, model or token."""
    if session.connection().dialect.name != "sqlite":
        raise ValueError("publication_job_physical_sqlite_required")
    session.flush()  # Original publication fields must be visible natively.
    run = session.get(RunRecord,run_id,populate_existing=True)
    rows = list(session.scalars(select(RunRoleOutputRecord).where(
        RunRoleOutputRecord.run_id == run_id, RunRoleOutputRecord.role == PUBLICATION_SOURCE_ROLE)))
    if (run is None or run.status not in {"completed","degraded"} or not run.artifact_id
            or run.finished_at is None or len(rows)!=1):
        raise ValueError("publication_job_terminal_publication_required")
    source = rows[0]
    if sha(source.payload_json.encode()) != source.payload_hash:
        raise ValueError("publication_job_publication_original_changed")
    selection = exact_selection(session,run_id)
    request = "freeze:" + sha(encoded([run_id,source.output_id,source.payload_hash,sha(selection.encode()),READER_VERSION]))
    existing = session.get(Job,run_id,populate_existing=True)
    if existing is not None:
        if (existing.request_id!=request or existing.publication_hash!=source.payload_hash
                or existing.selection_native_json!=selection or existing.reader_version!=READER_VERSION):
            raise ValueError("publication_job_existing_identity_changed")
        return request
    job=Job(run_id=run_id,request_id=request,event_id=run.event_id,artifact_id=run.artifact_id,
        publication_id=source.output_id,publication_hash=source.payload_hash,
        publication_schema=source.schema_version,publication_created_at=source.created_at,
        generation=0,owner=None,lease_expires_at=None,state="queued",updated_at=now,
        state_version=1,selection_native_json=selection,selection_native_hash=sha(selection.encode()),
        reader_version=READER_VERSION,available_at=now,attempts=0,reason_code=None,created_at=now)
    session.add(job)
    append_event(session,job,occurred_at=now)
    return request


class DurablePublicationLifecycle(PublicationBundleLifecycle):
    def audit_original(self, run_id: str, *, as_of: datetime):
        """Existing normal full reader, one file-mode RO/query-only snapshot.

        Caller independently enforces serving head before/after. This method
        writes no audit job, confirmation, material or publication state.
        """
        from .research_quality_view import read_published_research_quality_in_session
        with self._ro() as session:
            native=session.connection().connection.driver_connection
            before=native.total_changes
            result=read_published_research_quality_in_session(session,run_id,as_of=as_of)
            if native.total_changes!=before:
                raise ValueError("publication_full_audit_native_changes_forbidden")
            return result

    def _publication(self, session, job, bundle=None):
        super()._publication(session,job,bundle)
        if (job.reader_version != READER_VERSION or not job.selection_native_json
                or sha(job.selection_native_json.encode()) != job.selection_native_hash
                or exact_selection(session,job.run_id) != job.selection_native_json):
            raise ValueError("publication_job_selected_coverage_changed")

    def _attempt(self, claim, phase, bundle_hash, body, write):
        def audited_write(session):
            write(session)
            session.flush()
            job=session.get(Job,claim.run_id,populate_existing=True)
            if job is None:
                raise ValueError("publication_job_attempt_head_missing")
            job.state_version += 1
            append_event(session,job,occurred_at=self.clock(),transition_phase=phase,
                failure_diagnostic=body.get("failure_diagnostic") if phase=="unconfirmed" else None)
        return super()._attempt(claim,phase,bundle_hash,body,audited_write)

    def claim_one(self, *, owner: str, lease_seconds: int = 180) -> BundleClaim | None:
        if (not re.fullmatch(r"publication-bundle:[0-9]+:[a-f0-9]{32}",owner)
                or type(lease_seconds) is not int or not 90<=lease_seconds<=180):
            raise ValueError("publication_job_internal_worker_identity_required")
        now=self.clock()
        # Claim candidates in independent RO; no archive IO in the writer.
        with self._ro() as session:
            chosen=None
            cursor=getattr(self,"_claim_scan_cursor",None)
            # This cursor is scheduling state, never permission. Every chosen
            # head still undergoes fresh publication validation and writer CAS.
            # Bounded pages advance across polls instead of starving behind
            # a first page containing only unknown-COMMIT fences.
            for _ in range(16):
                query=select(Job).where(Job.state=="queued",Job.available_at<=now,
                    or_(Job.owner.is_(None),Job.lease_expires_at<=now))
                if cursor is not None:
                    query=query.where(or_(Job.created_at>cursor[0],
                        and_(Job.created_at==cursor[0],Job.run_id>cursor[1])))
                candidates=list(session.scalars(query.order_by(Job.created_at,Job.run_id).limit(8)))
                if not candidates:
                    self._claim_scan_cursor=None
                    if cursor is not None:
                        cursor=None
                        continue
                    break
                cursor=(candidates[-1].created_at,candidates[-1].run_id)
                self._claim_scan_cursor=cursor
                chosen=next((j for j in candidates if not self.archive.fenced(j.run_id)),None)
                if chosen is not None:
                    break
            if chosen is None:
                return None
            target=(chosen.run_id,chosen.request_id,chosen.generation,chosen.state_version)
        claim=BundleClaim(target[0],target[1],owner,target[2]+1)
        def write(session):
            job=session.get(Job,target[0],populate_existing=True)
            if (job is None or job.request_id!=target[1] or job.generation!=target[2]
                    or job.state_version!=target[3] or job.state!="queued" or as_utc(job.available_at)>now
                    or job.owner is not None and (as_utc(job.lease_expires_at) is None
                        or as_utc(job.lease_expires_at)>now)):
                raise PermissionError("publication_job_claim_CAS_lost")
            self._publication(session,job)
            changed=session.execute(update(Job).where(Job.run_id==job.run_id,
                Job.generation==target[2],Job.state=="queued",Job.state_version==job.state_version,
                or_(Job.owner.is_(None),Job.lease_expires_at<=now)).execution_options(synchronize_session=False).values(
                    owner=owner,generation=target[2]+1,lease_expires_at=now+timedelta(seconds=lease_seconds),
                    updated_at=now,attempts=job.attempts+1))
            if changed.rowcount!=1:
                raise PermissionError("publication_job_claim_CAS_lost")
            session.expire(job); session.refresh(job)
        try:
            fence=self._attempt(claim,"claimed","0"*64,{"previous_generation":target[2]},write)
        except PermissionError:
            return None
        except ValueError as error:
            if str(error)=="publication_bundle_fence_requires_readonly_reconciliation":
                return None
            raise
        with self._ro() as session:
            self._owned(session,claim,"queued")
        self.archive.release(claim.run_id,fence)
        return claim

    def _renew_claim_head(self, session, claim):
        job=self._owned(session,claim,"queued")
        if job.bundle_hash is not None or job.confirmed_at is not None:
            raise PermissionError("publication_renew_preparation_only_required")
        for table in ("research_publication_bundles","research_publication_bundle_confirmations"):
            if session.connection().exec_driver_sql("SELECT * FROM "+table+" WHERE run_id=?",(claim.run_id,)).fetchall():
                raise PermissionError("publication_renew_saved_or_confirmed_requires_review")
        return job

    def renew_claim(self, claim: BundleClaim, *, lease_seconds: int = 180) -> dict:
        """Finite prepare-only renewal; never resurrect an expired claim.

        The coordinator owns the total execution budget. This method preserves
        the original 180-second rolling bound and original unknown-COMMIT fence.
        Saved/prepared work does not receive a longer lease here.
        """
        if (type(lease_seconds) is not int or not 90<=lease_seconds<=180):
            raise ValueError("publication_renew_lease_bound_required")
        if self.archive.fenced(claim.run_id):
            raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
        source_fields=("publication_id","publication_hash","publication_schema","publication_created_at",
            "selection_native_json","selection_native_hash","reader_version","event_id","artifact_id")
        with self._ro() as reader:
            job=self._renew_claim_head(reader,claim)
            version,old_lease=job.state_version,job.lease_expires_at
            source={name:getattr(job,name) for name in source_fields}
        until=None
        def write(session):
            nonlocal until
            job=self._renew_claim_head(session,claim)
            now=self.clock()
            if (job.state_version!=version or job.lease_expires_at!=old_lease
                    or any(getattr(job,name)!=value for name,value in source.items())
                    or as_utc(old_lease)<=now):
                raise PermissionError("publication_renew_exact_head_CAS_lost")
            until=now+timedelta(seconds=lease_seconds)
            if until<=as_utc(old_lease):
                raise PermissionError("publication_renew_clock_did_not_advance")
            guards=[Job.run_id==claim.run_id,Job.request_id==claim.request_id,Job.owner==claim.owner,
                Job.generation==claim.generation,Job.state=="queued",Job.state_version==version,
                Job.lease_expires_at==old_lease,Job.lease_expires_at>now,
                Job.bundle_hash.is_(None),Job.confirmed_at.is_(None)]
            guards.extend(getattr(Job,name)==value for name,value in source.items())
            changed=session.execute(update(Job).where(*guards).execution_options(synchronize_session=False)
                .values(lease_expires_at=until,updated_at=now))
            if changed.rowcount!=1:
                raise PermissionError("publication_renew_exact_head_CAS_lost")
            session.expire(job);session.refresh(job)
        fence=self._attempt(claim,"lease_renewed","0"*64,{},write)
        with self._ro() as reader:
            job=self._renew_claim_head(reader,claim)
            if (job.state_version!=version+1 or as_utc(job.lease_expires_at)!=until
                    or any(getattr(job,name)!=value for name,value in source.items())):
                raise ValueError("publication_renew_independent_readback_changed")
        self.archive.release(claim.run_id,fence)
        return {"run_id":claim.run_id,"request_id":claim.request_id,"generation":claim.generation,
            "state_version":version+1,"state":"queued","lease_expires_at":until.isoformat()}

    def enqueue(self, *args, **kwargs):
        raise ValueError("publication_bundle_use_atomic_publication_or_explicit_backfill")

    def _retry_head49(self, session, run_id, *, expected_request, expected_generation, expected_version):
        job=session.get(Job,run_id,populate_existing=True)
        if (job is None or job.request_id!=expected_request or job.generation!=expected_generation
                or job.state_version!=expected_version or job.state!="unconfirmed"
                or job.owner is not None or job.lease_expires_at is not None
                or job.bundle_hash is not None or job.confirmed_at is not None):
            raise ValueError("publication_retry_exact_unconfirmed_head_required")
        self._publication(session,job)  # Includes complete native seven-field selection.
        native=session.connection()
        for table in ("research_publication_bundles","research_publication_bundle_confirmations"):
            if native.exec_driver_sql("SELECT * FROM "+table+" WHERE run_id=?",(run_id,)).fetchall():
                raise ValueError("publication_retry_saved_or_confirmed_requires_review")
        return job

    def _retry_archive_inventory51(self):
        """Complete bounded lexical inventory; metadata never substitutes for hashes."""
        entries = []
        for kind in ("bundles", "materials"):
            directory = self.archive._path(kind + "/" + "0" * 64 + ".json").parent
            if not directory.exists():
                continue
            if not directory.is_dir():
                raise ValueError("publication_retry_archive_ownership_unknown")
            for path in directory.iterdir():
                if len(entries) >= 4000 or not re.fullmatch(r"[a-f0-9]{64}\.json", path.name):
                    raise ValueError("publication_retry_archive_ownership_unknown")
                reference = kind + "/" + path.name
                checked = self.archive._path(reference)
                native = checked.stat()
                bound = self.archive.max_bundle_bytes if kind == "bundles" else self.archive.max_material_bytes
                if not checked.is_file() or not 0 < native.st_size <= bound:
                    raise ValueError("publication_retry_archive_ownership_unknown")
                entries.append((reference, native.st_dev, native.st_ino, native.st_size, native.st_mtime_ns))
        return sorted(entries)

    def _retry_owner_native51(self, session, run_id, bundle_hash):
        """Full original SQLite cells, including REAL hex; no ORM serialization proof."""
        queries = (
            (Job, "SELECT * FROM research_publication_bundle_jobs WHERE run_id=?", (run_id,)),
            (Saved, "SELECT * FROM research_publication_bundles WHERE bundle_hash=?", (bundle_hash,)),
            (Ack, "SELECT * FROM research_publication_bundle_confirmations WHERE run_id=?", (run_id,)),
            (RunRecord, "SELECT * FROM runs WHERE run_id=?", (run_id,)),
            (RunRoleOutputRecord, "SELECT * FROM run_role_outputs WHERE run_id=? AND role=?", (run_id, PUBLICATION_SOURCE_ROLE)),
            (RunRoleOutputRecord, "SELECT * FROM run_role_outputs WHERE run_id=? AND role=?", (run_id, "graph_recipe_selection")),
        )
        proof = []
        for record, statement, parameters in queries:
            result = session.connection().exec_driver_sql(statement, parameters)
            columns, rows = list(result.keys()), result.fetchall()
            expected_columns = {column.name: column for column in record.__table__.columns}
            # Migration-added columns retain their physical SQLite order.
            # Keep that exact order in the proof; require every declared field once.
            if (len(columns) != len(expected_columns)
                    or any(type(name) is not str for name in columns)
                    or len(set(columns)) != len(columns)
                    or set(columns) != set(expected_columns)
                    or len(rows) != 1 or len(rows[0]) != len(columns)):
                raise ValueError("publication_retry_archive_ownership_unknown")
            cells = []
            for name, value in zip(columns, rows[0]):
                column = expected_columns[name]
                expected = column.type.python_type
                expected = str if expected is datetime else expected
                if (value is None and not column.nullable
                        or value is not None and type(value) is not expected):
                    raise ValueError("publication_retry_archive_ownership_unknown")
                if value is None:
                    cells.append({"type":"null", "value":None})
                elif type(value) is str:
                    cells.append({"type":"text", "value":value})
                elif type(value) is int:
                    cells.append({"type":"integer", "value":value})
                elif type(value) is float:
                    cells.append({"type":"real", "value":value.hex()})
                elif type(value) is bytes:
                    cells.append({"type":"blob", "value":value.hex()})
                else:
                    raise ValueError("publication_retry_archive_ownership_unknown")
            proof.append({"table":record.__tablename__, "columns":columns, "cells":cells})
        return proof

    def _retry_owned_archive_proof51(self, session, run_id):
        """Legacy recovery only when every original belongs to another confirmed Run.

        Existing 16MiB bundle/192MiB material limits remain authoritative.
        This finite ownership census additionally limits manifest/native proof
        bytes to 32MiB and full material verification work to one configured
        material bound. It never guesses an orphan or in-flight partial owner.
        """
        inventory = self._retry_archive_inventory51()
        owners, material_refs = [], set()
        manifest_bytes = material_work = native_bytes = 0
        for reference, _device, _inode, size, _mtime in inventory:
            if not reference.startswith("bundles/"):
                continue
            manifest_bytes += size
            if manifest_bytes > 32 * 1024 * 1024:
                raise ValueError("publication_retry_archive_ownership_bound_exceeded")
            digest = reference.split("/")[1][:-5]
            saved = session.get(Saved, digest, populate_existing=True)
            if (saved is None or saved.run_id == run_id or saved.bundle_ref != reference
                    or saved.bundle_bytes != size or saved.bundle_hash != digest):
                raise ValueError("publication_retry_archive_ownership_unknown")
            native = self._retry_owner_native51(session, saved.run_id, digest)
            material_work += saved.material_bytes
            if material_work > self.archive.max_material_bytes:
                raise ValueError("publication_retry_archive_ownership_bound_exceeded")
            # The original reader checks the complete manifest, material hash,
            # native selection, current publication, Saved and independent ACK.
            bundle, identity = self._confirmed(session, saved.run_id)
            if (bundle is None or bundle.run_id != saved.run_id
                    or type(identity) is not tuple or len(identity) != 7 or identity[2] != digest
                    or bundle.material_ref != saved.material_ref
                    or sha(encoded(bundle.model_dump(mode="json"))) != digest
                    or len(encoded(bundle.model_dump(mode="json"))) != size):
                raise ValueError("publication_retry_archive_ownership_unknown")
            material_refs.add(bundle.material_ref)
            native_bytes += len(encoded(native))
            if native_bytes > 32 * 1024 * 1024:
                raise ValueError("publication_retry_archive_ownership_bound_exceeded")
            owners.append({"run_id":saved.run_id, "bundle_hash":digest, "native":native})
        if {entry[0] for entry in inventory if entry[0].startswith("materials/")} != material_refs:
            raise ValueError("publication_retry_archive_ownership_unknown")
        if inventory != self._retry_archive_inventory51():
            raise ValueError("publication_retry_archive_ownership_changed")
        return {"inventory":inventory, "owners":owners}

    def _retry_owner_native_unchanged51(self, session, proof):
        # Only exact native reads in the writer. No file scan, file hash,
        # confirmation issuance or cross-call cached permission happens here.
        for owner in proof["owners"]:
            if self._retry_owner_native51(session, owner["run_id"], owner["bundle_hash"]) != owner["native"]:
                raise ValueError("publication_retry_archive_ownership_changed")

    def _retry_gap_history_native49(self, session, run_id, expected_version):
        """Gap-mode only: complete native history, never an event-ID cache."""
        result=session.connection().exec_driver_sql(
            "SELECT * FROM research_publication_bundle_state_events WHERE run_id=? "
            "AND version<=? ORDER BY version LIMIT 4001", (run_id,expected_version))
        columns, rows=list(result.keys()),result.fetchall()
        declared={column.name:column for column in Event.__table__.columns}
        if (len(columns)!=len(declared) or len(set(columns))!=len(columns)
                or set(columns)!=set(declared) or not 0<len(rows)<=4000 or len(rows)!=expected_version):
            raise ValueError("publication_retry_event_history_changed")
        proof=[]
        for position,values in enumerate(rows,1):
            if len(values)!=len(columns):raise ValueError("publication_retry_event_history_changed")
            row=dict(zip(columns,values))
            for name,value in row.items():
                column=declared[name]; kind=column.type.python_type
                kind=str if kind is datetime else kind
                if (value is None and not column.nullable or value is not None and type(value) is not kind):
                    raise ValueError("publication_retry_event_history_changed")
            body=json.loads(row["payload_json"])
            if (type(body) is not dict or encoded(body).decode()!=row["payload_json"]
                    or sha(row["payload_json"].encode())!=row["event_id"]
                    or row["run_id"]!=run_id or row["version"]!=position
                    or any(body.get(name)!=row[name] for name in (
                        "run_id","request_id","version","generation","state","reason_code","bundle_hash"))):
                raise ValueError("publication_retry_event_history_changed")
            if (type(body.get("occurred_at")) is not str
                    or as_utc(datetime.fromisoformat(body["occurred_at"]))!=as_utc(datetime.fromisoformat(row["occurred_at"]))):
                raise ValueError("publication_retry_event_history_changed")
            proof.append(list(values))
        value={"columns":columns,"rows":proof}
        if len(encoded(value))>32*1024*1024:
            raise ValueError("publication_retry_event_history_bound_exceeded")
        return value

    def _retry_archive_proof49(self, session, job, *, recovery_mode=None):
        if recovery_mode is not None and (type(recovery_mode) is not str or recovery_mode != DIAGNOSTIC_GAP_RECOVERY_MODE):
            raise ValueError("publication_retry_recovery_mode_invalid")
        if self.archive.fenced(job.run_id):
            raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
        rows=list(session.scalars(select(Event).where(Event.run_id==job.run_id).order_by(Event.version).limit(4001)))
        if not rows or len(rows)>4000:
            raise ValueError("publication_retry_event_history_unknown")
        generations=set(); history=[]; failures={}; gaps=[]; diagnostic_refs=[]
        for position,row in enumerate(rows,1):
            body=json.loads(row.payload_json)
            expected_fields={"schema_version","run_id","request_id","version","generation",
                "state","reason_code","bundle_hash","occurred_at"}
            if type(body) is dict and body.get("schema_version")=="publication-bundle-state-event.v2":
                expected_fields.add("transition_phase")
                if "failure_diagnostic" in body:expected_fields.add("failure_diagnostic")
            if (type(body) is not dict or set(body)!=expected_fields
                    or sha(row.payload_json.encode())!=row.event_id or encoded(body).decode()!=row.payload_json
                    or body.get("schema_version") not in {"publication-bundle-state-event.v1","publication-bundle-state-event.v2"}
                    or body.get("run_id")!=job.run_id or body.get("request_id")!=job.request_id
                    or type(body.get("generation")) is not int or type(body.get("version")) is not int
                    or body.get("generation")!=row.generation or body.get("version")!=row.version
                    or body.get("state")!=row.state or row.request_id!=job.request_id
                    or body.get("reason_code")!=row.reason_code or body.get("bundle_hash")!=row.bundle_hash
                    or type(row.version) is not int or row.version!=position
                    or type(row.generation) is not int or not 0<=row.generation<=job.generation):
                raise ValueError("publication_retry_event_history_changed")
            phase=body.get("transition_phase")
            if body["schema_version"]=="publication-bundle-state-event.v2" and (type(phase) is not str
                    or phase not in EVENT_PHASES49):
                raise ValueError("publication_job_transition_phase_unknown")
            diagnostic=body.get("failure_diagnostic")
            if diagnostic is not None:
                _failure_metadata49(diagnostic)
                if phase!="unconfirmed" or row.state!="unconfirmed":
                    raise ValueError("publication_retry_diagnostic_metadata_invalid")
                if diagnostic["status"]=="unavailable":
                    if recovery_mode is None:
                        raise ValueError("publication_retry_diagnostic_unavailable")
                    if (row.generation in failures
                            or any(gap["generation"] == row.generation for gap in gaps)):
                        raise ValueError("publication_retry_event_history_changed")
                    gaps.append({"generation":row.generation,"event_id":row.event_id,
                                 "status":"unavailable"})
                else:
                    loaded=self.archive.load_diagnostic(BundleClaim(job.run_id,job.request_id,"diagnostic-read",row.generation))
                    if loaded is None or loaded[1]!=diagnostic["sha256"]:
                        raise ValueError("publication_retry_diagnostic_changed")
                    if (row.generation in failures
                            or any(gap["generation"] == row.generation for gap in gaps)):
                        raise ValueError("publication_retry_event_history_changed")
                    failures[row.generation]=(row,loaded)
                    diagnostic_refs.append({"generation":row.generation,"event_id":row.event_id,
                                            "sha256":loaded[1]})
            if (row.generation>0 and row.state=="queued" and phase!="retry_queued"):
                generations.add(row.generation)
            history.append(row.event_id)
        last=rows[-1]
        if last.version!=job.state_version or last.generation!=job.generation or last.state!="unconfirmed":
            raise ValueError("publication_retry_event_head_changed")
        if recovery_mode == DIAGNOSTIC_GAP_RECOVERY_MODE:
            if not gaps:
                raise ValueError("publication_retry_diagnostic_gap_required")
            native_history=self._retry_gap_history_native49(session,job.run_id,job.state_version)
            native_payloads=[values[native_history["columns"].index("payload_json")] for values in native_history["rows"]]
            if native_payloads!=[row.payload_json for row in rows]:
                raise ValueError("publication_retry_event_history_changed")
            # Missing diagnostics never establish a failure phase. Only the
            # complete existing all-owned archive proof permits this new mode.
            ownership = self._retry_owned_archive_proof51(session, job.run_id)
            return {"kind":"diagnostic_gap_all_owned_archives", "history":history,
                    "diagnostics":[], "diagnostic_gaps":gaps,
                    "diagnostic_refs":diagnostic_refs, "archive_ownership":ownership,
                    "native_history":native_history}
        proofs=[];complete=True
        for generation in sorted(generations):
            failure=failures.get(generation)
            if failure is None:
                complete=False;break
            _,(body,digest)=failure;head=body.get("head",{});identity=body.get("claim",{})
            failed=[row for row in rows if row.generation==generation and row.state=="unconfirmed"]
            if (type(body) is not dict or type(head) is not dict or type(identity) is not dict
                    or body.get("schema_version")!="publication-worker-private-failure.v1"
                    or body.get("phase") not in {"produce","preparation_verify"}
                    or body.get("fenced_at_error") is not False
                    or identity.get("run_id")!=job.run_id or identity.get("request_id")!=job.request_id
                    or type(identity.get("generation")) is not int or identity.get("generation")!=generation
                    or type(identity.get("owner")) is not str or not identity.get("owner")
                    or head.get("owner")!=identity.get("owner") or head.get("run_id")!=job.run_id
                    or head.get("request_id")!=job.request_id or type(head.get("generation")) is not int
                    or head.get("generation")!=generation or type(head.get("state_version")) is not int
                    or head.get("state")!="queued" or head.get("bundle_hash") is not None
                    or head.get("publication_hash")!=job.publication_hash
                    or head.get("selection_native_hash")!=job.selection_native_hash
                    or len(failed)!=1 or head.get("state_version")!=failed[0].version-1):
                complete=False;break
            proofs.append(digest)
        if complete and generations and job.generation in generations:
            return {"kind":"trusted_all_generations_before_archive","history":history,"diagnostics":proofs}
        if self.archive.original_archive_empty():
            return {"kind":"legacy_global_archive_empty","history":history,"diagnostics":[]}
        ownership = self._retry_owned_archive_proof51(session, job.run_id)
        return {"kind":"legacy_other_confirmed_run_archives", "history":history,
            "diagnostics":[], "archive_ownership":ownership}

    def recovery_status(self, run_id: str) -> dict:
        """Pure RO explanation, no claim, fence removal, archive scan or retry."""
        with self._ro() as session:
            job=session.get(Job,run_id,populate_existing=True)
            if job is None:raise KeyError(run_id)
            result={"run_id":run_id,"request_id":job.request_id,"generation":job.generation,
                "state_version":job.state_version,"eligible":False,"reason_code":None}
            try:
                if self.archive.fenced(run_id):
                    raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
                job=self._retry_head49(session,run_id,expected_request=job.request_id,
                    expected_generation=job.generation,expected_version=job.state_version)
                result["archive_proof"]=self._retry_archive_proof49(session,job)["kind"]
                result["eligible"]=True
            except ValueError as error:
                result["reason_code"]=str(error)
            return result

    def retry_unconfirmed(self, run_id: str, *, expected_request: str,
                          expected_generation: int, expected_version: int,
                          recovery_mode=None) -> dict:
        """Explicit internal managed retry; never called by a GET or user ACL.

        No original, model, Saved or ACK is produced here. All generations of
        existing saved rows, unknown fences and cancellation remain barriers.
        """
        if (type(expected_request) is not str or not 1<=len(expected_request)<=128
                or type(expected_generation) is not int or expected_generation<0
                or type(expected_version) is not int or expected_version<1):
            raise ValueError("publication_retry_explicit_expected_identity_required")
        if recovery_mode is not None and (type(recovery_mode) is not str or recovery_mode != DIAGNOSTIC_GAP_RECOVERY_MODE):
            raise ValueError("publication_retry_recovery_mode_invalid")
        authority=getattr(self.preparer,"retry_authority49",None)
        if not callable(authority):
            raise ValueError("publication_retry_normal_authority_required")
        if self.archive.fenced(run_id):
            raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
        with self._ro() as session:
            job=self._retry_head49(session,run_id,expected_request=expected_request,
                expected_generation=expected_generation,expected_version=expected_version)
            proof=self._retry_archive_proof49(session,job,recovery_mode=recovery_mode)
            scope=authority(session,run_id=run_id)
            with scope as permit:
                self.preparer.verify_retry_native49(session,run_id=run_id,permit=permit)
                self.preparer.verify_retry_sources49(permit)
                # The opaque normal source scope remains live until independent
                # readback; a changed source leaves this new generation fenced.
                claim=BundleClaim(run_id,expected_request,"internal-explicit-retry",expected_generation+1)
                def write(writer):
                    self._retry_head49(writer,run_id,expected_request=expected_request,
                        expected_generation=expected_generation,expected_version=expected_version)
                    self.preparer.verify_retry_native49(writer,run_id=run_id,permit=permit)
                    if proof["kind"] in {"legacy_other_confirmed_run_archives",
                                         "diagnostic_gap_all_owned_archives"}:
                        self._retry_owner_native_unchanged51(writer, proof["archive_ownership"])
                    changed=writer.execute(update(Job).where(Job.run_id==run_id,Job.request_id==expected_request,
                        Job.generation==expected_generation,Job.state_version==expected_version,
                        Job.state=="unconfirmed",Job.owner.is_(None),Job.lease_expires_at.is_(None),
                        Job.bundle_hash.is_(None),Job.confirmed_at.is_(None)).execution_options(synchronize_session=False).values(
                            generation=expected_generation+1,state="queued",reason_code=None,
                            available_at=self.clock(),updated_at=self.clock()))
                    if changed.rowcount!=1:raise PermissionError("publication_retry_generation_CAS_lost")
                fence=self._attempt(claim,"retry_queued","0"*64,{},write)
                with self._ro() as reader:
                    current=reader.get(Job,run_id,populate_existing=True)
                    if (current is None or current.request_id!=expected_request or current.state!="queued"
                            or current.generation!=expected_generation+1 or current.state_version!=expected_version+1
                            or current.owner is not None or current.bundle_hash is not None):
                        raise ValueError("publication_retry_independent_readback_changed")
                    self._publication(reader,current)
                    for table in ("research_publication_bundles","research_publication_bundle_confirmations"):
                        if reader.connection().exec_driver_sql("SELECT * FROM "+table+" WHERE run_id=?",(run_id,)).fetchall():
                            raise ValueError("publication_retry_saved_or_confirmed_requires_review")
                    self.preparer.verify_retry_native49(reader,run_id=run_id,permit=permit)
                self.preparer.verify_retry_sources49(permit)
                # Compare the same history/diagnostic hashes before releasing
                # the fence. The newly appended retry event is not a producer.
                with self._ro() as reader:
                    history=list(reader.scalars(select(Event.event_id).where(Event.run_id==run_id,
                        Event.version<=expected_version).order_by(Event.version)))
                    if history!=proof["history"]:raise ValueError("publication_retry_event_history_changed")
                    if proof["kind"]=="diagnostic_gap_all_owned_archives":
                        native_history=self._retry_gap_history_native49(reader,run_id,expected_version)
                        if native_history!=proof["native_history"]:
                            raise ValueError("publication_retry_event_history_changed")
                if proof["kind"]=="legacy_global_archive_empty" and not self.archive.original_archive_empty():
                    raise ValueError("publication_retry_archive_ownership_unknown")
                if proof["kind"] in {"legacy_other_confirmed_run_archives",
                                     "diagnostic_gap_all_owned_archives"}:
                    with self._ro() as reader:
                        current_ownership = self._retry_owned_archive_proof51(reader, run_id)
                    if current_ownership != proof["archive_ownership"]:
                        raise ValueError("publication_retry_archive_ownership_changed")
                if proof["kind"] == "diagnostic_gap_all_owned_archives":
                    for item in proof["diagnostic_refs"]:
                        loaded=self.archive.load_diagnostic(BundleClaim(
                            run_id,expected_request,"diagnostic-read",item["generation"]))
                        if loaded is None or loaded[1]!=item["sha256"]:
                            raise ValueError("publication_retry_diagnostic_changed")
                if proof["kind"]=="trusted_all_generations_before_archive":
                    current_hashes=[]
                    for generation in range(1,expected_generation+1):
                        loaded=self.archive.load_diagnostic(BundleClaim(run_id,expected_request,"diagnostic-read",generation))
                        if loaded is not None:current_hashes.append(loaded[1])
                    if current_hashes!=proof["diagnostics"]:
                        raise ValueError("publication_retry_diagnostic_changed")
                self.archive.release(run_id,fence)
        result={"run_id":run_id,"request_id":expected_request,"generation":expected_generation+1,
            "state_version":expected_version+1,"state":"queued"}
        if recovery_mode == DIAGNOSTIC_GAP_RECOVERY_MODE:
            result.update(recovery_mode=DIAGNOSTIC_GAP_RECOVERY_MODE,
                diagnostic_gap_generations=[item["generation"] for item in proof["diagnostic_gaps"]],
                diagnostic_gap_event_ids=[item["event_id"] for item in proof["diagnostic_gaps"]],
                event_history_sha256=sha(encoded(proof["native_history"])),
                archive_ownership_sha256=sha(encoded(proof["archive_ownership"])))
        return result

    def enqueue_existing(self,run_id: str) -> str:
        """Explicit internal backfill. A GET must never call this method."""
        if self.archive.fenced(run_id):
            raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
        with self._ro() as session:
            prior=session.get(Job,run_id,populate_existing=True)
            if prior is not None:
                self._publication(session,prior)
                return prior.request_id
        claim=BundleClaim(run_id,"backfill:"+sha(run_id.encode()),"internal-backfill",0)
        result=[]
        def write(session):
            result.append(enqueue_in_publication_transaction(session,run_id,now=self.clock()))
        fence=self._attempt(claim,"enqueued","0"*64,{},write)
        with self._ro() as session:
            job=session.get(Job,run_id,populate_existing=True)
            if job is None or job.request_id!=result[0] or job.state!="queued":
                raise ValueError("publication_job_enqueue_readback_changed")
            self._publication(session,job)
        self.archive.release(run_id,fence)
        return result[0]

    def cancel_preparation(self,claim: BundleClaim, *, reason_code="publication_bundle_preparation_cancelled") -> None:
        """Cancel this internal job generation, preserving the published Run."""
        if type(reason_code) is not str or reason_code not in CANCEL_REASONS:
            raise ValueError("publication_bundle_cancel_reason_invalid")
        def write(session):
            job=session.get(Job,claim.run_id,populate_existing=True)
            if (job is None or job.request_id!=claim.request_id or job.owner!=claim.owner
                    or job.generation!=claim.generation or job.state not in {"queued","prepared"}):
                raise PermissionError("publication_bundle_cancel_claim_lost")
            self._publication(session,job)
            changed=session.execute(update(Job).where(Job.run_id==claim.run_id,
                Job.request_id==claim.request_id,Job.generation==claim.generation,
                Job.owner==claim.owner,Job.state.in_(["queued","prepared"]),
                Job.state_version==job.state_version).values(state="cancelled",
                    generation=claim.generation+1,owner=None,lease_expires_at=None,
                    reason_code=reason_code,updated_at=self.clock()))
            if changed.rowcount!=1:
                raise PermissionError("publication_bundle_cancel_CAS_lost")
            session.expire(job); session.refresh(job)
        fence=self._attempt(claim,"cancelled","0"*64,{},write)
        with self._ro() as session:
            job=session.get(Job,claim.run_id,populate_existing=True)
            if job is None or job.state!="cancelled" or job.generation!=claim.generation+1:
                raise ValueError("publication_bundle_cancel_readback_changed")
        self.archive.release(claim.run_id,fence)

    def _known_cancel_head(self, session, run_id, *, expected_request,
                           expected_generation, expected_version):
        job=session.get(Job,run_id,populate_existing=True)
        if (job is None or job.request_id!=expected_request or job.generation!=expected_generation
                or job.state_version!=expected_version or job.state!="cancelled"
                or job.owner is not None or job.lease_expires_at is not None
                or job.bundle_hash is not None or job.confirmed_at is not None
                or type(job.reason_code) is not str or job.reason_code not in CANCEL_REASONS):
            raise ValueError("publication_recovery_exact_known_cancel_required")
        self._publication(session,job)
        for table in ("research_publication_bundles","research_publication_bundle_confirmations"):
            if session.connection().exec_driver_sql("SELECT * FROM "+table+" WHERE run_id=?",(run_id,)).fetchall():
                raise ValueError("publication_retry_saved_or_confirmed_requires_review")
        return job

    def _known_cancel_history(self, session, job):
        native=self._retry_gap_history_native49(session,job.run_id,job.state_version)
        payload_index=native["columns"].index("payload_json")
        diagnostics=[]; bodies=[]; diagnostic_generations=set()
        for values in native["rows"]:
            body=json.loads(values[payload_index])
            fields={"schema_version","run_id","request_id","version","generation",
                "state","reason_code","bundle_hash","occurred_at"}
            if body.get("schema_version")=="publication-bundle-state-event.v2":
                fields.add("transition_phase")
                if "failure_diagnostic" in body:fields.add("failure_diagnostic")
            if (set(body)!=fields or body.get("schema_version") not in {
                    "publication-bundle-state-event.v1","publication-bundle-state-event.v2"}
                    or body.get("request_id")!=job.request_id
                    or type(body.get("generation")) is not int or not 0<=body["generation"]<=job.generation
                    or body.get("schema_version")=="publication-bundle-state-event.v2" and (
                        type(body.get("transition_phase")) is not str
                        or body["transition_phase"] not in EVENT_PHASES49)):
                raise ValueError("publication_retry_event_history_changed")
            phase=body.get("transition_phase")
            states={"claimed":"queued","lease_renewed":"queued","enqueued":"queued",
                "retry_queued":"queued","prepared":"prepared","confirmed":"confirmed",
                "cancelled":"cancelled","unconfirmed":"unconfirmed","revoked":"revoked"}
            if body["schema_version"]=="publication-bundle-state-event.v1":
                if bodies or body["state"]!="queued" or body["generation"]!=0:
                    raise ValueError("publication_recovery_known_history_required")
            elif not bodies:
                if (phase,body["state"],body["generation"]) not in {
                        ("enqueued","queued",0),("claimed","queued",1)}:
                    raise ValueError("publication_recovery_known_history_required")
            else:
                previous=bodies[-1]
                advance=phase in {"claimed","retry_queued","cancelled","revoked"}
                allowed={"claimed":{"queued"},"lease_renewed":{"queued"},
                    "retry_queued":{"unconfirmed","cancelled"},"prepared":{"queued"},
                    "confirmed":{"prepared"},"cancelled":{"queued","prepared"},
                    "unconfirmed":{"queued","prepared"},"revoked":{"confirmed"}}
                if (phase not in allowed or body["state"]!=states[phase]
                        or previous["state"] not in allowed[phase]
                        or body["generation"]!=previous["generation"]+int(advance)):
                    raise ValueError("publication_recovery_known_history_required")
            diagnostic=body.get("failure_diagnostic")
            if "failure_diagnostic" in body:
                _failure_metadata49(diagnostic)
                if body.get("transition_phase")!="unconfirmed" or body["state"]!="unconfirmed":
                    raise ValueError("publication_retry_diagnostic_metadata_invalid")
                if body["generation"] in diagnostic_generations:
                    raise ValueError("publication_retry_event_history_changed")
                diagnostic_generations.add(body["generation"])
                if diagnostic["status"]=="saved":
                    loaded=self.archive.load_diagnostic(BundleClaim(
                        job.run_id,job.request_id,"diagnostic-read",body["generation"]))
                    if loaded is None or loaded[1]!=diagnostic["sha256"]:
                        raise ValueError("publication_retry_diagnostic_changed")
                    diagnostics.append({"generation":body["generation"],"sha256":loaded[1]})
            bodies.append(body)
        last=bodies[-1]
        if (len(bodies)<2 or last["schema_version"]!="publication-bundle-state-event.v2"
                or last.get("transition_phase")!="cancelled" or last["state"]!="cancelled"
                or last["generation"]!=job.generation or last["version"]!=job.state_version
                or last["reason_code"]!=job.reason_code or last["bundle_hash"] is not None
                or bodies[-2]["state"]!="queued" or bodies[-2]["bundle_hash"] is not None
                or bodies[-2]["generation"]+1!=job.generation):
            raise ValueError("publication_recovery_cancel_before_archive_required")
        return {"native":native,"diagnostics":diagnostics}

    def known_cancel_recovery_status(self, run_id: str) -> dict:
        """Metadata prechecks only; never scan archives, enqueue, or issue a permit."""
        def snapshot(session):
            job=session.get(Job,run_id,populate_existing=True)
            if job is None:raise KeyError(run_id)
            self._publication(session,job)
            value={"schema_version":"research-report-recovery-status.v1","run_id":run_id,
                "request_id":job.request_id,"generation":job.generation,"state_version":job.state_version,
                "state":job.state,"reason_code":job.reason_code,"source_abi":None,
                "action":"not_applicable","proof_scope":"metadata_prechecks_only"}
            if self.archive.fenced(run_id):
                value.update(action="review_required",reason_code="publication_bundle_commit_unconfirmed")
            elif job.state=="cancelled":
                try:
                    self._known_cancel_head(session,run_id,expected_request=job.request_id,
                        expected_generation=job.generation,expected_version=job.state_version)
                    qualifier=getattr(self.preparer,"reader_abi_qualification",None)
                    abi=qualifier(session,run_id=run_id) if callable(qualifier) else None
                    if type(abi) is str and abi==CURRENT_READER_ABI:
                        value.update(source_abi=abi,action="owner_request_required")
                    else:value["action"]="new_research_required"
                except (ValueError,PermissionError,TypeError,OSError):
                    value["action"]="review_required"
            return value
        with self._ro() as reader:entry=snapshot(reader)
        with self._ro() as reader:exit=snapshot(reader)
        if entry!=exit:raise ValueError("publication_bundle_serving_head_changed")
        return exit

    def retry_known_cancelled(self, run_id: str, *, expected_request: str,
                             expected_generation: int, expected_version: int,
                             verify_owner_native: Callable) -> dict:
        """Restart same published Run preparation; no report/save/ACK permission.

        Current qualified ABI, actual owner/source issuer and two complete
        all-owned archive proofs are mandatory. Unconfirmed retry is unchanged.
        """
        if (type(expected_request) is not str or not expected_request
                or type(expected_generation) is not int or expected_generation<1
                or type(expected_version) is not int or expected_version<1
                or not callable(verify_owner_native)):
            raise ValueError("publication_retry_explicit_expected_identity_required")
        authority=getattr(self.preparer,"retry_authority49",None)
        qualifier=getattr(self.preparer,"reader_abi_qualification",None)
        if not callable(authority) or not callable(qualifier):
            raise ValueError("publication_recovery_current_reader_required")
        if self.archive.fenced(run_id):
            raise ValueError("publication_bundle_fence_requires_readonly_reconciliation")
        with self._ro() as reader:
            job=self._known_cancel_head(reader,run_id,expected_request=expected_request,
                expected_generation=expected_generation,expected_version=expected_version)
            owner_identity=verify_owner_native(reader,run_id)
            if (type(owner_identity) is not tuple or len(owner_identity)!=3
                    or any(type(item) is not str or not item for item in owner_identity)):
                raise PermissionError("publication_recovery_normal_owner_required")
            abi=qualifier(reader,run_id=run_id)
            if type(abi) is not str or abi!=CURRENT_READER_ABI:
                raise ValueError("publication_recovery_current_reader_required")
            history=self._known_cancel_history(reader,job)
            old_head=SimpleNamespace(run_id=run_id,request_id=expected_request,generation=expected_generation,
                state_version=expected_version,reason_code=job.reason_code)
            ownership=self._retry_owned_archive_proof51(reader,run_id)
            with authority(reader,run_id=run_id) as permit:
                self.preparer.verify_retry_native49(reader,run_id=run_id,permit=permit)
                self.preparer.verify_retry_sources49(permit)
                claim=BundleClaim(run_id,expected_request,"internal-known-cancel-retry",expected_generation+1)
                def write(writer):
                    current=self._known_cancel_head(writer,run_id,expected_request=expected_request,
                        expected_generation=expected_generation,expected_version=expected_version)
                    if verify_owner_native(writer,run_id)!=owner_identity:
                        raise PermissionError("publication_recovery_owner_scope_changed")
                    self.preparer.verify_retry_native49(writer,run_id=run_id,permit=permit)
                    self._retry_owner_native_unchanged51(writer,ownership)
                    changed=writer.execute(update(Job).where(Job.run_id==run_id,Job.request_id==expected_request,
                        Job.generation==expected_generation,Job.state_version==expected_version,
                        Job.state=="cancelled",Job.owner.is_(None),Job.lease_expires_at.is_(None),
                        Job.bundle_hash.is_(None),Job.confirmed_at.is_(None),Job.reason_code==current.reason_code,
                        Job.publication_id==current.publication_id,Job.publication_hash==current.publication_hash,
                        Job.publication_schema==current.publication_schema,
                        Job.publication_created_at==current.publication_created_at,
                        Job.selection_native_json==current.selection_native_json,
                        Job.selection_native_hash==current.selection_native_hash,Job.reader_version==current.reader_version,
                        Job.event_id==current.event_id,Job.artifact_id==current.artifact_id
                    ).execution_options(synchronize_session=False).values(
                        generation=expected_generation+1,state="queued",reason_code=None,
                        available_at=self.clock(),updated_at=self.clock()))
                    if changed.rowcount!=1:raise PermissionError("publication_retry_generation_CAS_lost")
                fence=self._attempt(claim,"retry_queued","0"*64,{},write)
                with self._ro() as reader:
                    current=reader.get(Job,run_id,populate_existing=True)
                    if (current is None or current.request_id!=expected_request or current.state!="queued"
                            or current.generation!=expected_generation+1 or current.state_version!=expected_version+1
                            or current.owner is not None or current.lease_expires_at is not None
                            or current.bundle_hash is not None or current.confirmed_at is not None):
                        raise ValueError("publication_retry_independent_readback_changed")
                    self._publication(reader,current)
                    for table in ("research_publication_bundles","research_publication_bundle_confirmations"):
                        if reader.connection().exec_driver_sql("SELECT * FROM "+table+" WHERE run_id=?",(run_id,)).fetchall():
                            raise ValueError("publication_retry_saved_or_confirmed_requires_review")
                    if verify_owner_native(reader,run_id)!=owner_identity:
                        raise PermissionError("publication_recovery_owner_scope_changed")
                    self.preparer.verify_retry_native49(reader,run_id=run_id,permit=permit)
                    exit_abi=qualifier(reader,run_id=run_id)
                    if type(exit_abi) is not str or exit_abi!=CURRENT_READER_ABI:
                        raise ValueError("publication_recovery_current_reader_required")
                    if self._known_cancel_history(reader,old_head)!=history:
                        raise ValueError("publication_retry_event_history_changed")
                    if self._retry_owned_archive_proof51(reader,run_id)!=ownership:
                        raise ValueError("publication_retry_archive_ownership_changed")
                self.preparer.verify_retry_sources49(permit)
                self.archive.release(run_id,fence)
        return {"schema_version":"research-report-recovery-reply.v1","run_id":run_id,
            "request_id":expected_request,"generation":expected_generation+1,
            "state_version":expected_version+1,"state":"queued","report_confirmed":False,
            "source_abi":CURRENT_READER_ABI,"automatic_retry":False}

    def fail_claim(self, claim: BundleClaim, *, reason: str, failure_diagnostic: dict | None = None) -> None:
        """Preserve published Run; only this owned job changes state."""
        if not re.fullmatch(r"[a-z0-9_]{1,160}",reason):
            reason="publication_bundle_preparation_failed"
        def write(session):
            current=session.get(Job,claim.run_id,populate_existing=True)
            if current is None or current.state not in {"queued","prepared"}:
                raise PermissionError("publication_bundle_internal_claim_lost")
            job=self._owned(session,claim,current.state)
            job.state="unconfirmed"; job.reason_code=reason
            job.owner=job.lease_expires_at=None; job.updated_at=self.clock()
        fence=self._attempt(claim,"unconfirmed","0"*64,
            {"reason_code":reason,"failure_diagnostic":failure_diagnostic},write)
        with self._ro() as session:
            job=session.get(Job,claim.run_id,populate_existing=True)
            if job is None or job.state!="unconfirmed" or job.reason_code!=reason:
                raise ValueError("publication_job_failure_readback_changed")
        self.archive.release(claim.run_id,fence)

    def revoke(self, run_id: str, *, reason: str, expected_version: int) -> None:
        """Internal managed command only; no public writer route."""
        if not re.fullmatch(r"[a-z0-9_]{1,160}",reason):
            raise ValueError("publication_job_revocation_reason_required")
        with self._ro() as session:
            job=session.get(Job,run_id,populate_existing=True)
            if job is None or job.state!="confirmed" or job.state_version!=expected_version:
                raise ValueError("publication_job_revocation_head_changed")
            claim=BundleClaim(job.run_id,job.request_id,"internal-revocation",job.generation)
            digest=job.bundle_hash
        def write(session):
            job=session.get(Job,run_id,populate_existing=True)
            changed=session.execute(update(Job).where(Job.run_id==run_id,Job.state=="confirmed",
                Job.state_version==expected_version,Job.generation==claim.generation,
                Job.bundle_hash==digest).values(state="revoked",generation=claim.generation+1,
                    reason_code=reason,owner=None,lease_expires_at=None,updated_at=self.clock()))
            if changed.rowcount!=1:
                raise ValueError("publication_job_revocation_CAS_lost")
            session.expire(job); session.refresh(job)
        fence=self._attempt(claim,"revoked",digest,{"reason_code":reason},write)
        with self._ro() as session:
            job=session.get(Job,run_id,populate_existing=True)
            if job.state!="revoked" or job.generation!=claim.generation+1:
                raise ValueError("publication_job_revocation_readback_changed")
        self.archive.release(run_id,fence)

    def _confirmed(self,session,run_id,*,allow_fence=False):
        bundle,identity=super()._confirmed(session,run_id,allow_fence=allow_fence)
        if identity is None:
            return bundle,identity
        job=session.get(Job,run_id,populate_existing=True)
        return bundle,(*identity,job.state_version,job.state,job.selection_native_hash)

    def status(self,run_id: str) -> dict:
        def snapshot(session):
            job=session.get(Job,run_id,populate_existing=True)
            if job is None:
                if session.get(RunRecord,run_id) is None:
                    raise KeyError(run_id)
                fenced=self.archive.fenced(run_id)
                return {"run_id":run_id,"state":"unconfirmed" if fenced else "legacy_full_original","state_version":0,
                    "confirmed_at":None,"reason_code":"publication_bundle_commit_unconfirmed" if fenced else None}
            self._publication(session,job)
            fenced=self.archive.fenced(run_id)
            return {"run_id":run_id,"state":"unconfirmed" if fenced else job.state,
                "state_version":job.state_version,"confirmed_at":as_utc(job.confirmed_at),
                "reason_code":"publication_bundle_commit_unconfirmed" if fenced else job.reason_code}
        with self._ro() as session:
            entry=snapshot(session)
        with self._ro() as session:
            exit=snapshot(session)
        if entry!=exit:
            raise ValueError("publication_bundle_serving_head_changed")
        return exit

    def read_with_head(self,run_id: str):
        """Data and current version share the independent serving decision."""
        def snapshot(session):
            job=session.get(Job,run_id,populate_existing=True)
            if job is None and session.get(RunRecord,run_id) is None:
                raise KeyError(run_id)
            fenced=self.archive.fenced(run_id)
            head={"run_id":run_id,"state":"unconfirmed" if fenced else "legacy_full_original","state_version":0,
                "confirmed_at":None,"reason_code":"publication_bundle_commit_unconfirmed" if fenced else None} if job is None else {
                "run_id":run_id,"state":job.state,"state_version":job.state_version,
                "confirmed_at":as_utc(job.confirmed_at),"reason_code":job.reason_code}
            if job is None:
                return None,None,head
            self._publication(session,job)
            if fenced:
                head["state"]="unconfirmed"
                head["reason_code"]="publication_bundle_commit_unconfirmed"
            if head["state"]!="confirmed":
                return None,(job.request_id,job.generation,job.state_version,job.state),head
            bundle,identity=self._confirmed(session,run_id)
            return bundle,identity,head
        with self._ro() as session:
            entry=snapshot(session)
        with self._ro() as session:
            exit=snapshot(session)
        if entry!=exit:
            raise ValueError("publication_bundle_serving_head_changed")
        return exit[0],exit[2]

    def read_confirmed_report_snapshot(self, run_id: str):
        """Bounded report snapshot with entry/exit current permission checks.

        Existing read_with_head continues to verify full external material.
        No job means no snapshot; it never creates work or invokes legacy IO.
        """
        def snapshot(session):
            job = session.get(Job, run_id, populate_existing=True)
            if job is None:
                if session.get(RunRecord, run_id, populate_existing=True) is None:
                    raise KeyError(run_id)
                if self.archive.fenced(run_id):
                    raise ValueError("report_snapshot_commit_unconfirmed")
                return None, None, None
            bundle, identity = self._confirmed_report_snapshot(session, run_id)
            head = {"run_id": run_id, "state": "confirmed_report_snapshot",
                    "state_version": job.state_version, "bundle_sha256": job.bundle_hash,
                    "confirmed_at": as_utc(job.confirmed_at),
                    "material_audit": "not_checked_this_read"}
            return bundle, identity, head

        with self._ro() as session:
            entry = snapshot(session)
        with self._ro() as session:
            exit = snapshot(session)
        if entry != exit:
            raise ValueError("report_snapshot_serving_head_changed")
        return exit[0], exit[2]


def _publication_failure_class(error: BaseException) -> str:
    # Exact builtin classes only: custom class names are untrusted text.
    return {
        MemoryError: "MemoryError", ValueError: "ValueError", TypeError: "TypeError",
        PermissionError: "PermissionError", TimeoutError: "TimeoutError",
        RuntimeError: "RuntimeError", OSError: "OSError", Exception: "Exception",
    }.get(type(error), "unknown")


class PublicationBundleWorker:
    """One existing managed worker task; no new process and no GET creation."""
    def __init__(self,lifecycle: DurablePublicationLifecycle, producer: Callable):
        self.lifecycle,self.producer=lifecycle,producer
        self.owner="publication-bundle:"+str(__import__("os").getpid())+":"+uuid4().hex

    def process_one(self) -> bool:
        try:
            claim=self.lifecycle.claim_one(owner=self.owner)
        except (BundleCommitUnconfirmed, BundleWriterBeginBusy):
            return False
        if claim is None:
            return False
        prepared=None
        with self.lifecycle.diagnostic_scope(claim):
            try:
                execution=getattr(self,"execution",None)
                scope=(execution.attempt_scope(claim,renew=lambda:self.lifecycle.renew_claim(claim),
                       cancel_preparation=lambda:self.lifecycle.cancel_preparation(claim),
                       cancel_preparation_reason=lambda reason_code:self.lifecycle.cancel_preparation(claim,reason_code=reason_code))
                       if execution is not None else nullcontext(None))
                with scope as attempt:
                    prepared=self.producer(claim)
                    if attempt is not None:
                        attempt.prepare_save()
                    self.lifecycle.save_verified(claim,prepared)
                return True
            except Exception as error:
                diagnostic={"status":"unavailable","sha256":None}
                try:
                    _reference,digest=self.lifecycle.record_failure_diagnostic(claim,error)
                    diagnostic={"status":"saved","sha256":digest}
                except Exception as diagnostic_error:
                    logging.getLogger(__name__).warning(
                        "publication_failure_diagnostic_unavailable type=%s producer_type=%s claim=%s",
                        _publication_failure_class(diagnostic_error), _publication_failure_class(error),
                        sha(encoded([claim.run_id,claim.request_id,claim.generation])))
                abandon=getattr(self.lifecycle.preparer,"abandon",None)
                if prepared is not None and callable(abandon):
                    try:abandon(prepared)
                    except Exception as cleanup_error:
                        logging.getLogger(__name__).warning("publication_failure_cleanup_unavailable type=%s claim=%s",
                            type(cleanup_error).__name__,sha(encoded([claim.run_id,claim.request_id,claim.generation])))
                if self.lifecycle.archive.fenced(claim.run_id):
                    return False  # Unknown COMMIT stays fenced; no recovery write.
                try:
                    lines=str(error).splitlines()
                    self.lifecycle.fail_claim(claim,reason=(lines[0]
                        if isinstance(error,ValueError) and lines else "publication_bundle_preparation_failed"),
                        failure_diagnostic=diagnostic)
                except (PermissionError,BundleCommitUnconfirmed,BundleWriterBeginBusy):
                    pass
                return False
