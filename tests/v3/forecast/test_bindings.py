"""独立纯构造与冻结中的 T202 指纹保持兼容，不改已有实现。"""

from copy import deepcopy
from pathlib import Path

from packages.core_v3.forecast.bindings import (
    FORECAST_ROLES,
    forecast_materials,
    forecast_prompt,
    make_view_binding,
)
from packages.core_v3.forecast.llm_adjuster import LlmAdjuster

from .test_llm_adjuster import ProofExecutor, setup


async def test_public_binding_preserves_existing_live_protocol_fingerprint(db_path: Path) -> None:
    context, inputs = setup(db_path)
    for key, role in FORECAST_ROLES:
        executor = ProofExecutor()
        await LlmAdjuster(executor).estimate(context, inputs, view_key=key, role=role)
        _, actual, prompt = executor.calls[0]
        binding = make_view_binding(inputs, key, role)
        assert binding == actual
        assert binding["materials"] == forecast_materials(inputs)
        assert forecast_prompt(forecast_materials(inputs), role) == prompt


def test_binding_does_not_alias_or_modify_original_input_manifest(db_path: Path) -> None:
    _, inputs = setup(db_path)
    before = deepcopy(inputs.input_manifest)
    binding = make_view_binding(inputs, "macro", "宏观视角")
    linked = binding["forecast_inputs"]
    assert isinstance(linked, dict)
    linked["prepared_sha256"] = "tampered-copy"
    assert inputs.input_manifest == before


def test_compact_materials_keep_all_current_evidence_beyond_minimum(db_path: Path) -> None:
    _, inputs = setup(db_path)
    extra = inputs.evidence.items[0].model_copy(
        update={"source_id": "synthetic:extra", "claim": "额外已核验证据"}
    )
    evidence = inputs.evidence.model_copy(update={"items": (*inputs.evidence.items, extra)})
    materials = forecast_materials(inputs.model_copy(update={"evidence": evidence}))
    records = materials["evidence"]
    assert isinstance(records, list) and len(records) == 5
    assert isinstance(records[-1], dict) and records[-1]["source_id"] == "synthetic:extra"
