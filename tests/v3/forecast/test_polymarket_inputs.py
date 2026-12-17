"""时点/政策/原件重建的合成边界；读取绝不能发HTTP。"""

from datetime import datetime, timedelta

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.polymarket_models import AnchorPolicy
from tests.v3.forecast.polymarket_fixtures import AT, book, encoded, market
from tests.v3.forecast.test_polymarket_capture import Laboratory
from tests.v3.forecast.test_polymarket_capture import lab as lab


def test_strict_cutoff_and_explicit_inclusive_age_boundary(lab: Laboratory) -> None:
    receipt = lab.capture()
    with pytest.raises(CoreError):
        lab.store.load_exact(
            receipt.observation_id, as_of=receipt.known_at, policy_observation_id=lab.policy
        )
    assert (
        lab.store.get_as_of(
            "123", as_of=AT + timedelta(seconds=60), policy_observation_id=lab.policy
        ).market.market_id
        == "123"
    )
    with pytest.raises(CoreError):
        lab.store.get_as_of(
            "123",
            as_of=AT + timedelta(seconds=60, microseconds=1),
            policy_observation_id=lab.policy,
        )


@pytest.mark.parametrize("damage", ["future_quote", "quote_skew", "future_metadata"])
def test_quote_source_clocks_and_inter_outcome_skew_are_not_guessed(
    lab: Laboratory, damage: str
) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gamma-api.polymarket.com":
            value = market()
            if damage == "future_metadata":
                value["updatedAt"] = (AT + timedelta(seconds=1)).isoformat()
        else:
            asset = request.url.params["token_id"]
            value = book(asset)
            seconds = (
                1
                if damage == "future_quote"
                else -11
                if damage == "quote_skew" and asset == "444"
                else 0
            )
            value["timestamp"] = str(int((AT + timedelta(seconds=seconds)).timestamp() * 1000))
        return httpx.Response(200, content=encoded(value))

    with pytest.raises(CoreError):
        lab.capture(backend)
    rows = lab.features.get_features_as_of("123", lab.clock(), ["polymarket_anchor"])
    assert rows[-1].data["status"] != "complete"


def test_history_verifies_original_bytes_without_any_client_send(
    lab: Laboratory, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipt = lab.capture()

    def forbidden(*args: object, **kwargs: object) -> httpx.Response:
        raise AssertionError("历史读取不能联网")

    monkeypatch.setattr(httpx.Client, "send", forbidden)
    assert (
        len(
            lab.store.load_exact(
                receipt.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
            ).books
        )
        == 2
    )
    manifest = lab.store.manifest(receipt.observation_id)
    target = lab.artifacts.directory / manifest.sources[-1].content_sha256
    target.write_bytes(b"synthetic corrupt original")
    with pytest.raises(CoreError) as failure:
        lab.store.load_exact(
            receipt.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
        )
    assert failure.value.code is ErrorCode.REPLAY_MISMATCH


def test_policy_has_no_freshness_spread_or_liquidity_defaults(lab: Laboratory) -> None:
    with pytest.raises(ValueError):
        AnchorPolicy.model_validate({"policy_id": "incomplete", "configured_at": AT})
    wrong = lab.store.register_policy(
        AnchorPolicy(
            policy_id="synthetic:another-policy",
            configured_at=AT,
            max_quote_age_seconds=60,
            max_metadata_age_seconds=120,
            max_inter_outcome_skew_seconds=10,
            max_spread="0.001",
            minimum_best_level_size="1",
        )
    )
    with pytest.raises(CoreError):
        from packages.core_v3.forecast.polymarket_client import PolymarketCapture

        PolymarketCapture(
            lab.store, timeout_seconds=1, transport_factory=lambda: httpx.MockTransport(lab.backend)
        ).capture("123", policy_observation_id=wrong)
    receipt = lab.capture()
    with pytest.raises(CoreError):
        lab.store.load_exact(receipt.observation_id, as_of=lab.clock(), policy_observation_id=wrong)


def test_source_id_is_derived_from_the_exact_recording_not_arbitrary_metadata(
    lab: Laboratory,
) -> None:
    receipt = lab.capture()
    manifest = lab.store.manifest(receipt.observation_id)
    source = manifest.sources[1]
    body = lab.artifacts.read(source.content_sha256)
    forged = lab.artifacts.put(
        body,
        source_id="synthetic:foreign-receipt",
        source_uri=source.source_uri,
        known_at=source.received_at,
        media_type=source.media_type,
    )
    changed = source.model_copy(
        update={"observation_id": forged.observation_id, "source_id": forged.source_id}
    )
    altered = lab.store.save(
        "123",
        manifest.cassette_id,
        lab.policy,
        (manifest.sources[0], changed, *manifest.sources[2:]),
        status="complete",
    )
    with pytest.raises(CoreError):
        lab.store.load_exact(
            altered.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
        )


def test_final_known_follows_actual_archive_and_policy_durable_boundary(
    lab: Laboratory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.core_v3.research.artifacts import ArtifactObservation

    policy_row = lab.features.get_features_as_of(
        "synthetic:policy", lab.clock(), ["polymarket_policy"]
    )[0]
    with pytest.raises(CoreError):
        lab.store.policy(lab.policy, as_of=policy_row.known_at)
    original_put = lab.artifacts.put
    delayed = False

    def put_with_delay(
        content: bytes, *, source_id: str, source_uri: str, known_at: datetime, media_type: str
    ) -> ArtifactObservation:
        nonlocal delayed
        result = original_put(
            content,
            source_id=source_id,
            source_uri=source_uri,
            known_at=known_at,
            media_type=media_type,
        )
        if not delayed and source_id.startswith("polymarket:http:"):
            lab.clock.value += timedelta(seconds=1)
            delayed = True
        return result

    monkeypatch.setattr(lab.artifacts, "put", put_with_delay)
    receipt = lab.capture()
    manifest = lab.store.manifest(receipt.observation_id)
    assert manifest.sources[0].archived_at > manifest.sources[0].received_at
    assert receipt.known_at >= manifest.captured_at >= manifest.sources[-1].archived_at
    before_archive = manifest.sources[0].received_at + timedelta(milliseconds=1)
    with pytest.raises(CoreError):
        lab.store.get_as_of("123", as_of=before_archive, policy_observation_id=lab.policy)
