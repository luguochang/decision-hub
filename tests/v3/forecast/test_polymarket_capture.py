"""真实临时Store，HTTP/市场/时钟明确合成，不称实际锚点。"""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.forecast.polymarket_client import PolymarketCapture
from packages.core_v3.forecast.polymarket_models import AnchorPolicy
from packages.core_v3.forecast.polymarket_store import CaptureReceipt, PolymarketStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore, ReplayTransport
from tests.v3.forecast.polymarket_fixtures import AT, book, encoded, market


class Clock:
    def __init__(self) -> None:
        self.value = AT

    def __call__(self) -> datetime:
        self.value += timedelta(milliseconds=1)
        return self.value


class Laboratory:
    def __init__(self, root: Path) -> None:
        self.clock = Clock()
        self.db = root / "source.db"
        self.features = FeatureStore(self.db)
        self.artifacts = ArtifactStore(self.db, root / "artifacts")
        self.cassettes = CassetteStore(self.db, root / "cassettes")
        self.store = PolymarketStore(
            self.features, self.artifacts, self.cassettes, clock=self.clock
        )
        self.policy = self.store.register_policy(
            AnchorPolicy(
                policy_id="synthetic:policy",
                configured_at=AT,
                max_quote_age_seconds=60,
                max_metadata_age_seconds=120,
                max_inter_outcome_skew_seconds=10,
                max_spread="0.1",
                minimum_best_level_size="1",
            )
        )
        self.calls: list[str] = []

    def backend(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        if request.url.host == "gamma-api.polymarket.com":
            return httpx.Response(200, content=encoded(market()))
        return httpx.Response(200, content=encoded(book(request.url.params["token_id"])))

    def capture(
        self, backend: Callable[[httpx.Request], httpx.Response] | None = None
    ) -> CaptureReceipt:
        return PolymarketCapture(
            self.store,
            transport_factory=lambda: httpx.MockTransport(
                self.backend if backend is None else backend
            ),
            timeout_seconds=1,
        ).capture("123", policy_observation_id=self.policy)


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Laboratory]:
    value = Laboratory(tmp_path)
    yield value
    value.features.close()


def test_capture_archives_all_originals_and_reopens_exact_without_network(lab: Laboratory) -> None:
    receipt = lab.capture()
    assert len(lab.calls) == 3
    result = lab.store.load_exact(
        receipt.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
    )
    assert result.market.version == "v2" and len(result.books) == 2
    assert tuple(b.asset_id for b in result.books) == ("333", "444")
    assert (
        result.status == "informational"
        and result.signal is False
        and result.execution_authorized is False
    )
    assert (
        result.clock_basis == "local_system_utc_unverified"
        and result.comparison_status == "unbound"
    )
    reopened = PolymarketStore(
        lab.features,
        ArtifactStore(lab.db, lab.artifacts.directory),
        CassetteStore(lab.db, lab.cassettes.directory),
        clock=lab.clock,
    )
    assert (
        reopened.load_exact(
            receipt.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
        ).market
        == result.market
    )
    transport = ReplayTransport(lab.cassettes, receipt.cassette_id)
    with httpx.Client(transport=transport, trust_env=False) as client:
        for url in lab.calls:
            assert client.get(url).status_code == 200
    assert transport.sequence == 3


def test_invalid_body_is_recorded_before_interpretation_and_no_old_success_fallback(
    lab: Laboratory,
) -> None:
    good = lab.capture()

    def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'{"version":"missing"}')

    with pytest.raises(CoreError):
        lab.capture(invalid)
    with pytest.raises(CoreError):
        lab.store.get_as_of("123", as_of=lab.clock(), policy_observation_id=lab.policy)
    old = lab.store.load_exact(
        good.observation_id, as_of=lab.clock(), policy_observation_id=lab.policy
    )
    assert len(old.books) == 2
    rows = lab.features.get_features_as_of("123", lab.clock(), ["polymarket_anchor"])
    assert len(rows) == 2 and rows[-1].data["status"] == "invalid"
    failed = lab.store.manifest(rows[-1].data["observation_id"])
    assert len(failed.sources) == 1
    original = lab.artifacts.get_observation(failed.sources[0].observation_id)
    assert (
        original is not None
        and lab.artifacts.read(original.content_sha256) == b'{"version":"missing"}'
    )


def test_second_book_failure_preserves_metadata_first_book_and_error_cassette(
    lab: Laboratory,
) -> None:
    def partial(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("token_id") == "444":
            raise httpx.ConnectTimeout("synthetic network failure", request=request)
        return lab.backend(request)

    with pytest.raises(httpx.ConnectTimeout):
        lab.capture(partial)
    rows = lab.features.get_features_as_of("123", lab.clock(), ["polymarket_anchor"])
    failed = lab.store.manifest(rows[0].data["observation_id"])
    assert failed.status == "source_error" and len(failed.sources) == 2
    assert lab.cassettes.load(failed.cassette_id, 2).error is not None
    assert len(lab.calls) == 2
