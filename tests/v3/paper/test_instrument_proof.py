"""来源核验读取完整原件；复制模型、修改URI或同ID旧数据不能替代证明。"""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.instrument import base_quantity, verify_instrument_observation
from packages.core_v3.research.artifacts import ArtifactStore

from .test_execution_support import capture


def test_full_actual_response_and_receipt_are_bound_without_backdating(tmp_path: Path) -> None:
    body, known, uri, source = capture()
    artifacts = ArtifactStore(tmp_path / "proof.db", tmp_path / "raw")
    original = artifacts.put(
        body, source_id=source, source_uri=uri, known_at=known, media_type="application/json"
    )
    result = verify_instrument_observation(
        artifacts, observation_id=original.observation_id, symbol="BTC-USDT-PERP", as_of=known
    )
    assert (
        result.instrument.known_at == known
        and result.response_sha256 == hashlib.sha256(body).hexdigest()
    )
    assert result.source_id == source and result.row_index == 0
    assert base_quantity(result.instrument, "0.01") == "0.0001"
    with pytest.raises(CoreError):
        verify_instrument_observation(
            artifacts,
            observation_id=original.observation_id,
            symbol="BTC-USDT-PERP",
            as_of=known - timedelta(microseconds=1),
        )
    damaged = result.instrument.model_copy(update={"raw": {**result.instrument.raw, "ctMult": "2"}})
    with pytest.raises(ValueError):
        base_quantity(damaged, "1")


@pytest.mark.parametrize(
    "damage", ["query", "host", "media", "duplicate_row", "wrong_row", "code", "duplicate_json"]
)
def test_reconstructed_or_foreign_metadata_is_rejected(tmp_path: Path, damage: str) -> None:
    body, known, uri, source = capture()
    media = "application/json"
    payload = json.loads(body)
    if damage == "query":
        uri = uri.replace("BTC-USDT-SWAP", "ETH-USDT-SWAP")
    elif damage == "host":
        uri = uri.replace("www.okx.com", "example.test")
    elif damage == "media":
        media = "text/plain"
    elif damage == "duplicate_row":
        payload["data"].append(payload["data"][0])
        body = json.dumps(payload).encode()
    elif damage == "wrong_row":
        payload["data"][0]["instId"] = "ETH-USDT-SWAP"
        body = json.dumps(payload).encode()
    elif damage == "code":
        payload["code"] = "500"
        body = json.dumps(payload).encode()
    else:
        body = b'{"code":"500","code":"0","data":[]} '
    artifacts = ArtifactStore(tmp_path / "proof.db", tmp_path / "raw")
    original = artifacts.put(
        body, source_id=source, source_uri=uri, known_at=known, media_type=media
    )
    with pytest.raises(CoreError) as caught:
        verify_instrument_observation(
            artifacts, observation_id=original.observation_id, symbol="BTC-USDT-PERP", as_of=known
        )
    assert caught.value.code is ErrorCode.REPLAY_MISMATCH


def test_missing_original_is_not_repaired_or_replaced(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "proof.db", tmp_path / "raw")
    with pytest.raises(CoreError) as caught:
        verify_instrument_observation(
            artifacts, observation_id="0" * 64, symbol="BTC-USDT-PERP", as_of=capture()[1]
        )
    assert caught.value.code is ErrorCode.FEATURE_NOT_FOUND and not tuple(
        artifacts.directory.iterdir()
    )
