"""登记后的失败、缺件与重复都必须保留，不能回填实际来源资格。"""

from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.evaluation.replay_eval import evaluate_suite
from packages.core_v3.evaluation.replay_models import (
    Origin,
    OriginCatalog,
    Outcome,
    ReplayCase,
    SuiteRegistration,
)
from packages.core_v3.evaluation.replay_registration import (
    implementation_digest,
    load_model,
    write_registration,
)
from packages.core_v3.evaluation.replay_store import file_ref
from tests.v3.evaluation.replay_fixtures import legacy_recording, put


def setup_suite(root: Path):
    recording = legacy_recording(root)
    case = ReplayCase(
        case_id="synthetic-case",
        operation_id="synthetic-run",
        recording=recording,
        expected=Outcome(
            kind="error",
            namespace="legacy_transport",
            code="synthetic_deadline",
            business_error="provider_timeout",
            consumed=3,
        ),
    )
    (root / "case.json").write_text(case.model_dump_json(), encoding="utf-8")
    capture = put(root, "capture.json", {"explicitly_synthetic": True})
    catalog = OriginCatalog(source_capture=capture, origins=())
    (root / "catalog.json").write_text(catalog.model_dump_json(), encoding="utf-8")
    catalog_ref = file_ref(root, root / "catalog.json")
    suite = SuiteRegistration(
        suite_id="synthetic-suite",
        cases=(file_ref(root, root / "case.json"),),
        origin_catalog=catalog_ref,
        implementation_sha256=implementation_digest(),
    )
    registration = write_registration(root, "registration.json", suite)
    return recording, registration, catalog_ref


async def test_synthetic_match_does_not_satisfy_actual_thirty(tmp_path: Path) -> None:
    _, registration, catalog = setup_suite(tmp_path)
    result = await evaluate_suite(
        tmp_path, registration, trusted_catalog_sha256=catalog.sha256, output=tmp_path / "output"
    )
    assert result.matched == result.registered == 1
    assert result.audited_actual_unique_failures == 0 and not result.qualified_thirty_failures
    assert (tmp_path / "output/result.json").is_file() and (
        tmp_path / "output/report.html"
    ).is_file()
    with pytest.raises(FileExistsError):
        await evaluate_suite(
            tmp_path,
            registration,
            trusted_catalog_sha256=catalog.sha256,
            output=tmp_path / "output",
        )


@pytest.mark.parametrize("missing", [True, False])
async def test_missing_or_corrupt_original_stays_in_registered_denominator(
    tmp_path: Path, missing: bool
) -> None:
    recording, registration, catalog = setup_suite(tmp_path)
    path = tmp_path / recording.observations[-1].path
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"corrupt original")
    result = await evaluate_suite(
        tmp_path, registration, trusted_catalog_sha256=catalog.sha256, output=tmp_path / "output"
    )
    assert result.registered == 1 and result.matched == 0
    assert (result.unavailable if missing else result.corrupt) == 1
    assert not result.qualified_thirty_failures


async def test_registration_cannot_choose_its_own_trusted_catalog(tmp_path: Path) -> None:
    _, registration, _ = setup_suite(tmp_path)
    with pytest.raises(CoreError):
        await evaluate_suite(
            tmp_path, registration, trusted_catalog_sha256="0" * 64, output=tmp_path / "output"
        )
    assert not (tmp_path / "output").exists()


async def test_duplicate_registered_operations_remain_failed_in_denominator(tmp_path: Path) -> None:
    _, ref, catalog = setup_suite(tmp_path)
    registration = load_model(tmp_path, ref, SuiteRegistration)
    duplicate = registration.model_copy(update={"cases": registration.cases * 2})
    frozen = write_registration(tmp_path, "duplicate-registration.json", duplicate)
    result = await evaluate_suite(
        tmp_path, frozen, trusted_catalog_sha256=catalog.sha256, output=tmp_path / "output"
    )
    assert result.registered == 2 and result.matched == result.mismatched == 1
    assert result.audited_actual_unique_failures == 0 and not result.qualified_thirty_failures


@pytest.mark.parametrize("fault", ["wrong_provenance", "omitted_observation"])
async def test_independent_catalog_does_not_allow_subsequence_or_trust_upgrade(
    tmp_path: Path, fault: str
) -> None:
    recording, ref, _ = setup_suite(tmp_path)
    registration = load_model(tmp_path, ref, SuiteRegistration)
    old_catalog = load_model(tmp_path, registration.origin_catalog, OriginCatalog)
    origin = Origin(
        operation_id="synthetic-run",
        case_sha256=registration.cases[0].sha256,
        stratum="synthetic-unit-attestation-never-real-evidence",
        recorded_failure=True,
        provenance="native_recording"
        if fault == "wrong_provenance"
        else "request_correlated_unverified",
        recording_originals=recording.observations
        if fault == "wrong_provenance"
        else recording.observations[:-1],
    )
    catalog = old_catalog.model_copy(update={"origins": (origin,)})
    (tmp_path / "changed-catalog.json").write_text(catalog.model_dump_json(), encoding="utf-8")
    catalog_ref = file_ref(tmp_path, tmp_path / "changed-catalog.json")
    frozen = write_registration(
        tmp_path,
        "changed-registration.json",
        registration.model_copy(update={"origin_catalog": catalog_ref}),
    )
    result = await evaluate_suite(
        tmp_path, frozen, trusted_catalog_sha256=catalog_ref.sha256, output=tmp_path / "output"
    )
    assert result.mismatched == 1 and result.audited_actual_unique_failures == 0
