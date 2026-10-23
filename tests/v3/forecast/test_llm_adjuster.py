"""本业务边界使用完整合成 turn 证明与真实检查点，不调用模型或网络。"""

import hashlib
import json
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate import calculate_base_rate
from packages.core_v3.forecast.input_models import ForecastInputs
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster
from packages.core_v3.research.dsh_events import EventJournal
from packages.core_v3.research.evidence_models import EvidenceBundle, EvidenceItem
from packages.core_v3.research.execution_store import ExecutionStore
from packages.core_v3.research.model_turn_models import RecordedModelTurn
from packages.core_v3.research.prepared import PreparedFeature, PreparedInformationSet
from packages.core_v3.research.runner_types import StageContext
from packages.core_v3.research.state_machine import JsonValue, ResearchStage, ResearchStore

from .test_base_rate import AS_OF, inputs


def canonical(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def sha(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def output() -> dict[str, JsonValue]:
    return {
        "probabilities": {"up": 0.5, "down": 0.25, "neutral": 0.25},
        "adjustment_reason": "合成证据使判断偏离历史基率。",
        "evidence_source_ids": ["synthetic:0"],
    }


def synthetic_evidence(run_id: str) -> EvidenceBundle:
    return EvidenceBundle(
        run_id=run_id,
        symbol="BTC-USDT-PERP",
        horizon="4h",
        as_of=AS_OF,
        items=tuple(
            EvidenceItem(
                role="key" if index < 3 else "counter",
                claim=f"合成观点{index}",
                quote=f"合成引文{index}",
                source_id=f"synthetic:{index}",
                known_at=AS_OF - timedelta(seconds=1),
                artifact_observation_id=f"synthetic:artifact:{index}",
            )
            for index in range(4)
        ),
        session_id="synthetic:evidence-session",
        request_id="synthetic:evidence-request",
        turn=1,
        end_seq=3,
        cassette_id="synthetic:evidence-cassette",
    )


def synthetic_reference() -> PreparedFeature:
    price = "12345678901234567890.1234500"
    opened = AS_OF - timedelta(minutes=2)
    return PreparedFeature(
        feature_type="kline_1m",
        symbol="BTC-USDT-PERP",
        known_at=AS_OF - timedelta(seconds=1),
        data={
            "event_time": opened.isoformat(),
            "synthetic": True,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": "1",
            "volume_ccy": "1",
            "volume_quote": price,
            "raw": [str(int(opened.timestamp() * 1000)), *(price,) * 4, "1", "1", price, "1"],
        },
        source_id="synthetic:reference",
    )


def setup(db_path: Path) -> tuple[StageContext, ForecastInputs]:
    research = ResearchStore(db_path)
    run = research.create_run("synthetic-run", "BTC-USDT-PERP", "4h", AS_OF)
    reference = synthetic_reference()
    prepared = PreparedInformationSet(
        run_id=run.run_id,
        symbol="BTC-USDT-PERP",
        horizon="4h",
        as_of=AS_OF,
        features=(reference,),
        missing_feature_types=(),
    )
    evidence = synthetic_evidence(run.run_id)
    base_rate = calculate_base_rate(inputs())
    checkpoint: dict[str, JsonValue] = {
        "prepared": cast(dict[str, JsonValue], prepared.model_dump(mode="json")),
        "evidence": cast(dict[str, JsonValue], evidence.model_dump(mode="json")),
        "base_rate_inputs": {"synthetic": True, "manifest_sha256": base_rate.manifest_sha256},
        "preserved": "yes",
    }
    manifest: dict[str, JsonValue] = {
        "prepared_sha256": sha(checkpoint["prepared"]),
        "evidence_sha256": sha(checkpoint["evidence"]),
        "base_rate_reference_sha256": sha(checkpoint["base_rate_inputs"]),
        "base_rate_result_sha256": sha(base_rate.model_dump(mode="json")),
        "reference": {
            "price": reference.data["close"],
            "at": (AS_OF - timedelta(minutes=1)).isoformat(),
            "known_at": reference.known_at.isoformat(),
            "source_id": reference.source_id,
            "artifact_observation_id": "synthetic:reference-artifact",
            "feature_sha256": sha(reference.model_dump(mode="json")),
            "raw_sha256": sha(reference.data["raw"]),
        },
    }
    manifest["reference_sha256"] = sha(manifest["reference"])
    for stage in (ResearchStage.PREPARE, ResearchStage.EVIDENCE, ResearchStage.FORECAST):
        run = research.transition(run.run_id, stage, checkpoint, run.version)
    executions = ExecutionStore(research)
    attempt = executions.begin(run)
    context = StageContext(executions, run, attempt.attempt_id)
    return context, ForecastInputs(
        run_id=run.run_id,
        symbol="BTC-USDT-PERP",
        horizon="4h",
        as_of=AS_OF,
        target_end=AS_OF + timedelta(hours=4),
        base_rate=base_rate,
        evidence=evidence,
        input_manifest=manifest,
        reference_price=cast(str, reference.data["close"]),
        reference_at=AS_OF - timedelta(minutes=1),
        reference_known_at=reference.known_at,
        reference_source_id=reference.source_id,
    )


class ProofExecutor:
    def __init__(self, response: dict[str, JsonValue] | None = None) -> None:
        self.response = output() if response is None else response
        self.calls: list[tuple[str, dict[str, JsonValue], str]] = []

    async def complete(
        self,
        context: StageContext,
        *,
        slot: str,
        input_manifest: dict[str, JsonValue],
        prompt: str,
        session_id: str | None = None,
    ) -> RecordedModelTurn:
        self.calls.append((slot, input_manifest, prompt))
        session = session_id or "synthetic:forecast-session"
        events: list[dict[str, JsonValue]] = [
            {"type": "turn/start", "seq": 0, "time": 0, "data": {"turn": 1}},
            {
                "type": "user/message",
                "seq": 1,
                "time": 0,
                "data": {"source": {"kind": "user", "rpcId": "synthetic:forecast-request"}},
            },
            {
                "type": "assistant/message",
                "seq": 2,
                "time": 0,
                "data": {
                    "turn": 1,
                    "step": 0,
                    "message": {"content": [{"type": "text", "text": canonical(self.response)}]},
                },
            },
            {
                "type": "turn/end",
                "seq": 3,
                "time": 0,
                "data": {"turn": 1, "reason": {"kind": "completed"}},
            },
        ]
        journal = EventJournal()
        journal.add([{"type": "event", "event": event} for event in events])
        result = journal.completed(session, "synthetic:forecast-request", -1)
        assert result is not None
        context.save_checkpoint({**context.run.checkpoint, "synthetic_raw_saved": True})
        return RecordedModelTurn(
            result=result,
            cassette_id="synthetic:forecast-cassette",
            input_sha256=sha(input_manifest),
        )


async def test_real_checkpoint_contains_validated_view_and_compact_actual_prompt(
    db_path: Path,
) -> None:
    context, loaded = setup(db_path)
    executor = ProofExecutor()
    view = await LlmAdjuster(executor).estimate(context, loaded)
    assert view.probabilities == {"up": 0.5, "down": 0.25, "neutral": 0.25}
    assert view.base_rate_deltas == {"up": 0.5, "down": 0.25, "neutral": -0.75}
    assert view.reference_price == "12345678901234567890.1234500"
    assert (
        view.session_id == "synthetic:forecast-session"
        and view.request_id == "synthetic:forecast-request"
    )
    assert (
        view.cassette_id == "synthetic:forecast-cassette" and view.turn == 1 and view.end_seq == 3
    )
    assert view.market_anchor is None and view.calibrator is None and view.calibrated is False
    assert view.calibration_label == "研究估计，未校准"
    assert context.run.checkpoint["preserved"] == "yes"
    assert context.run.checkpoint["synthetic_raw_saved"] is True
    views = context.run.checkpoint["forecast_views"]
    assert isinstance(views, dict) and views["balanced"] == view.model_dump(mode="json")
    slot, manifest, prompt = executor.calls[0]
    assert slot == "forecast:balanced" and manifest["role"] == "综合判断"
    assert '"neutral":1.0' in prompt and "0.5%" in prompt
    assert "合成观点3" in prompt and "合成引文3" in prompt
    assert "synthetic:hour:" not in prompt and '"samples"' not in prompt
    assert "其他视角结果禁止出现在这里" not in prompt


@pytest.mark.parametrize(
    "probabilities",
    [
        {"up": 0.5, "down": 0.5},
        {"up": 0.8, "down": 0.8, "neutral": 0.1},
        {"up": True, "down": 0, "neutral": 0},
        {"up": -0.1, "down": 0.6, "neutral": 0.5},
    ],
)
async def test_invalid_model_distribution_stays_failure_with_raw_proof(
    db_path: Path,
    probabilities: dict[str, JsonValue],
) -> None:
    context, loaded = setup(db_path)
    executor = ProofExecutor({**output(), "probabilities": probabilities})
    with pytest.raises(CoreError) as caught:
        await LlmAdjuster(executor).estimate(context, loaded)
    assert caught.value.code is ErrorCode.PROBABILITY_SUM_INVALID
    assert context.run.checkpoint["synthetic_raw_saved"] is True
    assert "forecast_views" not in context.run.checkpoint


@pytest.mark.parametrize("references", [[], ["invented"], ["synthetic:0", "synthetic:0"]])
async def test_invalid_or_unproven_citations_are_rejected(
    db_path: Path, references: list[str]
) -> None:
    context, loaded = setup(db_path)
    executor = ProofExecutor({**output(), "evidence_source_ids": cast(list[JsonValue], references)})
    with pytest.raises(CoreError):
        await LlmAdjuster(executor).estimate(context, loaded)
    assert context.run.checkpoint["synthetic_raw_saved"] is True
    assert "forecast_views" not in context.run.checkpoint


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other-run"),
        ("symbol", "ETH-USDT-PERP"),
        ("target_end", AS_OF + timedelta(hours=24)),
        ("as_of", AS_OF.replace(tzinfo=None)),
    ],
)
async def test_wrong_identity_or_naive_inputs_fail_before_model(
    db_path: Path,
    field: str,
    value: object,
) -> None:
    context, loaded = setup(db_path)
    bad = loaded.model_copy(update={field: value})
    executor = ProofExecutor()
    with pytest.raises(CoreError):
        await LlmAdjuster(executor).estimate(context, bad)
    assert executor.calls == [] and "synthetic_raw_saved" not in context.run.checkpoint


async def test_stale_current_evidence_is_rejected_before_side_effect(db_path: Path) -> None:
    context, loaded = setup(db_path)
    context.save_checkpoint({**context.run.checkpoint, "evidence": {"new_round": True}})
    executor = ProofExecutor()
    with pytest.raises(CoreError):
        await LlmAdjuster(executor).estimate(context, loaded)
    assert executor.calls == []


async def test_cached_business_json_never_skips_raw_validation_or_leaves_old_success(
    db_path: Path,
) -> None:
    context, loaded = setup(db_path)
    executor = ProofExecutor()
    adjuster = LlmAdjuster(executor)
    await adjuster.estimate(context, loaded)
    executor.response = cast(
        dict[str, JsonValue], {**output(), "probabilities": {"up": 1, "down": 1, "neutral": 1}}
    )
    with pytest.raises(CoreError):
        await adjuster.estimate(context, loaded)
    views = context.run.checkpoint.get("forecast_views", {})
    assert isinstance(views, dict) and "balanced" not in views
    assert len(executor.calls) == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("reference_price", "999"),
        ("reference_at", AS_OF - timedelta(seconds=30)),
        ("reference_source_id", "synthetic:other"),
    ],
)
async def test_reference_fields_cannot_detach_from_authoritative_manifest(
    db_path: Path,
    field: str,
    value: object,
) -> None:
    context, loaded = setup(db_path)
    executor = ProofExecutor()
    with pytest.raises(CoreError):
        await LlmAdjuster(executor).estimate(context, loaded.model_copy(update={field: value}))
    assert executor.calls == []


async def test_low_decimal_precision_cannot_change_valid_view_or_delta(db_path: Path) -> None:
    from decimal import localcontext

    context, loaded = setup(db_path)
    response: dict[str, JsonValue] = {
        **output(),
        "probabilities": {"up": 1 / 3, "down": 1 / 3, "neutral": 1 / 3},
    }
    with localcontext() as settings:
        settings.prec = 2
        view = await LlmAdjuster(ProofExecutor(response)).estimate(context, loaded)
    assert view.probabilities == {"up": 0.333334, "down": 0.333333, "neutral": 0.333333}
    assert view.base_rate_deltas == {"up": 0.333334, "down": 0.333333, "neutral": -0.666667}
