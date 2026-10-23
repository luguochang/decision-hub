"""预测只反查已存在的来源观察，不用 put 补建丢失的上游原件。"""

import hashlib
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from .test_artifacts import CONTENT, KNOWN_AT, counts, make_store, put_sample


def test_find_observation_matches_exact_metadata_with_equivalent_utc_offset(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    identity = put_sample(store)
    found = store.find_observation(
        content_sha256=hashlib.sha256(CONTENT).hexdigest(),
        source_id="synthetic:1",
        source_uri="synthetic://source/1",
        known_at=KNOWN_AT.astimezone(timezone(timedelta(hours=8))),
        media_type="application/json",
    )
    assert found == store.get_observation(identity)
    assert counts(store) == (1, 1)


@pytest.mark.parametrize("source_id", ["synthetic:1", "synthetic:other"])
def test_missing_observation_lookup_does_not_create_metadata_or_originals(
    tmp_path: Path, source_id: str
) -> None:
    store = make_store(tmp_path)
    put_sample(store)
    before = tuple(store.directory.iterdir())
    assert (
        store.find_observation(
            content_sha256=hashlib.sha256(CONTENT).hexdigest(),
            source_id=source_id,
            source_uri="synthetic://source/1",
            known_at=KNOWN_AT + timedelta(seconds=1),
            media_type="application/json",
        )
        is None
    )
    assert counts(store) == (1, 1) and tuple(store.directory.iterdir()) == before


def test_lookup_rejects_naive_metadata_time_before_query(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(ValueError, match="时区"):
        store.find_observation(
            content_sha256=hashlib.sha256(CONTENT).hexdigest(),
            source_id="synthetic:1",
            source_uri="synthetic://source/1",
            known_at=KNOWN_AT.replace(tzinfo=None),
            media_type="application/json",
        )
    assert counts(store) == (0, 0) and tuple(store.directory.iterdir()) == ()
