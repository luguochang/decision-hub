"""仅反查已冻结原件，不联网、不补建缺失行情或政策。"""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

from pydantic import TypeAdapter

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.execution_models import PaperBar
from packages.core_v3.paper.execution_policy import PaperExecutionPolicy
from packages.core_v3.paper.models import Symbol, canonical_bytes, utc
from packages.core_v3.research.artifacts import ArtifactObservation, ArtifactStore
from packages.core_v3.research.state_machine import JsonValue


def _original(
    artifacts: ArtifactStore, observation_id: str, as_of: datetime
) -> tuple[ArtifactObservation, bytes]:
    original = artifacts.get_observation(observation_id)
    if original is None:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND, "PAPER 原件不存在。", reason="paper_original_missing"
        )
    if original.known_at > utc(as_of) or original.media_type != "application/json":
        raise CoreError(ErrorCode.REPLAY_MISMATCH, "PAPER 原件时点或媒体类型错误。")
    return original, artifacts.read(original.content_sha256)


def verify_policy(
    artifacts: ArtifactStore, observation_id: str, *, as_of: datetime
) -> PaperExecutionPolicy:
    original, raw = _original(artifacts, observation_id, as_of)
    policy = PaperExecutionPolicy.model_validate_json(raw)
    if (
        canonical_bytes(policy.model_dump(mode="json")) != raw
        or original.source_uri != "paper-policy://execution/" + policy.policy_id
        or original.source_id != "paper-execution-policy:" + policy.sha256
        or original.known_at != policy.configured_at
    ):
        raise CoreError(ErrorCode.REPLAY_MISMATCH, "PAPER 执行政策与原件身份不一致。")
    return policy


def _unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("行情原件含重复JSON字段。")
        result[key] = value
    return result


def verify_bar(
    artifacts: ArtifactStore,
    observation_id: str,
    *,
    symbol: Symbol,
    as_of: datetime,
    open_at: datetime | None = None,
) -> PaperBar:
    original, body = _original(artifacts, observation_id, as_of)
    try:
        uri = urlsplit(original.source_uri)
        pairs = parse_qsl(uri.query, keep_blank_values=True)
        query = dict(pairs)
        if (
            uri.scheme != "https"
            or uri.netloc != "www.okx.com"
            or uri.fragment
            or uri.path not in {"/api/v5/market/history-candles", "/api/v5/market/candles"}
            or len(pairs) != len(query)
            or query.get("bar") != "1m"
            or query.get("instId") != symbol.replace("PERP", "SWAP")
        ):
            raise ValueError("行情请求身份与合约不匹配。")
        json.loads(body, object_pairs_hook=_unique)
        response = TypeAdapter(dict[str, JsonValue]).validate_json(body, strict=True)
        rows = TypeAdapter(list[list[str]]).validate_python(response.get("data"), strict=True)
        if response.get("code") != "0" or any(len(row) != 9 for row in rows):
            raise ValueError("行情响应缺少成功原始九字段。")
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        parsed = [
            PaperBar(
                symbol=symbol,
                open_at=epoch + timedelta(milliseconds=int(row[0])),
                known_at=original.known_at,
                source_id=original.source_id,
                artifact_observation_id=observation_id,
                raw=tuple(row),
            )
            for row in rows
            if row[8] == "1"
        ]
        matched = [bar for bar in parsed if open_at is None or bar.open_at == utc(open_at)]
        if not matched:
            raise ValueError("没有对应实际完整分钟。")
        latest = max(bar.open_at for bar in matched)
        winners = {
            canonical_bytes(bar.model_dump(mode="json")): bar
            for bar in matched
            if bar.open_at == latest
        }
        if len(winners) != 1:
            raise ValueError("同分钟原件冲突。")
        return next(iter(winners.values()))
    except (ValueError, TypeError, OverflowError) as error:
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "PAPER 行情原件无法核验。",
            reason="paper_bar_original_invalid",
        ) from error
