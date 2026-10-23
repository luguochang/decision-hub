"""长历史分页后固定单独收取最新分钟窗口；它不是失败后重试。"""

from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx

from apps.worker_v3.public_inputs import PublicInputCollector, require_latest_minute
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.request_queue import RequestStore

from .test_public_inputs_support import SYMBOL, PublicBackend


class LongHistory(PublicBackend):
    now: datetime
    delayed = False

    def respond(self, request: httpx.Request) -> httpx.Response:
        response = super().respond(request)
        if request.url.params.get("bar") == "1m" and not self.delayed:
            self.now += timedelta(seconds=70)
            self.delayed = True
        return response


async def test_predeclared_latest_window_handles_history_crossing_minute_without_model(
    db_path: Path,
) -> None:
    backend = LongHistory()
    request, _ = RequestStore(db_path).enqueue(str(uuid4()), SYMBOL, "4h")
    with FeatureStore(db_path) as features:
        collector = PublicInputCollector(
            features,
            ArtifactStore(db_path, db_path.parent / "artifacts"),
            CassetteStore(db_path, db_path.parent / "cassettes"),
            backend.transport,
            lambda: backend.now,
        )
        await collector(request)
        minute = [item for item in backend.requests if item.url.params.get("bar") == "1m"]
        # 合成来源的历史下界随时钟移动，包含一个真实空尾页，再固定收取最新窗口。
        assert len(minute) == 17
        assert int(minute[-1].url.params["after"]) > int(minute[0].url.params["after"])
        require_latest_minute(features, SYMBOL, backend.now)
