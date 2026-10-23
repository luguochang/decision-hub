"""全部 HTTP 响应均为明确合成原件，不联系公开行情或搜索服务。"""

from datetime import UTC, datetime, timedelta

import httpx

NOW = datetime(2026, 1, 1, 12, 5, 30, tzinfo=UTC)
SYMBOL = "BTC-USDT-PERP"


def milliseconds(value: datetime) -> str:
    return str((value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1))


def candle(opened: datetime) -> list[str]:
    return [milliseconds(opened), "100.0", "101.0", "99.0", "100.0", "1", "1", "100", "1"]


class PublicBackend:
    def __init__(
        self,
        *,
        failure: str = "",
        empty_minute: bool = False,
        empty_funding: bool = False,
        now: datetime = NOW,
        stale_funding: bool = False,
        stale_minute: bool = False,
    ) -> None:
        self.failure, self.empty_minute, self.empty_funding = failure, empty_minute, empty_funding
        self.now = now
        self.stale_funding, self.stale_minute = stale_funding, stale_minute
        self.requests: list[httpx.Request] = []
        self.closed = 0

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == self.failure:
            raise httpx.ReadTimeout("synthetic-public-timeout", request=request)
        if path.endswith("history-candles"):
            return self.candles(request)
        original = {"instType": "SWAP", "instId": "BTC-USDT-SWAP"}
        if path.endswith("funding-rate-history"):
            funding_rows = [
                {
                    **original,
                    "fundingTime": milliseconds(
                        self.now - timedelta(hours=offset + (48 if self.stale_funding else 0))
                    ),
                    "fundingRate": "0.0001",
                }
                for offset in (1, 9, 17, 25)
            ]
            return httpx.Response(
                200, json={"code": "0", "data": [] if self.empty_funding else funding_rows}
            )
        if path.endswith("open-interest"):
            return httpx.Response(
                200,
                json={
                    "code": "0",
                    "data": [{**original, "ts": milliseconds(self.now), "oi": "1000"}],
                },
            )
        if path.endswith("funding-rate"):
            return httpx.Response(
                200,
                json={
                    "code": "0",
                    "data": [
                        {
                            **original,
                            "fundingTime": milliseconds(self.now + timedelta(hours=1)),
                            "nextFundingTime": milliseconds(self.now + timedelta(hours=9)),
                            "ts": milliseconds(self.now),
                            "fundingRate": "0.0001",
                        }
                    ],
                },
            )
        assert request.url.host == "www.bing.com"
        return httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            text=(
                "<rss><channel><item><link>https://example.test/actual-source</link>"
                "<description>synthetic complete public source excerpt</description>"
                "</item></channel></rss>"
            ),
        )

    def candles(self, request: httpx.Request) -> httpx.Response:
        bar = request.url.params["bar"]
        step = timedelta(hours=1) if bar == "1H" else timedelta(minutes=1)
        current = self.now.replace(second=0, microsecond=0)
        if bar == "1m" and self.stale_minute:
            current -= timedelta(hours=25)
        if bar == "1H":
            current = current.replace(minute=0)
        earliest = self.now.replace(minute=0, second=0, microsecond=0) - timedelta(
            days=365, hours=25
        )
        if bar == "1m":
            earliest = self.now - timedelta(hours=24, minutes=1)
            if self.stale_minute:
                return httpx.Response(200, json={"code": "0", "data": [candle(current - step)]})
        cursor = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
            milliseconds=int(request.url.params["after"])
        )
        opened = min(current - step, cursor - step).replace(second=0, microsecond=0)
        if bar == "1H":
            opened = opened.replace(minute=0)
        rows: list[list[str]] = []
        while opened >= earliest and len(rows) < int(request.url.params["limit"]):
            rows.append(candle(opened))
            opened -= step
        return httpx.Response(
            200, json={"code": "0", "data": [] if self.empty_minute and bar == "1m" else rows}
        )

    def transport(self) -> httpx.BaseTransport:
        backend = self

        class OwnedTransport(httpx.MockTransport):
            def close(self) -> None:
                backend.closed += 1
                super().close()

        return OwnedTransport(self.respond)
