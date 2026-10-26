"""Replay the two existing event byte guards; no SQL or product source overlay."""

from __future__ import annotations

import hashlib
import json
import runpy
import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "tests"))

from historical_test_runtime import OUTPUT_ROOT, SOURCE_ROOT  # noqa: E402
from pytest import MonkeyPatch  # noqa: E402

from packages.contracts_py.decision_hub_contracts import ResearchSessionRequest  # noqa: E402
from packages.kernel.decision_hub_kernel.application import research_evidence  # noqa: E402
from packages.kernel.decision_hub_kernel.ports.research_synthesis_protocol import (  # noqa: E402
    V2_DECISION_OUTPUT_SCHEMA_REF,
    V3_DECISION_OUTPUT_SCHEMA_REF,
)

n: dict[str, Any] = runpy.run_path(str(PACKAGE / "tests/test_daily_review_material.py"))
candidate, helper = n["CATALOG"], n["MATERIAL"]
f = json.loads((PACKAGE / "fixtures/native-event-fixture.json").read_bytes())
cat = f["options"]["review_originals"]
at = datetime.fromisoformat(cat["as_of"].replace("Z", "+00:00"))
request = ResearchSessionRequest.model_validate(f["request"])
m = {
    r["role"]: json.loads(r["body_json"])
    for r in cat["originals"]
    if r["source_kind"] == "server_material"
}
for r in cat["originals"]:
    if r["source_kind"] == "server_material":
        m[r["role"] + "_ref"] = r["original_ref"]
m["context"] = f["options"]["binding"]["context"]
m["method_ref"] = f["options"]["binding"]["method_ref"]
m["event_agenda"] = m["event_agenda"]["agenda"]
evidence = n["original_inputs"]()["evidence"].model_copy(
    update={
        "evidence_id": "synthetic_event_guard_history",
        "observed_at": at - timedelta(seconds=60),
        "received_at": at - timedelta(seconds=60),
    }
)
session = SimpleNamespace(
    scalars=lambda _query: SimpleNamespace(
        all=lambda: [SimpleNamespace(accepted_at=at - timedelta(seconds=60))]
    )
)


def enc(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


# These are the same independently recorded old-producer canonical outputs.
# Keeping public fixture bytes removes a copied production-preimage dependency.
legacy_full = json.loads((PACKAGE / "fixtures/event-guard-legacy-full.json").read_bytes())
res: list[dict[str, Any]] = []
with MonkeyPatch.context() as mp:
    mp.setattr(research_evidence, "_evidence_model", lambda _row: evidence)

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("event_guard_failed_material_was_requested")

    mp.setattr(helper, "read_daily_review_material_in_session", forbidden)
    for label, ref in (
        ("explicit_v3", V3_DECISION_OUTPUT_SCHEMA_REF),
        ("legacy_v2_with_real_upcoming", V2_DECISION_OUTPUT_SCHEMA_REF),
    ):
        req = request.model_copy(update={"output_schema_ref": ref})
        baseline_full = deepcopy(legacy_full)
        if label == "explicit_v3":
            baseline_full["request_hash"] = cat["request_hash"]
        baseline = {
            **baseline_full,
            "originals": [
                r
                for r in baseline_full["originals"]
                if r["role"] not in {"event_scenario_method", "event_scenario_plan"}
            ],
        }
        actual = candidate.read_review_originals_in_session(session, req, m, as_of=at)
        assert enc(actual) == enc(baseline)
        rows = [
            r
            for r in cat["originals"]
            if r["role"] in {"event_scenario_method", "event_scenario_plan"}
        ]
        full = {**actual, "originals": actual["originals"] + rows}
        oldfull = {**baseline, "originals": baseline["originals"] + rows}
        assert enc(full) == enc(oldfull)
        res.append(
            {
                "case": label,
                "base_same": True,
                "with_original_event_rows_same": True,
                "base_sha256": hashlib.sha256(enc(actual)).hexdigest(),
                "full_sha256": hashlib.sha256(enc(full)).hexdigest(),
                "full_bytes": len(enc(full)),
            }
        )

receipt = {
    "kind": "controlled_schema_and_upcoming_guard_replay_not_business_acceptance",
    "source_root": str(SOURCE_ROOT),
    "candidate_path": candidate.__file__,
    "candidate_sha256": hashlib.sha256(Path(candidate.__file__).read_bytes()).hexdigest(),
    "fixture_sha256": hashlib.sha256(
        (PACKAGE / "fixtures/native-event-fixture.json").read_bytes()
    ).hexdigest(),
    "cases": res,
    "SQL": 0,
    "HTTP": 0,
    "model": 0,
}
(OUTPUT_ROOT / "event-byte-guard.json").write_text(
    json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
)
(OUTPUT_ROOT / "peer-event-new-catalog.json").write_bytes(enc(full))
(OUTPUT_ROOT / "peer-event-old-catalog.json").write_bytes(enc(oldfull))
print(json.dumps(receipt))
