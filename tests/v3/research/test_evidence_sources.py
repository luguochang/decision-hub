"""模型可引用范围固定于准备快照，原件身份与引用文本须可独立反查。"""

import json
from datetime import datetime, timedelta
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature
from packages.core_v3.research.evidence_sources import sources_for_run
from packages.core_v3.research.stage_prepare import PrepareStage
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_evidence import EvidenceEnvironment
from .test_evidence import environment as environment


@pytest.mark.parametrize("change", ["missing", "foreign", "equal", "future", "data", "identity"])
async def test_invalid_frozen_source_fails_before_model_side_effect(
    environment: EvidenceEnvironment,
    as_of: datetime,
    change: str,
) -> None:
    run = await environment.runner.run_until("r1", ResearchStage.PREPARE)
    snapshot = cast(dict[str, JsonValue], run.checkpoint["prepared"])
    rows = cast(list[dict[str, JsonValue]], snapshot["features"])
    if change == "identity":
        snapshot["run_id"] = "different-run"
    elif change == "missing":
        rows[0]["source_id"] = "not-in-real-store"
    elif change == "foreign":
        rows[0]["symbol"] = "ETH-USDT-PERP"
    elif change in ("equal", "future"):
        rows[0]["known_at"] = (as_of + timedelta(seconds=change == "future")).isoformat()
    else:
        rows[0]["data"] = {"text": "forged material"}
    environment.store.save_checkpoint("r1", run.checkpoint, run.version)
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
    assert environment.connection.calls == []


async def test_late_historical_source_outside_snapshot_cannot_be_cited(
    environment: EvidenceEnvironment,
    as_of: datetime,
) -> None:
    await environment.runner.run_until("r1", ResearchStage.PREPARE)
    environment.features.write_features(
        [
            Feature(
                "oi",
                "BTC-USDT-PERP",
                as_of - timedelta(minutes=1),
                {"text": "alpha beta gamma delta"},
                "synthetic:late",
            )
        ]
    )
    items = cast(list[dict[str, JsonValue]], environment.connection.response["items"])
    items[0]["source_id"] = "synthetic:late"
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT


@pytest.mark.parametrize("wrong_url", [False, True])
async def test_web_source_uses_existing_original_text_and_verifies_url(
    environment: EvidenceEnvironment,
    as_of: datetime,
    wrong_url: bool,
) -> None:
    observation = environment.artifacts.put(
        b"alpha beta gamma delta",
        source_id="synthetic:web",
        source_uri="https://example.test/source",
        known_at=as_of - timedelta(seconds=2),
        media_type="text/plain; charset=utf-8",
    )
    environment.features.write_features(
        [
            Feature(
                "web_search",
                "BTC-USDT-PERP",
                observation.known_at,
                {
                    "url": "https://example.test/wrong" if wrong_url else observation.source_uri,
                    "artifact_observation_id": observation.observation_id,
                },
                observation.source_id,
            )
        ]
    )
    environment.runner.handlers[ResearchStage.PREPARE] = PrepareStage(
        environment.features, feature_types=("kline_1m", "funding_rate", "oi", "web_search")
    )
    for item in cast(list[dict[str, JsonValue]], environment.connection.response["items"]):
        item["source_id"] = observation.source_id
    if wrong_url:
        with pytest.raises(CoreError) as caught:
            await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
        assert caught.value.code is ErrorCode.EVIDENCE_INSUFFICIENT
        assert environment.connection.calls == []
    else:
        run = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
        evidence = cast(dict[str, JsonValue], run.checkpoint["evidence"])
        items = cast(list[dict[str, JsonValue]], evidence["items"])
        assert all(item["artifact_observation_id"] == observation.observation_id for item in items)
        assert all(
            item["known_at"] == observation.known_at.isoformat().replace("+00:00", "Z")
            for item in items
        )
        assert json.dumps(evidence)


@pytest.mark.parametrize("reverse", [False, True])
async def test_repeated_source_uses_latest_frozen_observation_independent_of_order(
    environment: EvidenceEnvironment,
    as_of: datetime,
    reverse: bool,
) -> None:
    observations = [
        environment.artifacts.put(
            b"alpha beta gamma delta",
            source_id="synthetic:repeated-web",
            source_uri="https://example.test/repeated",
            known_at=as_of - timedelta(seconds=seconds),
            media_type="text/plain; charset=utf-8",
        )
        for seconds in (3, 2)
    ]
    environment.features.write_features(
        [
            Feature(
                "web_search",
                "BTC-USDT-PERP",
                observation.known_at,
                {
                    "url": observation.source_uri,
                    "artifact_observation_id": observation.observation_id,
                },
                observation.source_id,
            )
            for observation in observations
        ]
    )
    environment.runner.handlers[ResearchStage.PREPARE] = PrepareStage(
        environment.features, feature_types=("kline_1m", "funding_rate", "oi", "web_search")
    )
    run = await environment.runner.run_until("r1", ResearchStage.PREPARE)
    if reverse:
        prepared = cast(dict[str, JsonValue], run.checkpoint["prepared"])
        prepared["features"] = list(reversed(cast(list[JsonValue], prepared["features"])))
    _, sources = sources_for_run(run, environment.features, environment.artifacts)
    selected = sources["synthetic:repeated-web"]
    assert selected.known_at == observations[1].known_at
    assert selected.artifact_observation_id == observations[1].observation_id
    assert all(
        environment.artifacts.get_observation(item.observation_id) == item for item in observations
    )
    for item in cast(list[dict[str, JsonValue]], environment.connection.response["items"]):
        item["source_id"] = selected.source_id
    completed = await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    bundle = cast(dict[str, JsonValue], completed.checkpoint["evidence"])
    cited = cast(list[dict[str, JsonValue]], bundle["items"])
    assert all(
        item["artifact_observation_id"] == selected.artifact_observation_id for item in cited
    )
    expected_time = selected.known_at.isoformat().replace("+00:00", "Z")
    assert all(item["known_at"] == expected_time for item in cited)


async def test_same_source_and_time_with_conflicting_material_is_rejected(
    environment: EvidenceEnvironment,
    as_of: datetime,
) -> None:
    environment.features.write_features(
        [
            Feature(
                "other_type",
                "BTC-USDT-PERP",
                as_of - timedelta(seconds=1),
                {"text": "conflicting original"},
                "synthetic:0",
            )
        ]
    )
    environment.runner.handlers[ResearchStage.PREPARE] = PrepareStage(
        environment.features, feature_types=("kline_1m", "funding_rate", "oi", "other_type")
    )
    await environment.runner.run_until("r1", ResearchStage.PREPARE)
    with pytest.raises(CoreError) as caught:
        await environment.runner.run_until("r1", ResearchStage.EVIDENCE)
    assert caught.value.context["reason"] == "ambiguous_source_identifier"
    assert environment.connection.calls == []
