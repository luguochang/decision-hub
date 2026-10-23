"""审核只能给出问题与裁决；原件、研究身份和轮次证明由程序补全。"""

import re
from datetime import datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.forecast.base_rate_models import BaseRateModel, canonical_bytes, utc
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import plan_requires_audit
from packages.core_v3.horizons import Horizon
from packages.core_v3.research.evidence_models import EvidenceBundle
from packages.core_v3.research.review_provenance import validate_review_provenance
from packages.core_v3.research.state_machine import JsonValue


class ReviewFinding(BaseRateModel):
    severity: Literal["critical", "major", "minor"]
    message: str
    evidence_source_ids: tuple[str, ...]

    @field_validator("message")
    @classmethod
    def message_nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("审核问题说明不能为空。")
        return value

    @field_validator("evidence_source_ids")
    @classmethod
    def citations(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.strip() for value in values) or len(set(values)) != len(values):
            raise ValueError("审核来源不能空白或重复。")
        return values


class ReviewResponse(BaseRateModel):
    verdict: Literal["approve", "revise"]
    summary: str
    findings: tuple[ReviewFinding, ...]

    @field_validator("summary")
    @classmethod
    def summary_nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("审核结论说明不能为空。")
        return value

    @model_validator(mode="after")
    def consistent_verdict(self) -> Self:
        if self.verdict == "revise" and not self.findings:
            raise ValueError("退回须给出至少一个具体问题。")
        if self.verdict == "approve" and any(
            item.severity in ("critical", "major") for item in self.findings
        ):
            raise ValueError("存在严重或主要问题时不能批准。")
        return self


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError("审核绑定须为严格对象。")
    return value


def _bound_materials(
    binding: dict[str, JsonValue],
) -> tuple[dict[str, JsonValue], PlanBundle, EvidenceBundle]:
    if set(binding) != {"review_inputs", "role", "materials"} or binding["role"] != "独立审核":
        raise ValueError("审核槽角色及冻结输入绑定不完整。")
    manifest = _object(binding["review_inputs"])
    materials = _object(binding["materials"])
    plan = PlanBundle.model_validate_json(canonical_bytes(materials["plan"]))
    expected = (
        {"plan", "evidence", "audit_provenance"}
        if plan_requires_audit(plan.schema_version)
        else {"plan", "evidence"}
    )
    if set(materials) != expected:
        raise ValueError("审核材料须是已核方案、当前证据及对应版本来源材料。")
    if plan_requires_audit(plan.schema_version):
        validate_review_provenance(plan, _object(materials["audit_provenance"]))
    evidence = EvidenceBundle.model_validate_json(canonical_bytes(materials["evidence"]))
    return manifest, plan, evidence


def _manifest_for(
    plan: PlanBundle, evidence: EvidenceBundle, actual: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    forecast_inputs = plan.forecast.input_manifest
    owner, reference = actual.get("plan_attempt_id"), actual.get("plan_cost_reference_sha256")
    if (
        not isinstance(owner, str)
        or not owner.strip()
        or not isinstance(reference, str)
        or re.fullmatch(r"[0-9a-f]{64}", reference) is None
    ):
        raise ValueError("审核须保留真实方案owner与成本原件指纹。")
    return {
        "run_id": plan.run_id,
        "symbol": plan.symbol,
        "horizon": plan.horizon,
        "as_of": plan.as_of.isoformat(),
        "target_end": plan.target_end.isoformat(),
        "prepared_sha256": forecast_inputs.get("prepared_sha256"),
        "evidence_sha256": digest(evidence.model_dump(mode="json")),
        "base_rate_reference_sha256": forecast_inputs.get("base_rate_reference_sha256"),
        "base_rate_result_sha256": plan.forecast.base_rate.result_sha256,
        "forecast_sha256": plan.forecast_sha256,
        "plan_cost_reference_sha256": reference,
        "cost_manifest_sha256": plan.cost_inputs_sha256,
        "plan_sha256": digest(plan.model_dump(mode="json")),
        "forecast_inputs_sha256": plan.inputs_sha256,
        "plan_attempt_id": owner,
    }


class ReviewDecision(ReviewResponse):
    schema_version: Literal[1] = 1
    run_id: str
    symbol: Literal["BTC-USDT-PERP", "ETH-USDT-PERP"]
    horizon: Horizon
    as_of: datetime
    target_end: datetime
    attempt_id: str = Field(min_length=1)
    plan_sha256: str
    forecast_sha256: str
    cost_manifest_sha256: str
    evidence_sha256: str
    input_manifest: dict[str, JsonValue]
    input_sha256: str
    session_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    cassette_id: str = Field(min_length=1)
    turn: int = Field(ge=0)
    end_seq: int = Field(ge=0)
    original_response: dict[str, JsonValue]
    role: Literal["独立审核"] = "独立审核"
    slot: Literal["review:independent"] = "review:independent"

    @field_validator("as_of", "target_end")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        return utc(value)

    @field_validator("turn", "end_seq", mode="before")
    @classmethod
    def sequence(cls, value: object) -> int:
        if type(value) is not int or value < 0:
            raise ValueError("原生审核轮次与事件序号须为非负整数。")
        return value

    @field_validator("run_id", "attempt_id", "session_id", "request_id", "cassette_id")
    @classmethod
    def nonempty_identity(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("审核身份及轮次原件信息不能为空。")
        return value

    @model_validator(mode="after")
    def valid_materials(self) -> Self:
        manifest, plan, evidence = _bound_materials(self.input_manifest)
        expected = _manifest_for(plan, evidence, manifest)
        identity = self.run_id, self.symbol, self.horizon, self.as_of, self.target_end
        if (
            identity != (plan.run_id, plan.symbol, plan.horizon, plan.as_of, plan.target_end)
            or (evidence.run_id, evidence.symbol, evidence.horizon, evidence.as_of) != identity[:4]
            or manifest != expected
            or self.input_sha256 != digest(self.input_manifest)
        ):
            raise ValueError("审核输入与冻结方案或研究身份不一致。")
        for key in ("plan_sha256", "forecast_sha256", "cost_manifest_sha256", "evidence_sha256"):
            if getattr(self, key) != manifest[key]:
                raise ValueError("审核来源摘要与模型输入不一致。")
        if manifest["evidence_sha256"] != plan.forecast.input_manifest.get(
            "evidence_sha256"
        ) or plan.forecast.materials.get("evidence") != [
            item.model_dump(mode="json") for item in evidence.items
        ]:
            raise ValueError("审核证据须与本轮预测材料逐项相等。")
        self._independence(plan, evidence)
        trusted = {item.source_id for item in evidence.items}
        if any(not set(item.evidence_source_ids) <= trusted for item in self.findings):
            raise ValueError("审核引用不属于本轮真实证据。")
        return self

    def _independence(self, plan: PlanBundle, evidence: EvidenceBundle) -> None:
        if self.session_id in {
            evidence.session_id,
            *(view.session_id for view in plan.forecast.views),
        }:
            raise ValueError("审核须有独立于证据与预测的会话。")
        if self.request_id in {
            evidence.request_id,
            *(view.request_id for view in plan.forecast.views),
        }:
            raise ValueError("审核须有独立请求原件。")

    @model_validator(mode="after")
    def valid_original(self) -> Self:
        original = ReviewResponse.model_validate_json(canonical_bytes(self.original_response))
        if (self.verdict, self.summary, self.findings) != (
            original.verdict,
            original.summary,
            original.findings,
        ):
            raise ValueError("审核裁决必须从原答重新解析，不能只信业务缓存。")
        return self
