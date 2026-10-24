"""计算已声明观察的变化；无法在纯层把原件声明升级为因果识别。"""

from datetime import datetime
from decimal import Decimal, DecimalException, Inexact, Rounded, localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import DECIMAL_CONTEXT, decimal_text, utc
from packages.core_v3.forecast.causal_graph_models import (
    CausalAssessment,
    CausalEdgeAssessment,
    CausalMath,
    CausalNodeAssessment,
    CausalNodeDefinition,
    CausalObservation,
    CausalTemplate,
    NodeObservationPolicy,
)


def _node_reason(
    node: CausalNodeDefinition,
    observations: tuple[CausalObservation, ...],
    policy: NodeObservationPolicy | None,
    cutoff: datetime,
) -> str | None:
    if (
        policy is None
        or len(observations) != 2
        or {item.role for item in observations} != {"baseline", "after"}
    ):
        return "source_or_window_missing"
    if policy.unit != node.unit or any(item.unit != node.unit for item in observations):
        return "unit_mismatch"
    if any(set(item.values) != set(node.fields) for item in observations):
        return "metric_fields_mismatch"
    if node.value_domain == "positive" and any(
        Decimal(value) <= 0 for item in observations for value in item.values.values()
    ):
        return "observation_value_domain_invalid"
    if policy.after_end >= cutoff:
        return "window_not_complete"
    for item in observations:
        start, end = (
            (policy.baseline_start, policy.baseline_end)
            if item.role == "baseline"
            else (policy.after_start, policy.after_end)
        )
        if item.reference.source_id not in policy.source_ids:
            return "source_outside_policy"
        if not item.coverage_start <= start <= item.event_time <= end <= item.coverage_end:
            return "window_coverage_incomplete"
        if (cutoff - item.event_time).total_seconds() > policy.freshness_seconds:
            return "observation_not_fresh"
    return None


def _node(
    node: CausalNodeDefinition,
    observations: tuple[CausalObservation, ...],
    policy: NodeObservationPolicy | None,
    cutoff: datetime,
) -> CausalNodeAssessment:
    reason = _node_reason(node, observations, policy, cutoff)
    differences = None
    if reason is None:
        baseline = next(item for item in observations if item.role == "baseline")
        after = next(item for item in observations if item.role == "after")
        with localcontext(DECIMAL_CONTEXT) as active:
            active.traps[Inexact] = active.traps[Rounded] = True
            differences = {
                key: decimal_text(Decimal(after.values[key]) - Decimal(baseline.values[key]))
                for key in node.fields
            }
    return CausalNodeAssessment(
        node_id=node.node_id,
        status="unknown" if reason else "observed_unverified",
        differences=differences,
        difference_unit=node.difference_unit,
        hypothesis=node.hypothesis,
        reasons=(reason,) if reason else ("source_original_not_verified",),
        observation_ids=tuple(item.reference.observation_id for item in observations),
    )


def assess_graph_values(
    template: CausalTemplate,
    observations: tuple[CausalObservation, ...],
    policies: tuple[NodeObservationPolicy, ...],
    *,
    cutoff: datetime,
) -> CausalMath:
    cutoff = utc(cutoff)
    template = CausalTemplate.model_validate(template.model_dump(mode="python", warnings="error"))
    observations = tuple(
        CausalObservation.model_validate(item.model_dump(mode="python", warnings="error"))
        for item in observations
    )
    policies = tuple(
        NodeObservationPolicy.model_validate(item.model_dump(mode="python", warnings="error"))
        for item in policies
    )
    ids = {node.node_id for node in template.nodes}
    if (
        any(
            item.node_id not in ids or item.known_at >= cutoff
            for item in (*observations, *policies)
        )
        or len({(item.node_id, item.role) for item in observations}) != len(observations)
        or len({item.node_id for item in policies}) != len(policies)
        or (template.known_at is not None and template.known_at >= cutoff)
        or any(
            ref.known_at >= cutoff
            for ref in (
                *template.primary_refs,
                *(ref for edge in template.edges for ref in edge.primary_refs),
            )
        )
    ):
        raise ValueError("节点/政策身份或严格known_at截止不一致。")
    return CausalMath(
        nodes=tuple(
            _node(
                node,
                tuple(item for item in observations if item.node_id == node.node_id),
                next((item for item in policies if item.node_id == node.node_id), None),
                cutoff,
            )
            for node in template.nodes
        ),
        edges=tuple(
            CausalEdgeAssessment(source=edge.source, target=edge.target, mechanism=edge.mechanism)
            for edge in template.edges
        ),
        reasons=("causal_source_proof_unverified", "template_primary_proof_unverified"),
    )


def evaluate_causal_graph(
    template: CausalTemplate,
    observations: tuple[CausalObservation, ...],
    policies: tuple[NodeObservationPolicy, ...],
    *,
    cutoff: datetime,
) -> CausalAssessment:
    try:
        template = CausalTemplate.model_validate(
            template.model_dump(mode="python", warnings="error")
        )
        observations = tuple(
            CausalObservation.model_validate(item.model_dump(mode="python", warnings="error"))
            for item in observations
        )
        policies = tuple(
            NodeObservationPolicy.model_validate(item.model_dump(mode="python", warnings="error"))
            for item in policies
        )
        result = assess_graph_values(template, observations, policies, cutoff=cutoff)
        return CausalAssessment(
            **result.model_dump(mode="python"),
            template=template,
            observations=observations,
            policies=policies,
            cutoff=cutoff,
        )
    except (ValueError, TypeError, DecimalException) as error:
        raise CoreError(
            ErrorCode.STAGE_TRANSITION_INVALID,
            "因果观察的来源声明、窗口或数值不一致。",
            reason="event_causal_input_invalid",
        ) from error
