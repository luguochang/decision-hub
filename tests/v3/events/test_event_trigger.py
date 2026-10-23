"""48h 预案意图的资格、重复 tick 和不明 ACK 都由真实临时数据库验证。"""

from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.events.triggers import EventTriggerEngine
from packages.core_v3.feature_store.calendar_models import CalendarFetch
from tests.v3.events.test_event_trigger_support import DUE, Sink, policy
from tests.v3.events.test_events_support import environment, ingest


def test_due_clock_is_separate_from_event_origin_prediction_window(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    engine = EventTriggerEngine(store, policy(spec), Sink())
    assert engine.plan_due(DUE - timedelta(microseconds=1)) == ()
    intents = engine.plan_due(DUE)
    assert len(intents) == 1
    intent = intents[0]
    assert intent.target_start == DUE + timedelta(hours=48)
    assert intent.target_end == intent.target_start + timedelta(hours=4)
    assert intent.due_at == DUE and intent.planned_at == DUE
    assert engine.plan_due(DUE + timedelta(seconds=1)) == intents
    assert engine.history(intent.trigger_id)[-1].state.status == "pending"


@pytest.mark.parametrize("reason", ["future_known", "stale", "failure", "coverage"])
def test_source_qualification_never_reuses_stale_or_failed_coverage(
    tmp_path: Path, reason: str
) -> None:
    artifacts, store, spec = environment(tmp_path)
    received = DUE if reason == "future_known" else DUE - timedelta(minutes=1)
    if reason == "stale":
        received = DUE - timedelta(hours=2)
    ingest(artifacts, store, spec, received)
    current = policy(spec)
    if reason == "coverage":
        rule = current.sources[0].model_copy(update={"release_keys": ("foreign-release",)})
        current = current.model_copy(update={"sources": (rule,)})
    if reason == "failure":
        store.record_fetch(
            CalendarFetch(
                source=spec,
                received_at=DUE - timedelta(seconds=1),
                complete=False,
                status=None,
                reason="synthetic_http_failure",
                artifact_observation_id=None,
                response_sha256=None,
            )
        )
    engine = EventTriggerEngine(store, current, Sink())
    with pytest.raises(CoreError):
        engine.plan_due(DUE)


def test_numeric_lead_or_future_policy_cannot_create_intent(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    for changed in [
        policy(spec).model_copy(update={"lead_hours": cast(int, True)}),
        policy(spec).model_copy(update={"known_at": DUE}),
    ]:
        with pytest.raises(CoreError):
            EventTriggerEngine(store, changed, Sink()).plan_due(DUE)


async def test_unknown_ack_only_reconciles_never_posts_again(tmp_path: Path) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    sink = Sink(lose_ack=True)
    engine = EventTriggerEngine(store, policy(spec), sink)
    intent = engine.plan_due(DUE)[0]
    with pytest.raises(TimeoutError):
        await engine.dispatch(intent.trigger_id, DUE)
    assert len(sink.posts) == 1
    result = await EventTriggerEngine(store, policy(spec), sink).dispatch(
        intent.trigger_id, DUE + timedelta(days=10)
    )
    assert result.state.status == "acknowledged" and len(sink.posts) == 1


async def test_unknown_unaccepted_request_cannot_be_assumed_safe_to_resubmit(
    tmp_path: Path,
) -> None:
    artifacts, store, spec = environment(tmp_path)
    ingest(artifacts, store, spec, DUE - timedelta(minutes=1))
    sink = Sink(lose_ack=True, accepted=False)
    engine = EventTriggerEngine(store, policy(spec), sink)
    intent = engine.plan_due(DUE)[0]
    with pytest.raises(TimeoutError):
        await engine.dispatch(intent.trigger_id, DUE)
    result = await engine.dispatch(intent.trigger_id, DUE + timedelta(seconds=1))
    assert result.state.status == "unknown" and len(sink.posts) == 1
