"""旧方案输出不增加null字段；v4字段不能偷渡到旧版本。"""

from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from packages.core_v3.forecast.base_rate_models import canonical_bytes
from packages.core_v3.forecast.plan_models import PlanBundle
from packages.core_v3.forecast.plan_policy import PlanVersion
from packages.core_v3.forecast.planner import build_plan

from .test_long_window_support import long_case
from .test_plan_support import plan_case


@pytest.mark.parametrize("version", [1, 2, 3])
async def test_legacy_versions_omit_activation_in_all_serializations_and_reject_new_contract(
    db_path: Path, version: PlanVersion
) -> None:
    values = await (long_case(db_path, "24h") if version == 3 else plan_case(db_path))
    old = build_plan(*values, schema_version=version)
    raw = old.model_dump(mode="json")
    assert "activation" not in raw and "activation" not in old.model_dump(mode="python")
    assert b'"activation"' not in old.model_dump_json().encode()
    assert canonical_bytes(raw) == canonical_bytes(
        PlanBundle.model_validate_json(canonical_bytes(raw)).model_dump(mode="json")
    )
    payload = build_plan(*values, schema_version=cast(PlanVersion, 4)).model_dump(mode="json")[
        "activation"
    ]
    with pytest.raises(ValidationError):
        PlanBundle.model_validate_json(canonical_bytes({**raw, "activation": payload}))


@pytest.mark.parametrize("version", [True, 4.0])
async def test_v4_version_cannot_be_a_boolean_or_float(db_path: Path, version: object) -> None:
    plan = build_plan(*await plan_case(db_path), schema_version=cast(PlanVersion, 4))
    with pytest.raises(ValidationError):
        PlanBundle.model_validate_json(
            canonical_bytes({**plan.model_dump(mode="json"), "schema_version": version})
        )
