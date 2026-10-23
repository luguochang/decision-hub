"""把已核参考行情和训练边界呈给审核者，完整原件仍在冻结清单中。"""

from datetime import timedelta
from typing import cast

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import (
    BaseRateConfig,
    BaseRateSample,
    base_rate_config,
    canonical_bytes,
)
from packages.core_v3.forecast.input_models import ReferenceInput, digest, minute_reference
from packages.core_v3.forecast.plan_inputs import VerifiedPlanInputs
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.horizons import parse_horizon
from packages.core_v3.research.prepared import PreparedFeature, PreparedInformationSet
from packages.core_v3.research.state_machine import JsonValue, ResearchRun

SAMPLE_INCLUSION = (
    "365天窗口内UTC每4小时锚为候选，25小时预热仅用于24小时RV，不计入标签窗口；"
    "只纳入完整且目标已成熟的4小时样本，按当前波动状态匹配；"
    "终点简单收益±0.5%含边界为neutral，非首次触价标签。"
)


def sample_inclusion(config: BaseRateConfig) -> str:
    if config.horizon_hours == 4:
        return SAMPLE_INCLUSION
    anchor = "UTC每日锚" if config.horizon_hours == 24 else "UTC epoch对齐每72小时非重叠锚"
    return (
        f"{config.window_days}天窗口内{anchor}为候选，25小时预热仅用于24小时RV，不计入标签窗口；"
        f"只纳入完整且目标已成熟的{config.horizon_hours}小时样本，按当前波动状态匹配；"
        "终点简单收益±0.5%含边界为neutral，非首次触价标签。"
    )


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError("审核来源材料须为对象。")
    return value


def build_review_provenance(run: ResearchRun, parents: VerifiedPlanInputs) -> dict[str, JsonValue]:
    inputs, base = parents.inputs, parents.inputs.base_rate
    reference = ReferenceInput.model_validate_json(
        canonical_bytes(inputs.input_manifest["reference"])
    )
    prepared = PreparedInformationSet.model_validate_json(
        canonical_bytes(run.checkpoint["prepared"])
    )
    matches = [
        item
        for item in prepared.features
        if digest(item.model_dump(mode="json")) == reference.feature_sha256
    ]
    if len(matches) != 1:
        raise CoreError(ErrorCode.REPLAY_MISMATCH, "审核参考行情原件不唯一或缺失。")
    matched = [item for item in base.samples if item.regime == base.current_regime]
    examples = matched[:1] + (matched[-1:] if len(matched) > 1 else [])
    stats = base.model_dump(mode="json", exclude={"samples"})
    return cast(
        dict[str, JsonValue],
        {
            "reference_feature": matches[0].model_dump(mode="json"),
            "base_rate": {
                **stats,
                "sample_inclusion": sample_inclusion(base.config),
                "sample_examples": [item.model_dump(mode="json") for item in examples],
            },
        },
    )


def validate_review_provenance(plan: PlanBundle, value: dict[str, JsonValue]) -> None:
    if set(value) != {"reference_feature", "base_rate"}:
        raise ValueError("审核来源材料的字段不完整。")
    feature = PreparedFeature.model_validate_json(canonical_bytes(value["reference_feature"]))
    reference = ReferenceInput.model_validate_json(
        canonical_bytes(plan.forecast.input_manifest["reference"])
    )
    if (
        feature.feature_type != "kline_1m"
        or feature.symbol != plan.symbol
        or minute_reference(feature, reference.artifact_observation_id) != reference
    ):
        raise ValueError("审核参考K线须与预测的同一原件一致。")
    base = _object(value["base_rate"])
    summary = plan.forecast.base_rate.model_dump(mode="json", exclude={"result_sha256"})
    if any(base.get(key) != item for key, item in summary.items()):
        raise ValueError("审核基率材料须与冻结方案摘要一致。")
    config = BaseRateConfig.model_validate_json(canonical_bytes(base.get("config")))
    if (
        config.sha256 != summary["config_sha256"]
        or config != base_rate_config(parse_horizon(plan.horizon))
        or base.get("sample_inclusion") != sample_inclusion(config)
    ):
        raise ValueError("审核配置和预热说明须对应真实训练规则。")
    examples = base.get("sample_examples")
    if not isinstance(examples, list) or not 1 <= len(examples) <= 2:
        raise ValueError("审核须保留少量真实匹配样本示例。")
    for raw in examples:
        sample = BaseRateSample.model_validate_json(canonical_bytes(raw))
        if not (
            sample.regime == plan.forecast.base_rate.current_regime
            and plan.forecast.base_rate.window_start <= sample.anchor < sample.end <= plan.as_of
            and sample.end <= sample.known_at < plan.as_of
            and sample.end - sample.anchor == timedelta(hours=config.horizon_hours)
            and int(sample.anchor.timestamp()) % (config.horizon_hours * 3600) == 0
        ):
            raise ValueError("审核样本时点或状态不属于真实匹配范围。")
