"""审核必须能看见实际参考原件和预热规则，旧审核原字节另有回放。"""

from dataclasses import replace
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.research.review_bindings import make_review_binding, review_materials
from packages.core_v3.research.review_inputs import load_review_inputs
from packages.core_v3.research.review_provenance import validate_review_provenance

from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


async def test_auditor_receives_actual_reference_row_and_explicit_warmup_rules(
    review_harness: ReviewHarness,
    tmp_path: Path,
) -> None:
    env = review_harness.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    inputs = await load_review_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=tmp_path,
        session_logs=env.logs,
    )
    assert inputs.plan.schema_version == 2 and inputs.audit_provenance is not None
    provenance = inputs.audit_provenance
    validate_review_provenance(inputs.plan, provenance)
    assert review_materials(inputs)["audit_provenance"] == provenance
    reference = provenance["reference_feature"]
    assert isinstance(reference, dict) and reference["source_id"] == inputs.plan.reference_source_id
    data = reference["data"]
    assert isinstance(data, dict) and isinstance(data["raw"], list) and len(data["raw"]) == 9
    assert data["raw"][4] == inputs.plan.reference_price
    base = provenance["base_rate"]
    assert isinstance(base, dict) and "预热" in str(base["sample_inclusion"])
    assert base["config_sha256"] == inputs.parents.inputs.base_rate.config_sha256
    with pytest.raises(CoreError):
        make_review_binding(replace(inputs, audit_provenance=None))
