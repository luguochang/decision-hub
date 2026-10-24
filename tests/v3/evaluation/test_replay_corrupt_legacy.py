"""合法JSON中的非法历史字段类型应留作损坏记录，不中断整批。"""

import json
from pathlib import Path

from packages.core_v3.evaluation.replay_eval import evaluate_suite
from packages.core_v3.evaluation.replay_models import ReplayCase, SuiteRegistration
from packages.core_v3.evaluation.replay_registration import load_model, write_registration
from packages.core_v3.evaluation.replay_store import file_ref
from tests.v3.evaluation.test_replay_suite import setup_suite


async def test_invalid_legacy_state_type_stays_in_registered_denominator(tmp_path: Path) -> None:
    recording, registration_ref, catalog = setup_suite(tmp_path)
    path = tmp_path / recording.link.path
    body = json.loads(path.read_bytes())
    body["state"] = ["failed"]
    path.write_text(json.dumps(body), encoding="utf-8")
    recording = recording.model_copy(update={"link": file_ref(tmp_path, path)})
    registration = load_model(tmp_path, registration_ref, SuiteRegistration)
    case = load_model(tmp_path, registration.cases[0], ReplayCase)
    (tmp_path / "corrupt-case.json").write_text(
        case.model_copy(update={"recording": recording}).model_dump_json(), encoding="utf-8"
    )
    frozen = write_registration(
        tmp_path,
        "corrupt-registration.json",
        registration.model_copy(
            update={"cases": (file_ref(tmp_path, tmp_path / "corrupt-case.json"),)}
        ),
    )
    result = await evaluate_suite(
        tmp_path, frozen, trusted_catalog_sha256=catalog.sha256, output=tmp_path / "output"
    )
    assert result.registered == 1 and result.corrupt == 1 and result.matched == 0
