"""结构合法的候选仍须包含全部所选原件与本轮五个真实成功前缀。"""

import hashlib
from copy import deepcopy
from dataclasses import asdict
from typing import cast

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.reporting.snapshot import build_snapshot
from packages.core_v3.reporting.snapshot_models import (
    ResearchSnapshot,
    SnapshotLogEntry,
    SnapshotSessionLog,
    canonical_bytes,
)
from packages.core_v3.research.publish_inputs import VerifiedPublication, load_publish_inputs
from packages.core_v3.research.session_log import SessionLogStore
from packages.core_v3.research.state_machine import JsonValue, ResearchStage

from .test_model_turn_support import frames
from .test_publish_stage import publish_runner
from .test_publish_stage_support import PublicationHarness
from .test_publish_stage_support import plan_harness as plan_harness
from .test_publish_stage_support import publication_harness as publication_harness
from .test_publish_stage_support import review_harness as review_harness


def damaged_log(
    value: PublicationHarness,
    snapshot: ResearchSnapshot,
    *,
    wrong_prefix: bool,
) -> ResearchSnapshot:
    original = snapshot.body.session_logs[0]
    entries = original.entries[:1]
    if wrong_prefix:
        fake_logs = SessionLogStore(value.directory.parent / "wrong-prefix.db")
        fake_logs.append(
            original.session_id,
            [cast(dict[str, JsonValue], item["event"]) for item in frames("foreign request", 0, 0)],
        )
        entries = tuple(
            SnapshotLogEntry.model_validate({**asdict(item), "event": item.event})
            for item in fake_logs.read(original.session_id)
        )
    replacement = SnapshotSessionLog(
        session_id=original.session_id, availability="available", entries=entries
    )
    body = snapshot.body.model_copy(
        update={"session_logs": (replacement, *snapshot.body.session_logs[1:])}
    )
    return ResearchSnapshot(
        schema_version=1,
        body=body,
        body_sha256=hashlib.sha256(canonical_bytes(body.model_dump(mode="json"))).hexdigest(),
    )


async def complete_draft(value: PublicationHarness) -> tuple[VerifiedPublication, ResearchSnapshot]:
    env = value.review.forecast.env
    run = env.runs.get_run("r1")
    assert run is not None
    verified = await load_publish_inputs(
        run,
        env.features,
        env.artifacts,
        env.cassettes,
        env.executions,
        workspace_path=value.review.workspace,
        session_logs=env.logs,
    )
    parents = verified.inputs.parents
    observed = cast(list[str], parents.inputs.input_manifest["source_observation_ids"])
    base = cast(dict[str, JsonValue], run.checkpoint["base_rate_inputs"])
    cost = cast(dict[str, JsonValue], run.checkpoint["plan_cost_inputs"])
    identities = sorted(
        set(
            [
                *observed,
                cast(str, base["artifact_observation_id"]),
                *[
                    cast(str, cost[key])
                    for key in (
                        "artifact_observation_id",
                        "policy_observation_id",
                        "quote_observation_id",
                    )
                ],
            ]
        )
    )
    sessions = sorted(
        [
            parents.inputs.evidence.session_id,
            *(view.session_id for view in parents.forecast.views),
            verified.review.session_id,
        ]
    )
    snapshot = build_snapshot(
        run,
        env.artifacts,
        identities,
        session_logs=env.logs,
        session_ids=sessions,
    )
    return verified, snapshot


def rehash(snapshot: ResearchSnapshot) -> ResearchSnapshot:
    return ResearchSnapshot(
        schema_version=1,
        body=snapshot.body,
        body_sha256=hashlib.sha256(
            canonical_bytes(snapshot.body.model_dump(mode="json"))
        ).hexdigest(),
    )


@pytest.mark.parametrize("missing", ["artifacts", "logs", "final_event", "real_prefix"])
async def test_existing_same_business_candidate_must_still_be_self_contained(
    publication_harness: PublicationHarness,
    missing: str,
) -> None:
    value = publication_harness
    verified, snapshot = await complete_draft(value)
    if missing in ("artifacts", "logs"):
        snapshot = rehash(
            snapshot.model_copy(
                update={
                    "body": snapshot.body.model_copy(
                        update={
                            "artifacts" if missing == "artifacts" else "session_logs": (),
                        }
                    )
                }
            )
        )
    if missing in ("final_event", "real_prefix"):
        snapshot = damaged_log(value, snapshot, wrong_prefix=missing == "real_prefix")
    stored = value.reports.put(verified.identity, snapshot)
    assert value.reports.get_published(stored.record.report_id) is None
    with pytest.raises(CoreError) as caught:
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert value.reports.get_published(stored.record.report_id) is None


def changed_checkpoint(snapshot: ResearchSnapshot, key: str) -> ResearchSnapshot:
    checkpoint = deepcopy(snapshot.body.run.checkpoint)
    if key == "evidence":
        evidence = cast(dict[str, JsonValue], checkpoint["evidence"])
        cast(dict[str, JsonValue], cast(list[JsonValue], evidence["items"])[0])["claim"] = (
            "forged same-run claim"
        )
    else:
        checkpoint[key] = {"forged_same_identity_material": True}
    changed = snapshot.body.run.model_copy(update={"checkpoint": checkpoint})
    return rehash(
        snapshot.model_copy(update={"body": snapshot.body.model_copy(update={"run": changed})})
    )


@pytest.mark.parametrize("key", ["evidence", "prepared", "model_turn_segments"])
async def test_candidate_snapshot_checkpoint_cannot_diverge_from_verified_current_inputs(
    publication_harness: PublicationHarness,
    key: str,
) -> None:
    value = publication_harness
    verified, snapshot = await complete_draft(value)
    stored = value.reports.put(verified.identity, changed_checkpoint(snapshot, key))
    with pytest.raises(CoreError) as caught:
        await publish_runner(value).run_until("r1", ResearchStage.PUBLISH)
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH
    assert value.reports.get_published(stored.record.report_id) is None
