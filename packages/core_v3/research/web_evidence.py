"""研究创建前采集搜索材料，以本地完整收取时点归档可逐字引用的 UTF-8 原文。"""

import hashlib
import json
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, cast
from urllib.parse import urlsplit

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.dsh_wire import json_object
from packages.core_v3.research.state_machine import JsonValue


def _insufficient(reason: str) -> CoreError:
    return CoreError(
        ErrorCode.EVIDENCE_INSUFFICIENT, "搜索证据不可用或缺少可追溯原文。", reason=reason
    )


@dataclass(frozen=True)
class WebSearchHit:
    url: str
    text: str
    title: str | None = None
    metadata: dict[str, JsonValue] = field(default_factory=dict[str, JsonValue])

    def __post_init__(self) -> None:
        parsed = urlsplit(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username:
            raise _insufficient("invalid_source_url")
        if (
            not self.text.strip()
            or self.title is not None
            and not isinstance(cast(object, self.title), str)
        ):
            raise _insufficient("missing_source_text")
        try:
            self.text.encode("utf-8")
            json_object(self.metadata)
        except (CoreError, UnicodeError):
            raise _insufficient("invalid_source_metadata") from None


class WebSearcher(Protocol):
    async def search(self, query: str) -> Sequence[WebSearchHit]: ...


class WebEvidenceCollector:
    """调用方必须先 collect 再 create_run；不接收可倒填的决策或发布时间。"""

    def __init__(
        self,
        feature_store: FeatureStore,
        artifacts: ArtifactStore,
        searcher: WebSearcher,
        clock: Callable[[], datetime],
    ) -> None:
        self.feature_store = feature_store
        self.artifacts = artifacts
        self.searcher = searcher
        self.clock = clock

    async def collect(self, symbol: str, query: str) -> list[Feature]:
        if symbol not in {"BTC-USDT-PERP", "ETH-USDT-PERP"} or not query.strip():
            raise _insufficient("invalid_search_request")
        try:
            hits = tuple(await self.searcher.search(query))
        except CoreError:
            raise
        except Exception:
            raise _insufficient("search_unavailable") from None
        received_at = self.clock()
        if received_at.tzinfo is None or received_at.utcoffset() is None:
            raise _insufficient("receipt_clock_not_aware")
        known_at = received_at.astimezone(UTC)
        if not hits:
            raise _insufficient("empty_search")
        prepared = [self._prepare_hit(query, hit) for hit in hits]
        features: list[Feature] = []
        seen: set[str] = set()
        for hit, source_id, metadata in prepared:
            if source_id in seen:
                continue
            seen.add(source_id)
            observation = self.artifacts.put(
                hit.text.encode("utf-8"),
                source_id=source_id,
                source_uri=hit.url,
                known_at=known_at,
                media_type="text/plain; charset=utf-8",
            )
            data: dict[str, JsonValue] = {
                "url": hit.url,
                "query": query,
                "artifact_observation_id": observation.observation_id,
                "search_metadata": metadata,
            }
            if hit.title is not None:
                data["title"] = hit.title
            features.append(Feature("web_search", symbol, known_at, data, source_id))
        self.feature_store.write_features(features)
        return features

    @staticmethod
    def _prepare_hit(query: str, hit: object) -> tuple[WebSearchHit, str, dict[str, JsonValue]]:
        if not isinstance(hit, WebSearchHit):
            raise _insufficient("invalid_search_hit")
        try:
            metadata = deepcopy(json_object(hit.metadata))
        except CoreError:
            raise _insufficient("invalid_source_metadata") from None
        payload = {
            "query": query,
            "url": hit.url,
            "text": hit.text,
            "title": hit.title,
            "metadata": metadata,
        }
        encoded = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        return hit, "web_search:" + hashlib.sha256(encoded).hexdigest(), metadata


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise _insufficient("malformed_tool_result")
    return value


def _int(value: JsonValue) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _insufficient("invalid_tool_sequence")
    return value


def _result_call(data: dict[str, JsonValue]) -> str:
    message = _object(data.get("message"))
    source = _object(message.get("source"))
    call_id = source.get("callId")
    if source.get("kind") != "tool" or not isinstance(call_id, str):
        raise _insufficient("tool_result_unproven")
    return call_id


def _successful_result(data: dict[str, JsonValue], call_id: str) -> None:
    content = _object(data.get("message")).get("content")
    if not isinstance(content, list) or len(content) != 1:
        raise _insufficient("tool_result_unproven")
    block = _object(content[0])
    if (
        block.get("toolCallId") != call_id
        or block.get("type") != "tool-result"
        or block.get("isError") is not False
        or "error" in data
    ):
        raise _insufficient("tool_search_failed")


def _hits_from_meta(
    data: dict[str, JsonValue], call: dict[str, JsonValue], result_seq: int
) -> list[WebSearchHit]:
    meta = _object(data.get("meta"))
    sources = meta.get("sources")
    if not isinstance(sources, list) or not isinstance(meta.get("truncated"), bool):
        raise _insufficient("search_meta_missing")
    hits: list[WebSearchHit] = []
    for item in sources:
        source = _object(item)
        text, url, title = source.get("snippet"), source.get("url"), source.get("title")
        if not isinstance(url, str) or title is not None and not isinstance(title, str):
            raise _insufficient("malformed_search_source")
        if text is None:
            continue
        if not isinstance(text, str) or not text.strip():
            raise _insufficient("missing_source_text")
        hits.append(
            WebSearchHit(
                url,
                text,
                title,
                {
                    "tool_call_id": call["callId"],
                    "tool_call_arguments": call["arguments"],
                    "tool_result_seq": result_seq,
                    "search_meta": deepcopy(meta),
                },
            )
        )
    return hits


def extract_web_hits(
    events: Sequence[dict[str, JsonValue]], *, turn: int, baseline: int = -1
) -> list[WebSearchHit]:
    """只认官方 tool/result.meta.sources，不从模型自述或有损呈现文本造来源。"""
    calls: dict[tuple[int, int, str], tuple[int, dict[str, JsonValue]]] = {}
    results: dict[tuple[int, int, str], str] = {}
    hits: list[WebSearchHit] = []
    for event in events:
        if event.get("type") not in {"tool/call", "tool/result"}:
            continue
        data = _object(event.get("data"))
        seq, event_turn = _int(event.get("seq")), _int(data.get("turn"))
        if event_turn != turn or seq <= baseline:
            continue
        step = _int(data.get("step"))
        if event["type"] == "tool/call":
            if data.get("name") != "web_search":
                continue
            call_id = data.get("callId")
            if not isinstance(call_id, str) or not isinstance(data.get("arguments"), str):
                raise _insufficient("malformed_search_call")
            key = event_turn, step, call_id
            if key in calls:
                raise _insufficient("duplicate_search_call")
            calls[key] = seq, data
        else:
            call_id = _result_call(data)
            matched = calls.get((event_turn, step, call_id))
            if matched is None:
                continue
            _successful_result(data, call_id)
            call_seq, call = matched
            if seq <= call_seq:
                raise _insufficient("search_result_before_call")
            key = event_turn, step, call_id
            canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)
            if key in results:
                if results[key] != canonical:
                    raise _insufficient("conflicting_search_results")
                continue
            results[key] = canonical
            hits.extend(_hits_from_meta(data, call, seq))
    if not hits:
        raise _insufficient("no_faithful_search_sources")
    return hits
