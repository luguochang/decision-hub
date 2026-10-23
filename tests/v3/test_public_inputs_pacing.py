"""公开接口间隔用单调合成时钟验证，测试不会真实 sleep 或网络调用。"""

import httpx
import pytest

from apps.worker_v3.public_inputs import PacedPublicTransport


def test_default_public_transport_starts_at_least_point_eleven_seconds_apart() -> None:
    now = 10.0
    sleeps: list[float] = []
    starts: list[float] = []

    def sleep(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    def respond(request: httpx.Request) -> httpx.Response:
        starts.append(now)
        return httpx.Response(200, json={"synthetic": True})

    with httpx.Client(
        transport=PacedPublicTransport(httpx.MockTransport(respond), clock=lambda: now, sleep=sleep)
    ) as client:
        client.get("https://example.test/synthetic")
        now += 0.01
        client.get("https://example.test/synthetic")
        now += 0.2
        client.get("https://example.test/synthetic")
    assert len(sleeps) == 1 and abs(sleeps[0] - 0.1) < 1e-12
    assert abs(starts[1] - starts[0] - 0.11) < 1e-12
    assert abs(starts[2] - starts[1] - 0.2) < 1e-12


def test_pacing_does_not_retry_failures_and_closes_owned_transport() -> None:
    attempts: list[str] = []
    closed: list[bool] = []

    def respond(request: httpx.Request) -> httpx.Response:
        attempts.append(str(request.url))
        raise httpx.ReadTimeout("synthetic-only", request=request)

    class Owned(httpx.MockTransport):
        def close(self) -> None:
            closed.append(True)
            super().close()

    with httpx.Client(transport=PacedPublicTransport(Owned(respond))) as client:
        with pytest.raises(httpx.ReadTimeout):
            client.get("https://example.test/synthetic")
    assert attempts == ["https://example.test/synthetic"]
    assert closed == [True]
