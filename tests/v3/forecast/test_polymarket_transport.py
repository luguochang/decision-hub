"""wire原件必须在解码前留存；失败不能回退旧快照或跟随重定向。"""

import gzip

import httpx
import pytest

from packages.core_v3.errors import CoreError
from tests.v3.forecast.polymarket_fixtures import book, encoded, market
from tests.v3.forecast.test_polymarket_capture import Laboratory
from tests.v3.forecast.test_polymarket_capture import lab as lab


def test_gzip_wire_originals_reconstruct_without_changing_the_source_bytes(lab: Laboratory) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        value = (
            market()
            if request.url.host == "gamma-api.polymarket.com"
            else book(request.url.params["token_id"])
        )
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
            stream=httpx.ByteStream(gzip.compress(encoded(value), mtime=0)),
        )

    receipt = lab.capture(backend)
    manifest = lab.store.manifest(receipt.observation_id)
    original = lab.artifacts.read(manifest.sources[0].content_sha256)
    assert original == gzip.compress(encoded(market()), mtime=0)
    assert (
        len(
            lab.store.load_exact(
                receipt.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
            ).books
        )
        == 2
    )


def test_decode_failure_still_has_a_failed_feature_and_exact_wire_artifact(lab: Laboratory) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
            stream=httpx.ByteStream(b"synthetic invalid gzip"),
        )

    with pytest.raises(httpx.DecodingError):
        lab.capture(backend)
    rows = lab.features.get_features_as_of("123", lab.clock(), ["polymarket_anchor"])
    assert len(rows) == 1 and rows[0].data["status"] == "source_error"
    manifest = lab.store.manifest(rows[0].data["observation_id"])
    assert len(manifest.sources) == 1
    assert lab.artifacts.read(manifest.sources[0].content_sha256) == b"synthetic invalid gzip"


def test_redirect_is_one_get_and_preserves_failure_without_following(lab: Laboratory) -> None:
    calls: list[str] = []

    def backend(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "https://synthetic.invalid/redirect"},
            content=b"synthetic redirect",
        )

    with pytest.raises(CoreError):
        lab.capture(backend)
    assert calls == ["https://gamma-api.polymarket.com/markets/123"]
