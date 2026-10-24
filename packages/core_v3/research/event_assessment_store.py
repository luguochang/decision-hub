"""同输入事实只有一个耐久登记；并发检查与写入在同一 IMMEDIATE 事务内。"""

import sqlite3
from contextlib import closing
from datetime import datetime
from typing import cast

from packages.core_v3.feature_store.consensus_models import MACRO_SYMBOL, canonical
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_input_proof import EventReference, failure


def register_fact(
    features: FeatureStore,
    artifacts: ArtifactStore,
    ref: EventReference,
    *,
    source_id: str,
    feature_type: str,
    known_at: datetime,
) -> EventReference:
    if features.db_path != artifacts.db_path:
        raise failure("assessment_database_mismatch")
    try:
        with closing(sqlite3.connect(features.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = cast(
                list[tuple[str, str]],
                db.execute(
                    "SELECT data_json,known_at FROM features "
                    "WHERE symbol=? AND feature_type=? AND source_id=?",
                    (MACRO_SYMBOL, feature_type, source_id),
                ).fetchall(),
            )
            if prior:
                if len(prior) != 1:
                    raise failure("duplicate_event_fact_registration")
                saved = EventReference.model_validate_json(prior[0][0])
                original = artifacts.get_observation(saved.artifact_observation_id)
                if original is None or original.known_at != datetime.fromisoformat(prior[0][1]):
                    raise failure("event_fact_registration_invalid")
                return saved
            db.execute(
                "INSERT INTO features VALUES (?,?,?,?,?)",
                (
                    feature_type,
                    MACRO_SYMBOL,
                    known_at.isoformat(timespec="microseconds"),
                    canonical(ref.model_dump(mode="json")).decode(),
                    source_id,
                ),
            )
            return ref
    except (sqlite3.IntegrityError, ValueError, TypeError):
        raise failure("event_fact_registration_failed") from None
