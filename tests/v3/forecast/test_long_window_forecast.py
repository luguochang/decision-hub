"""新期限提示必须明确目标，旧4h录制指纹不随长周期扩展漂移。"""

from pathlib import Path

import pytest

from packages.core_v3.forecast.bindings import forecast_materials, forecast_prompt
from packages.core_v3.forecast.input_models import digest
from packages.core_v3.forecast.planner import build_plan

from .test_plan_support import plan_case


@pytest.mark.parametrize("horizon", ["24h", "72h"])
def test_subjective_prompt_explicitly_names_the_actual_horizon(horizon: str) -> None:
    prompt = forecast_prompt({"horizon": horizon}, "宏观视角")
    assert f"给出{horizon}方向主观估计" in prompt
    assert "给出4h方向主观估计" not in prompt


async def test_existing_four_hour_canonical_inputs_plans_and_prompt_do_not_change(
    db_path: Path,
) -> None:
    inputs, forecast, costs = await plan_case(db_path)
    values = {
        "inputs": inputs,
        "aggregate": forecast,
        "costs": costs,
        "plan_v1": build_plan(inputs, forecast, costs, schema_version=1),
        "plan_v2": build_plan(inputs, forecast, costs, schema_version=2),
    }
    expected = {
        "inputs": "58741c70732a9e3aa023611139dc190df8e7961e7463bf05dddde96eaea5546a",
        "aggregate": "a27c84fe6984bc789d4b7f72d92bc460950278a71d164cf138e635b757500817",
        "costs": "5648f814bf6fe093a22374c3e2d87bf1b89aeb3dcf5df06c9f2c1439cd477faa",
        "plan_v1": "fb206acd2ea9688ff028f092b496824cab0897d9da6ddd90f6fd1bfcb1df9b94",
        "plan_v2": "92434324bbe3a7bc055afa47cf72b9f50ea94220e5743ba92318c0a1420a21dc",
    }
    assert {key: digest(value.model_dump(mode="json")) for key, value in values.items()} == expected
    assert digest(forecast_prompt(forecast_materials(inputs), "宏观视角")) == (
        "fcbbbfd0d6367d261ac668797e2d5263870560fd3fb7b0a3cb9cd34aad7df8b7"
    )
    assert "long_window" not in inputs.input_manifest
    assert "long_window" not in forecast.materials
