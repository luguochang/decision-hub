from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from typing import Any

import pytest


def api() -> Any:
    try:
        return importlib.import_module(
            "packages.kernel.decision_hub_kernel.application.positioning_validation"
        )
    except ModuleNotFoundError:
        pytest.fail("T6 actual qualification metric explanation helper is missing")


def actual() -> dict[str, Any]:
    index = json.loads(Path("packs/positioning/model.v1.json").read_bytes())
    return json.loads(Path(index["model_path"]).read_bytes())["qualification"]


def test_actual_failed_gates_show_pooled_asset_month_and_eligible_bin_numbers() -> None:
    evidence = actual()
    before = copy.deepcopy(evidence)
    reasons = api().validation_reasons(evidence)
    joined = "\n".join(reasons)
    assert "总体" in joined and "-0.000170" in joined
    assert "-0.003536" in joined and "0.003339" in joined
    assert "BTC" in joined and "-0.004706" in joined and "0.003163" in joined
    assert "ETH" in joined and "-0.004372" in joined and "0.005637" in joined
    assert "19/44" in joined and "43.18%" in joined and "60.00%" in joined
    assert "n≥50" in joined and "29.59%" in joined and "8.00%" in joined
    assert "38.97%" not in joined  # This larger bin has n=41 and is ineligible.
    assert not any("最终留出" in reason for reason in reasons)
    assert evidence == before
    assert not any(reason.startswith("positioning_qualification_gate_failed") for reason in reasons)


def test_explanations_use_caller_values_and_thresholds_without_changing_gate_decisions() -> None:
    evidence = copy.deepcopy(actual())
    evidence.update(
        months_won=9,
        months=20,
        month_win_fraction=0.45,
        month_win_fraction_required=0.7,
        calibration_min_bin=60,
        calibration_max_gap=0.09,
    )
    evidence["pooled"].update(difference=-0.012345, ci95=[-0.02, 0.001234])
    evidence["reliability"] = [
        dict(n=60, gap=0.1234, **{"class": "up", "bin": 2}),
        dict(n=59, gap=0.99, **{"class": "down", "bin": 8}),
    ]
    before = copy.deepcopy(evidence)
    joined = "\n".join(api().validation_reasons(evidence))
    assert "-0.012345" in joined and "0.001234" in joined
    assert "9/20" in joined and "45.00%" in joined and "70.00%" in joined
    assert "n≥60" in joined and "12.34%" in joined and "9.00%" in joined
    assert "99.00%" not in joined
    assert evidence == before


def test_only_failed_gate_is_explained_and_holdout_values_are_dynamic() -> None:
    evidence = copy.deepcopy(actual())
    evidence["gates"] = {str(i): True for i in range(1, 6)}
    evidence["gates"]["5"] = False
    evidence["holdout"].update(n=123, log_loss=1.234567, base_log_loss=1.111111)
    reasons = api().validation_reasons(evidence)
    assert len(reasons) == 1
    assert "最终留出" in reasons[0] and "n=123" in reasons[0]
    assert "1.234567" in reasons[0] and "1.111111" in reasons[0]
    evidence["gates"]["5"] = True
    evidence["qualified"] = True
    assert api().validation_reasons(evidence) == []


def test_model_info_uses_actual_numeric_reasons_and_preserves_status(tmp_path: Path) -> None:
    from packages.kernel.decision_hub_kernel.application.positioning_live import (
        PositioningLiveSampler,
    )

    sampler = PositioningLiveSampler(root=tmp_path)
    info = sampler.model_info()
    assert info["status"] == "not_qualified"
    assert "19/44" in "\n".join(info["reasons"])
    assert sampler.validated_states("BTCUSDT") == ()
    assert sampler.validated_states("ETHUSDT") == ()
