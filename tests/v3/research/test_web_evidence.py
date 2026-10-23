"""合成搜索结果在冻结前预采集，UTC 收取时间与原件严格绑定。"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.feature_store.storage import FeatureStore
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.state_machine import JsonValue
from packages.core_v3.research.web_evidence import (
    WebEvidenceCollector,
    WebSearchHit,
    extract_web_hits,
)

NOW = datetime(2026, 1, 2, 3, tzinfo=UTC)


class Searcher:
    def __init__(self, hits: Sequence[WebSearchHit]) -> None:
        self.hits = hits
        self.received = False
        self.queries: list[str] = []

    async def search(self, query: str) -> Sequence[WebSearchHit]:
        self.queries.append(query)
        self.received = True
        return self.hits


def stores(tmp_path: Path) -> tuple[FeatureStore, ArtifactStore]:
    return FeatureStore(tmp_path / "web.sqlite3"), ArtifactStore(
        tmp_path / "web.sqlite3",
        tmp_path / "originals",
    )


async def test_collection_uses_local_receipt_after_search_and_binds_exact_utf8(
    tmp_path: Path,
) -> None:
    features, artifacts = stores(tmp_path)
    searcher = Searcher(
        [
            WebSearchHit(
                "https://example.test/a",
                "合成原句。",
                "真实标题",
                {"publishedAt": "2001-01-01", "rank": 1},
            )
        ]
    )

    def clock() -> datetime:
        assert searcher.received
        return NOW.astimezone(timezone(timedelta(hours=8)))

    try:
        collected = await WebEvidenceCollector(features, artifacts, searcher, clock).collect(
            "BTC-USDT-PERP",
            "合成查询",
        )
        feature = collected[0]
        assert feature.feature_type == "web_search" and feature.known_at == NOW
        assert feature.known_at.tzinfo is UTC
        assert feature.data["url"] == "https://example.test/a"
        assert feature.data["title"] == "真实标题" and feature.data["query"] == "合成查询"
        assert feature.data["search_metadata"]["publishedAt"] == "2001-01-01"
        observation = artifacts.get_observation(feature.data["artifact_observation_id"])
        assert observation is not None
        assert observation.source_id == feature.source_id
        assert observation.source_uri == feature.data["url"]
        assert observation.known_at == feature.known_at
        assert artifacts.read(observation.content_sha256) == "合成原句。".encode()
        assert (
            features.get_features_as_of("BTC-USDT-PERP", NOW - timedelta(seconds=1), ["web_search"])
            == []
        )
    finally:
        features.close()


async def test_same_bytes_new_receipt_preserves_two_real_observations(tmp_path: Path) -> None:
    features, artifacts = stores(tmp_path)
    searcher = Searcher([WebSearchHit("https://example.test/a", "同一合成原句")])
    clocks = iter([NOW, NOW + timedelta(seconds=1)])
    collector = WebEvidenceCollector(features, artifacts, searcher, lambda: next(clocks))
    try:
        first = (await collector.collect("ETH-USDT-PERP", "合成查询"))[0]
        second = (await collector.collect("ETH-USDT-PERP", "合成查询"))[0]
        assert first.source_id == second.source_id
        assert first.known_at < second.known_at
        assert first.data["artifact_observation_id"] != second.data["artifact_observation_id"]
        assert "title" not in first.data
        assert len(list(artifacts.directory.iterdir())) == 1
    finally:
        features.close()


@pytest.mark.parametrize("mode", ["empty", "failure", "naive_time", "blank_query"])
async def test_unavailable_search_does_not_create_fake_evidence(tmp_path: Path, mode: str) -> None:
    class Failing(Searcher):
        async def search(self, query: str) -> Sequence[WebSearchHit]:
            raise RuntimeError("synthetic unavailable secret=value")

    features, artifacts = stores(tmp_path)
    searcher = (
        Failing([])
        if mode == "failure"
        else Searcher(
            [] if mode == "empty" else [WebSearchHit("https://example.test/a", "合成")],
        )
    )
    clock = (lambda: datetime(2026, 1, 2)) if mode == "naive_time" else (lambda: NOW)
    try:
        with pytest.raises(CoreError) as caught:
            await WebEvidenceCollector(features, artifacts, searcher, clock).collect(
                "BTC-USDT-PERP",
                " " if mode == "blank_query" else "合成查询",
            )
        assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT
        assert "secret=value" not in str(caught.value.as_log_fields())
        assert features.get_features_as_of("BTC-USDT-PERP", NOW, ["web_search"]) == []
        assert list(artifacts.directory.iterdir()) == []
    finally:
        features.close()


def tool_events() -> list[dict[str, JsonValue]]:
    return [
        {
            "type": "tool/call",
            "seq": 1,
            "data": {
                "turn": 2,
                "step": 0,
                "name": "web_search",
                "callId": "search-1",
                "arguments": '{"queries":["actual query"]}',
            },
        },
        {
            "type": "tool/result",
            "seq": 2,
            "data": {
                "turn": 2,
                "step": 0,
                "message": {
                    "source": {"kind": "tool", "callId": "search-1"},
                    "content": [
                        {
                            "type": "tool-result",
                            "toolCallId": "search-1",
                            "isError": False,
                            "content": [{"type": "text", "text": "lossy rendering is not source"}],
                        }
                    ],
                },
                "meta": {
                    "sources": [
                        {
                            "url": "https://example.test/real",
                            "snippet": "真实工具合成原句",
                            "publishedAt": "2001-01-01",
                        }
                    ],
                    "truncated": False,
                },
            },
        },
        {
            "type": "assistant/message",
            "seq": 3,
            "data": {
                "sources": [{"url": "https://example.test/fabricated", "snippet": "不可信模型来源"}]
            },
        },
    ]


def test_extracts_faithful_native_meta_not_assistant_invented_sources() -> None:
    hits = extract_web_hits(tool_events(), turn=2)
    assert len(hits) == 1
    assert hits[0].url == "https://example.test/real"
    assert hits[0].text == "真实工具合成原句" and hits[0].title is None
    assert hits[0].metadata["tool_call_arguments"] == '{"queries":["actual query"]}'
    meta = hits[0].metadata["search_meta"]
    assert isinstance(meta, dict) and meta["truncated"] is False


@pytest.mark.parametrize(
    "mode",
    [
        "assistant_only",
        "orphan",
        "is_error",
        "wrong_turn",
        "wrong_tool",
        "no_snippet",
        "no_meta",
        "blank_text",
    ],
)
def test_missing_failed_or_unpaired_tool_sources_never_succeed(mode: str) -> None:
    events = tool_events()
    call = events[0]["data"]
    result = events[1]["data"]
    assert isinstance(call, dict) and isinstance(result, dict)
    if mode == "assistant_only":
        events = events[2:]
    elif mode == "orphan":
        events = events[1:]
    elif mode == "wrong_tool":
        call["name"] = "web_fetch"
    elif mode == "wrong_turn":
        result["turn"] = 3
    elif mode == "no_meta":
        result.pop("meta")
    else:
        if mode == "is_error":
            result["message"] = {
                "source": {"kind": "tool", "callId": "search-1"},
                "content": [
                    {
                        "type": "tool-result",
                        "toolCallId": "search-1",
                        "isError": True,
                    }
                ],
            }
        else:
            result["meta"] = {
                "sources": [
                    {
                        "url": "https://example.test/a",
                        **({"snippet": " "} if mode == "blank_text" else {}),
                    }
                ],
                "truncated": False,
            }
    with pytest.raises(CoreError) as caught:
        extract_web_hits(events, turn=2)
    assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT


def test_unrelated_failed_tool_does_not_invalidate_real_search_sources() -> None:
    events = tool_events()
    events.insert(
        1,
        {
            "type": "tool/result",
            "seq": 1,
            "data": {
                "turn": 2,
                "step": 0,
                "message": {
                    "source": {"kind": "tool", "callId": "unrelated"},
                    "content": [
                        {
                            "type": "tool-result",
                            "toolCallId": "unrelated",
                            "isError": True,
                        }
                    ],
                },
            },
        },
    )
    assert extract_web_hits(events, turn=2)[0].url == "https://example.test/real"


async def test_duplicate_identical_provider_hit_does_not_fail_immutable_insert(
    tmp_path: Path,
) -> None:
    features, artifacts = stores(tmp_path)
    hit = WebSearchHit("https://example.test/a", "合成重复原文")
    try:
        result = await WebEvidenceCollector(
            features, artifacts, Searcher([hit, hit]), lambda: NOW
        ).collect("BTC-USDT-PERP", "合成查询")
        assert len(result) == 1
        assert len(features.get_features_as_of("BTC-USDT-PERP", NOW, ["web_search"])) == 1
    finally:
        features.close()


@pytest.mark.parametrize("turn,baseline", [(3, -1), (2, 2)])
def test_old_tool_history_cannot_satisfy_current_request(turn: int, baseline: int) -> None:
    with pytest.raises(CoreError) as caught:
        extract_web_hits(tool_events(), turn=turn, baseline=baseline)
    assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT


async def test_safe_domain_error_from_searcher_keeps_original_root_cause(tmp_path: Path) -> None:
    failure = CoreError(ErrorCode.CASSETTE_NOT_FOUND, "未找到录制", reason="missing_recording")

    class MissingRecording(Searcher):
        async def search(self, query: str) -> Sequence[WebSearchHit]:
            raise failure

    features, artifacts = stores(tmp_path)
    try:
        with pytest.raises(CoreError) as caught:
            await WebEvidenceCollector(
                features, artifacts, MissingRecording([]), lambda: NOW
            ).collect("BTC-USDT-PERP", "query")
        assert caught.value is failure
    finally:
        features.close()


@pytest.mark.parametrize("conflicting", [False, True])
def test_one_search_call_result_consumed_once_and_conflict_rejected(conflicting: bool) -> None:
    from copy import deepcopy

    events = tool_events()
    duplicate = deepcopy(events[1])
    duplicate["seq"] = 3
    if conflicting:
        data = duplicate["data"]
        assert isinstance(data, dict)
        data["meta"] = {
            "sources": [{"url": "https://example.test/changed", "snippet": "不同原文"}],
            "truncated": False,
        }
    events.insert(2, duplicate)
    if conflicting:
        with pytest.raises(CoreError):
            extract_web_hits(events, turn=2)
    else:
        assert len(extract_web_hits(events, turn=2)) == 1
