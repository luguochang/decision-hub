"""独立评审的两个原失败入口；合成损坏必须保留在登记分母。"""

import base64
from pathlib import Path

import pytest

from packages.core_v3.evaluation.replay_eval import evaluate_suite
from packages.core_v3.evaluation.replay_models import (
    ExchangePin,
    HttpRecording,
    OriginalRef,
    OriginCatalog,
    Outcome,
    ReplayCase,
    SuiteRegistration,
)
from packages.core_v3.evaluation.replay_registration import (
    implementation_digest,
    write_registration,
)
from packages.core_v3.evaluation.replay_store import file_ref
from packages.core_v3.research.cassette_storage import CassetteStore, RequestData, ResponseData


def _corrupt_case(root: Path, fault: str) -> ReplayCase:
    store = CassetteStore(root / "recording.db", root / "originals")
    request = RequestData(
        method="GET",
        headers=(),
        body_b64="",
        url="http://synthetic.invalid:not-a-port/"
        if fault == "invalid_url"
        else "https://synthetic.invalid/compressed",
    )
    store.append(
        "synthetic-operation",
        request,
        response=ResponseData(
            status=200,
            headers=(("content-encoding", "gzip"),) if fault == "bad_gzip" else (),
            body_b64=base64.b64encode(b"this is not a gzip stream").decode("ascii"),
        ),
    )
    original = next(store.directory.glob("*.json"))
    recording = HttpRecording(
        adapter="http",
        database=file_ref(root, store.db_path),
        directory="originals",
        cassette_id="synthetic-operation",
        exchanges=(ExchangePin(sequence=0, original=file_ref(root, original), request=request),),
    )
    return ReplayCase(
        case_id="synthetic-corrupt-http",
        operation_id="synthetic-operation",
        recording=recording,
        expected=Outcome(kind="success", namespace="none", code="success", consumed=1),
    )


def _registered(root: Path, case: ReplayCase) -> tuple[OriginalRef, str]:
    (root / "case.json").write_text(case.model_dump_json(), encoding="utf-8")
    (root / "capture.json").write_text('{"explicitly_synthetic":true}', encoding="utf-8")
    catalog = OriginCatalog(source_capture=file_ref(root, root / "capture.json"), origins=())
    (root / "catalog.json").write_text(catalog.model_dump_json(), encoding="utf-8")
    catalog_ref = file_ref(root, root / "catalog.json")
    registration = SuiteRegistration(
        suite_id="synthetic-corrupt-http",
        cases=(file_ref(root, root / "case.json"),),
        origin_catalog=catalog_ref,
        implementation_sha256=implementation_digest(),
    )
    return write_registration(root, "registration.json", registration), catalog_ref.sha256


@pytest.mark.parametrize("fault", ["bad_gzip", "invalid_url"])
async def test_corrupt_http_keeps_case_and_denominator(tmp_path: Path, fault: str) -> None:
    registration, trusted = _registered(tmp_path, _corrupt_case(tmp_path, fault))
    result = await evaluate_suite(
        tmp_path, registration, trusted_catalog_sha256=trusted, output=tmp_path / "output"
    )
    assert result.registered == 1 and result.corrupt == 1 and result.matched == 0
    assert not result.qualified_thirty_failures
