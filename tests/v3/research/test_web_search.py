"""Bing 公开 RSS 搜索用合成 HTTP 与既有 cassette 离线验证，不调用模型。"""

import asyncio
import base64
import hashlib
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import pytest

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.cassette import CassetteStore, RecordingTransport, ReplayTransport
from packages.core_v3.research.web_search import BingRssWebSearcher


def feed(items: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>{items}</channel></rss>'
    ).encode()


def item(
    url: str = "https://example.test/source",
    description: str = "实际合成检索摘录",
    title: str | None = "真实标题",
) -> str:
    return (
        "<item>"
        + (f"<title>{escape(title)}</title>" if title is not None else "")
        + (f"<link>{escape(url)}</link><description>{escape(description)}</description></item>")
    )


async def test_exact_get_and_raw_rss_metadata_with_visible_derived_excerpt() -> None:
    raw = feed(
        item(description="真实 <b>检索</b> 摘录 &amp; 数字 3.2%。<script>不可引用脚本</script>")
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET"
        assert request.url.host == "www.bing.com" and request.url.path == "/search"
        assert dict(request.url.params) == {"format": "rss", "q": "合成查询"}
        return httpx.Response(200, content=raw, headers={"content-type": "text/xml; charset=utf-8"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hits = await BingRssWebSearcher(client).search("合成查询")
        assert not client.is_closed
    assert len(seen) == 1 and len(hits) == 1
    hit = hits[0]
    assert hit.url == "https://example.test/source" and hit.title == "真实标题"
    assert hit.text == "真实 检索 摘录 & 数字 3.2%。"
    assert hit.metadata["provider"] == "bing-rss"
    assert hit.metadata["query"] == "合成查询"
    assert hit.metadata["excerpt_kind"] == "search_snippet"
    assert hit.metadata["response_sha256"] == hashlib.sha256(raw).hexdigest()
    assert hit.metadata["response_body_b64"] == base64.b64encode(raw).decode("ascii")
    assert "format=rss" in str(hit.metadata["response_url"])


async def test_result_limit_and_absent_title_are_honest() -> None:
    raw = feed("".join(item(f"https://example.test/{i}", title=None) for i in range(10)))
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=raw))
    ) as client:
        hits = await BingRssWebSearcher(client).search("query")
    assert len(hits) == 8 and all(hit.title is None for hit in hits)


@pytest.mark.parametrize("status", [301, 403, 429, 500])
async def test_http_failure_is_explicit_without_retry_or_redirect(status: int) -> None:
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            status, content=b"secret=must-not-leak", headers={"location": "https://example.test"}
        )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        with pytest.raises(CoreError) as caught:
            await BingRssWebSearcher(client).search("query")
    assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT
    assert caught.value.context["status"] == status
    assert "secret=" not in str(caught.value.as_log_fields())
    assert attempts == 1


@pytest.mark.parametrize(
    "body",
    [
        b"<html><body>challenge</body></html>",
        b"not XML",
        b"<rss><channel></channel></rss>",
        b"<rss><wrong/></rss>",
        b"<feed><entry/></feed>",
        feed("<item><link>https://example.test</link></item>"),
        feed("<item><description>actual snippet</description></item>"),
        feed(item(url="javascript:alert(1)")),
        feed(item(description=" ")),
        feed(item(url="https://username:secret@example.test")),
        feed(item(url="https://")),
    ],
)
async def test_challenge_empty_or_incomplete_feed_cannot_be_success(body: bytes) -> None:
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    ) as client:
        with pytest.raises(CoreError) as caught:
            await BingRssWebSearcher(client).search("query")
    assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT
    assert "username:secret" not in str(caught.value.as_log_fields())


async def test_transport_error_has_no_retry_and_no_sensitive_details() -> None:
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("secret=must-not-leak")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CoreError) as caught:
            await BingRssWebSearcher(client).search("query")
    assert caught.value.code == ErrorCode.EVIDENCE_INSUFFICIENT and attempts == 1
    assert "secret=" not in str(caught.value.as_log_fields())


async def test_empty_query_is_rejected_before_network() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call network")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CoreError):
            await BingRssWebSearcher(client).search(" ")


async def test_existing_http_cassette_replays_exact_hits_after_client_is_closed(
    tmp_path: Path,
) -> None:
    raw = feed(item())
    store = CassetteStore(tmp_path / "cassette.sqlite3", tmp_path / "originals")
    recording = RecordingTransport(
        store,
        "synthetic:rss",
        httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=raw, headers={"content-type": "application/rss+xml"}
            )
        ),
    )
    with httpx.Client(transport=recording) as client:
        expected = await BingRssWebSearcher(client).search("synthetic query")
    reopened = CassetteStore(store.db_path, store.directory)
    with httpx.Client(transport=ReplayTransport(reopened, "synthetic:rss")) as replay:
        assert await BingRssWebSearcher(replay).search("synthetic query") == expected


async def test_sync_request_runs_outside_event_loop() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        return httpx.Response(200, content=feed(item()))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert len(await BingRssWebSearcher(client).search("query")) == 1
