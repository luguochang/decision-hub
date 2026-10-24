"""提交事实后的时钟记录与并发幂等，全部为合成隔离 SQLite。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from time import monotonic

from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.event_assessment import assess_event, load_assessment
from tests.v3.events.test_surprise_assessment import setup_case
from tests.v3.events.test_surprise_support import SCHEDULED, context, seed


def test_fact_commit_is_visible_before_persisted_observation_clock(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    snapshot = freezer.freeze_actual(post, pre)
    counts: list[int] = []

    def clock():
        counts.append(
            len(
                features.get_features_as_of(
                    "MACRO:US", received + timedelta(hours=1), ["event_scenario_facts"]
                )
            )
        )
        return received + timedelta(seconds=2 + len(counts))

    ref = assess_event(pre, snapshot, artifacts, features, clock=clock)
    result = load_assessment(ref, artifacts)
    assert counts == [0, 0, 1]
    assert result.assessment_completed_at == received + timedelta(seconds=3)
    assert result.bulletin_persisted_at == received + timedelta(seconds=5)


def test_concurrent_same_inputs_return_one_registered_assessment(tmp_path: Path) -> None:
    features, artifacts, freezer, pre = setup_case(tmp_path)
    received = SCHEDULED + timedelta(seconds=20)
    seed(features, artifacts, actual="2.3%", known=received)
    post = context(artifacts.db_path, received + timedelta(seconds=1), "synthetic-post")
    freezer.clock = lambda: received + timedelta(seconds=2)
    snapshot = freezer.freeze_actual(post, pre)
    started = monotonic()

    def worker(_: int):
        local = FeatureStore(artifacts.db_path)
        try:
            return assess_event(
                pre,
                snapshot,
                ArtifactStore(artifacts.db_path, artifacts.directory),
                local,
                clock=lambda: received + timedelta(seconds=3 + monotonic() - started),
            )
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        refs = list(pool.map(worker, range(2)))
    assert refs[0] == refs[1]
    assert (
        len(
            features.get_features_as_of(
                "MACRO:US", received + timedelta(hours=1), ["event_scenario_assessment"]
            )
        )
        == 1
    )
