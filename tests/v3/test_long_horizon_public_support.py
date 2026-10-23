"""两年小时原件与72h资金历史均为合成HTTP响应，无网络或模型。"""

from datetime import UTC, datetime, timedelta

import httpx

from .test_public_inputs_support import PublicBackend, candle, milliseconds


class TwoYearPublicBackend(PublicBackend):
    def respond(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("funding-rate-history"):
            return super().respond(request)
        self.requests.append(request)
        rows = [
            {
                "instType": "SWAP",
                "instId": "BTC-USDT-SWAP",
                "fundingRate": "0.0001",
                "fundingTime": milliseconds(self.now - timedelta(hours=offset)),
            }
            for offset in range(1, 74, 8)
        ]
        return httpx.Response(200, json={"code": "0", "data": rows})

    def candles(self, request: httpx.Request) -> httpx.Response:
        if request.url.params["bar"] != "1H":
            return super().candles(request)
        current = self.now.replace(minute=0, second=0, microsecond=0)
        earliest = current - timedelta(days=730, hours=25)
        cursor = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
            milliseconds=int(request.url.params["after"])
        )
        opened = min(current, cursor).replace(minute=0, second=0, microsecond=0) - timedelta(
            hours=1
        )
        rows: list[list[str]] = []
        while opened >= earliest and len(rows) < int(request.url.params["limit"]):
            rows.append(candle(opened))
            opened -= timedelta(hours=1)
        return httpx.Response(200, json={"code": "0", "data": rows})
