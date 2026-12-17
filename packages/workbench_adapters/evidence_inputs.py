"""Read only the complete inputs referenced by this saved evidence/version.

No source discovery, latest-version lookup, adapter invocation or write occurs.
The caller must supply a trusted owner authorization check for this same Session.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from packages.contracts_py.decision_hub_contracts import FactEnvelope
from packages.kernel.decision_hub_kernel.application.fact_lineage import digest, run_scope
from packages.kernel.decision_hub_kernel.application.fact_store import (
    _fact_model,
    research_fact_instance_id,
    research_fact_payload_hash,
)
from packages.kernel.decision_hub_kernel.application.research_evidence import (
    research_evidence_content_hash,
)
from packages.kernel.decision_hub_kernel.persistence.db import (
    Database,
    EvidenceParsedLinkRecord,
    FactVersionRecord,
    ParsedVersionRecord,
    RawCaptureRecord,
    ResearchEvidenceRecord,
    ResearchFactRecord,
    RunInputRefRecord,
    RunRecord,
    as_utc,
)
from packages.kernel.decision_hub_kernel.ports.evidence_input_readback import (
    EvidenceInputAdoptionV1,
    EvidenceInputBodyV1,
    EvidenceInputReadbackV1,
)
from packages.provider_adapters.historical.archive import HistoricalDataArchive
from packages.provider_adapters.market.event_window import CryptoEventWindowArchive
from packages.provider_adapters.research.document_store import ContentAddressedDocumentStore
from packages.provider_adapters.research.raw_capture import RawBodyArchive, safe_url

OwnerAuthorization = Callable[[Session, str, str, str], None]


def _private(row: ResearchEvidenceRecord) -> bool:
    return row.evidence_id.startswith("library:") or any(
        (value or "").startswith(("library:", "library://", "private://"))
        for value in (row.source_id, row.content_ref, row.structured_payload_ref)
    )


def _fingerprint(row: Any) -> tuple[object, ...]:
    return tuple(getattr(row, column.key) for column in inspect(type(row)).column_attrs)


def _payload_hash(payload: FactEnvelope) -> str:
    return research_fact_payload_hash(**{
        key: getattr(payload, key) for key in (
            "requirement_id", "metric_family", "field", "instrument", "venue", "value",
            "unit", "window_start_at", "window_end_at", "event_offset", "published_at",
            "source_id", "independence_group", "delay_class", "payload_schema_ref", "attributes",
        )
    })


def _body(kind: str, ref: str, body: bytes, proof_scope: str, **fields: Any) -> EvidenceInputBodyV1:
    return EvidenceInputBodyV1.model_validate({
        "kind": kind, "reference": ref, "media_type": "application/json",
        "body_base64": base64.b64encode(body).decode("ascii"),
        "body_sha256": hashlib.sha256(body).hexdigest(), "byte_count": len(body),
        "proof_scope": proof_scope, **fields,
    })


def read_evidence_input_in_session(
    session: Session, run_id: str, evidence_id: str, owner: str, *,
    data_root: Path, authorize: OwnerAuthorization,
) -> EvidenceInputReadbackV1:
    connection = session.connection()
    native = connection.connection.driver_connection
    transaction = session.get_transaction()
    thread_id = threading.get_ident()
    if (
        connection.dialect.name != "sqlite" or not isinstance(native, sqlite3.Connection)
        or not native.in_transaction or session.new or session.dirty or session.deleted
        or connection.exec_driver_sql("PRAGMA query_only").scalar_one() != 1
    ):
        raise ValueError("research_evidence_input_read_snapshot_required")
    changes = native.total_changes
    marker = "evidence_input_" + secrets.token_hex(16)
    connection.exec_driver_sql(f"SAVEPOINT {marker}")
    rows: dict[tuple[type, object], tuple[object, ...]] = {}
    originals: dict[Path, tuple[bytes, str]] = {}

    def boundary() -> None:
        if (
            thread_id != threading.get_ident() or connection.closed
            or session.get_transaction() is not transaction or session.connection() is not connection
            or connection.connection.driver_connection is not native or not native.in_transaction
            or native.total_changes != changes or session.new or session.dirty or session.deleted
        ):
            raise ValueError("research_evidence_input_snapshot_changed")

    def take(record: type, key: object) -> Any:
        row = session.get(record, key, populate_existing=True)
        if row is not None:
            identity = (record, key)
            current = _fingerprint(row)
            if identity in rows and rows[identity] != current:
                raise ValueError("research_evidence_input_row_changed")
            rows[identity] = current
        return row

    def file(path: Path, expected_hash: str) -> bytes:
        root = data_root.resolve(strict=True)
        # Refs never choose filesystem paths. Ref-derived paths must remain in
        # the actual data root and have no link along their managed ancestry.
        cursor = path
        while cursor != data_root:
            if (
                not cursor.is_relative_to(data_root) or cursor.is_symlink()
                or getattr(cursor.lstat(), "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("research_evidence_input_archive_path_invalid")
            cursor = cursor.parent
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root):
            raise ValueError("research_evidence_input_archive_path_invalid")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError("research_evidence_input_archive_hash_changed")
        originals[path] = (raw, expected_hash)
        return raw

    authorize(session, run_id, evidence_id, owner)
    run = take(RunRecord, run_id)
    evidence = take(ResearchEvidenceRecord, evidence_id)
    if run is None or evidence is None or evidence.run_id != run_id:
        raise KeyError("research_evidence_input_not_found")
    if _private(evidence):
        raise PermissionError("research_evidence_input_private_authority_required")
    content_hash = research_evidence_content_hash(
        requirement_id=evidence.requirement_id, kind=evidence.kind,
        authority=evidence.authority, source_id=evidence.source_id,
        source_url=evidence.source_url, published_at=as_utc(evidence.published_at),
        excerpt=evidence.excerpt, structured_payload_ref=evidence.structured_payload_ref,
    )
    if content_hash != evidence.content_hash:
        raise ValueError("research_evidence_input_evidence_changed")
    bodies: list[EvidenceInputBodyV1] = []
    missing: list[str] = []
    link = take(EvidenceParsedLinkRecord, evidence_id)
    parsed = take(ParsedVersionRecord, link.parsed_version_id) if link is not None else None
    if parsed is None:
        missing.append("research_evidence_input_parsed_not_recorded")
    else:
        origin = take(ResearchEvidenceRecord, parsed.original_evidence_id)
        if origin is None or _private(origin):
            raise PermissionError("research_evidence_input_original_private_authority_required")
        if (
            parsed.content_hash != evidence.content_hash or origin.content_hash != evidence.content_hash
            or parsed.content_ref != evidence.content_ref or parsed.content_ref != origin.content_ref
            or parsed.acquisition_receipt_id != evidence.acquisition_receipt_id
            or parsed.acquisition_receipt_id != origin.acquisition_receipt_id
            or origin.structured_payload_ref != evidence.structured_payload_ref
            or origin.parser_ref != evidence.parser_ref or not parsed.parser_version
            or parsed.archive_status not in {"captured", "reference_only", "legacy_unarchived", "unarchived"}
        ):
            raise ValueError("research_evidence_input_parsed_identity_changed")
        for fact_row in session.scalars(select(ResearchFactRecord).where(
            ResearchFactRecord.run_id == run_id, ResearchFactRecord.evidence_id == evidence_id,
        ).order_by(ResearchFactRecord.fact_id).execution_options(populate_existing=True)):
            fact = take(ResearchFactRecord, fact_row.fact_id)
            ref = take(RunInputRefRecord, fact.fact_id)
            if ref is None:
                missing.append("research_evidence_input_adoption_not_recorded")
                continue
            version = take(FactVersionRecord, ref.fact_version_id)
            if version is None:
                raise ValueError("research_evidence_input_fact_version_missing")
            original_fact = take(ResearchFactRecord, version.original_fact_id)
            if original_fact is None:
                raise ValueError("research_evidence_input_original_fact_missing")
            payload = FactEnvelope.model_validate_json(version.payload_json)
            current = _fact_model(fact)
            original = _fact_model(original_fact)
            fact_hash = _payload_hash(payload)
            market, instrument = run_scope(session, original_fact.run_id)
            dumped = payload.model_dump(mode="json")
            semantic = digest([
                market, instrument, payload.metric_family, payload.field, payload.instrument,
                payload.venue, payload.unit, payload.source_id, dumped["window_start_at"],
                dumped["window_end_at"], payload.event_offset,
            ])
            if (
                ref.run_id != run_id or ref.fact_id != fact.fact_id
                or ref.use_mode not in {"fresh", "reused", "legacy"}
                or ref.fact_version_id != version.fact_version_id
                or version.parsed_version_id != parsed.parsed_version_id
                or original_fact.evidence_id != parsed.original_evidence_id or payload != original
                or fact_hash != payload.payload_hash or current.payload_hash != fact_hash
                or _payload_hash(current) != fact_hash
                or current.source_id != evidence.source_id
                or current.requirement_id != evidence.requirement_id
                or current.fact_id != research_fact_instance_id(
                    evidence_id=evidence_id, payload_hash=fact_hash,
                )
                or version.semantic_key != semantic or version.market != market
                or version.scope_instrument != instrument or version.field != payload.field
                or version.source_id != payload.source_id
                or version.fact_version_id != "fv_" + digest([
                    semantic, fact_hash, parsed.parsed_version_id, dumped["observed_at"],
                ])[:48]
                or as_utc(version.observed_at) != payload.observed_at
                or as_utc(version.known_at) != max(
                    as_utc(original_fact.received_at), as_utc(original_fact.accepted_at),
                    as_utc(origin.received_at), as_utc(origin.accepted_at),
                )
                or as_utc(ref.adopted_at) != as_utc(fact.accepted_at)
                or as_utc(version.known_at) > as_utc(version.recorded_at)
            ):
                raise ValueError("research_evidence_input_fact_identity_changed")
            bodies.append(_body(
                "normalized_fact_version", f"fact-version://{version.fact_version_id}",
                version.payload_json.encode("utf-8"), "saved_normalized_fact",
                known_at=as_utc(version.known_at), recorded_at=as_utc(version.recorded_at),
                adoption=EvidenceInputAdoptionV1(
                    fact_id=fact.fact_id, fact_version_id=version.fact_version_id,
                    fact_payload_hash=fact_hash, use_mode=ref.use_mode,
                    as_of=as_utc(ref.as_of), adopted_at=as_utc(ref.adopted_at),
                    known_at=as_utc(version.known_at), recorded_at=as_utc(version.recorded_at),
                ),
            ))
        captures = json.loads(parsed.capture_ids_json)
        if not isinstance(captures, list) or any(not isinstance(key, str) for key in captures):
            raise ValueError("research_evidence_input_capture_list_invalid")
        if len(captures) != len(set(captures)):
            raise ValueError("research_evidence_input_capture_list_invalid")
        for key in captures:
            capture = take(RawCaptureRecord, key)
            if capture is None or not capture.body_ref or not capture.body_hash:
                raise ValueError("research_evidence_input_capture_original_missing")
            match = re.fullmatch(r"raw://sha256/([a-f0-9]{64})", capture.body_ref)
            if (
                match is None or match.group(1) != capture.body_hash or capture.error_code is not None
                or capture.status_code is None or not 200 <= capture.status_code < 300
                or not as_utc(capture.started_at) <= as_utc(capture.completed_at) <= as_utc(capture.recorded_at)
            ):
                raise ValueError("research_evidence_input_capture_identity_changed")
            raw = file(data_root / "raw-captures" / capture.body_hash[:2] / capture.body_hash,
                       capture.body_hash)
            if len(raw) != capture.byte_count or RawBodyArchive(data_root / "raw-captures").read(
                capture.body_ref,
            ) != raw:
                raise ValueError("research_evidence_input_capture_body_changed")
            bodies.append(_body(
                "http_response", capture.body_ref, raw, "saved_call_input_set",
                media_type=capture.media_type, endpoint=safe_url(capture.url), capture_id=key,
                capture_status_code=capture.status_code, started_at=as_utc(capture.started_at),
                completed_at=as_utc(capture.completed_at), recorded_at=as_utc(capture.recorded_at),
            ))
        archived_ref = evidence.structured_payload_ref or parsed.content_ref
        if archived_ref is not None and re.fullmatch(
            r"source-registry://[A-Za-z0-9][A-Za-z0-9._-]*", archived_ref,
        ):
            # Registry policy is not saved bytes. Only the exact same version's
            # original document may supply the existing document fallback.
            archived_ref = parsed.content_ref
        if archived_ref is not None:
            missing.extend(_archive_bodies(evidence, archived_ref, data_root, file, bodies))
        elif not captures:
            missing.append("research_evidence_input_source_response_not_recorded")
    boundary()
    for (record, key), expected in rows.items():
        current_row = session.get(record, key, populate_existing=True)
        if current_row is None or _fingerprint(current_row) != expected:
            raise ValueError("research_evidence_input_row_changed_at_exit")
    authorize(session, run_id, evidence_id, owner)
    for path, (raw, expected_hash) in tuple(originals.items()):
        if file(path, expected_hash) != raw:
            raise ValueError("research_evidence_input_archive_changed_at_exit")
    connection.exec_driver_sql(f"RELEASE SAVEPOINT {marker}")
    boundary()
    return EvidenceInputReadbackV1(
        run_id=run_id, evidence_id=evidence_id, source_id=evidence.source_id,
        evidence_content_hash=evidence.content_hash,
        excerpt_sha256=hashlib.sha256(evidence.excerpt.encode("utf-8")).hexdigest(),
        parsed_version_id=parsed.parsed_version_id if parsed else None,
        parser_version=parsed.parser_version if parsed else None,
        content_ref=evidence.content_ref, structured_payload_ref=evidence.structured_payload_ref,
        published_at=as_utc(evidence.published_at), observed_at=as_utc(evidence.observed_at),
        received_at=as_utc(evidence.received_at), evidence_accepted_at=as_utc(evidence.accepted_at),
        status="verified" if bodies else "unsupported" if any("unsupported" in code for code in missing)
        else "not_recorded", missing_codes=tuple(dict.fromkeys(missing)), bodies=tuple(bodies),
    )


def _archive_bodies(
    evidence: ResearchEvidenceRecord, ref: str, root: Path,
    read_file: Callable[[Path, str], bytes], bodies: list[EvidenceInputBodyV1],
) -> list[str]:
    patterns = (
        (r"coverage-manifest://sha256/([a-f0-9]{64})", "coverage_manifest", "historical/manifests"),
        (r"historical-partition://sha256/([a-f0-9]{64})", "historical_partition", "historical/partitions"),
        (r"crypto-window://([a-f0-9]{64})", "event_window", "event-windows"),
        (r"document://sha256/([a-f0-9]{64})", "document_asset", "documents"),
    )
    for pattern, kind, directory in patterns:
        match = re.fullmatch(pattern, ref)
        if match is None:
            continue
        raw = read_file(root / directory / f"{match.group(1)}.json", match.group(1))
        if kind in {"coverage_manifest", "historical_partition"}:
            archive = HistoricalDataArchive.__new__(HistoricalDataArchive)
            archive.root, archive.partitions, archive.manifests = (
                root / "historical", root / "historical/partitions", root / "historical/manifests",
            )
            if kind == "coverage_manifest":
                coverage = archive.load_coverage(ref)
                for partition in dict.fromkeys(
                    child for dataset in coverage.datasets for child in dataset.partition_refs
                ):
                    if re.fullmatch(r"historical-partition://sha256/[a-f0-9]{64}", partition) is None:
                        raise ValueError("research_evidence_input_partition_reference_invalid")
                    _archive_bodies(evidence, partition, root, read_file, bodies)
            else:
                payload, rows = archive.load_partition(ref)
                if len(rows) != len(payload["rows"]):
                    raise ValueError("research_evidence_input_partition_row_invalid")
        elif kind == "event_window":
            event = CryptoEventWindowArchive.__new__(CryptoEventWindowArchive)
            event.root = root / "event-windows"
            event.load(ref)
        else:
            if not evidence.source_content_hash or not evidence.parser_ref:
                raise ValueError("research_evidence_input_document_identity_missing")
            documents = ContentAddressedDocumentStore.__new__(ContentAddressedDocumentStore)
            documents.root = root / "documents"
            saved = documents.load(ref, expected_source_content_hash=evidence.source_content_hash)
            if saved.parser_ref != evidence.parser_ref:
                raise ValueError("research_evidence_input_document_parser_changed")
        bodies.append(_body(kind, ref, raw, "saved_archive"))
        return []
    return ["research_evidence_input_archive_scheme_unsupported"]


class EvidenceInputQuery:
    def __init__(self, database: Database, data_root: Path, authorize: OwnerAuthorization) -> None:
        self.database, self.root, self.authorize = database, data_root.resolve(), authorize

    def read(self, run_id: str, evidence_id: str, owner: str) -> EvidenceInputReadbackV1:
        with self.database.engine.connect() as connection:
            native = connection.connection.driver_connection
            if connection.dialect.name != "sqlite" or not isinstance(native, sqlite3.Connection) or native.in_transaction:
                raise ValueError("research_evidence_input_fresh_SQLite_required")
            prior = connection.exec_driver_sql("PRAGMA query_only").scalar_one()
            if prior not in (0, 1):
                raise ValueError("research_evidence_input_read_mode_invalid")
            try:
                connection.exec_driver_sql("PRAGMA query_only=ON")
                connection.exec_driver_sql("BEGIN")
                with self.database.factory(bind=connection) as session:
                    return read_evidence_input_in_session(
                        session, run_id, evidence_id, owner, data_root=self.root,
                        authorize=self.authorize,
                    )
            finally:
                try:
                    connection.rollback()
                    connection.exec_driver_sql(f"PRAGMA query_only={int(prior)}")
                    connection.rollback()
                except BaseException:
                    connection.invalidate()
                    raise
