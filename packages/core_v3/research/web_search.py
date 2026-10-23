"""可插拔的 Bing 公开 RSS 搜索；摘录来源与完整响应保留，不冒充来源全文。"""

import asyncio
import base64
import hashlib
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.research.web_evidence import WebSearchHit


def _unavailable(reason: str, *, status: int | None = None) -> CoreError:
    context: dict[str, object] = {"reason": reason}
    if status is not None:
        context["status"] = status
    return CoreError(ErrorCode.EVIDENCE_INSUFFICIENT, "公开 RSS 搜索暂不可用。", **context)


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"p", "div", "br", "li"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "div", "li"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _plain_text(value: str) -> str:
    parser = _VisibleText()
    parser.feed(unescape(value))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _field(item: ElementTree.Element, name: str) -> str | None:
    node = item.find(name)
    return None if node is None else "".join(node.itertext()).strip()


def _source_url(value: str | None) -> str:
    if value is None or any(character.isspace() for character in value):
        raise _unavailable("invalid_rss_source_url")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("invalid URL")
        _ = parsed.port
    except ValueError:
        raise _unavailable("invalid_rss_source_url") from None
    return value


def _parse(response: httpx.Response, query: str, max_results: int) -> list[WebSearchHit]:
    media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type and media_type not in {"application/rss+xml", "text/xml", "application/xml"}:
        raise _unavailable("response_not_rss")
    raw = response.content
    try:
        root = ElementTree.fromstring(raw)
    except (ElementTree.ParseError, ValueError):
        raise _unavailable("invalid_rss_xml") from None
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise _unavailable("response_not_rss")
    items = channel.findall("item")
    if not items:
        raise _unavailable("empty_rss_feed")
    metadata = {
        "provider": "bing-rss",
        "query": query,
        "response_url": str(response.url),
        "response_sha256": hashlib.sha256(raw).hexdigest(),
        "response_body_b64": base64.b64encode(raw).decode("ascii"),
        "excerpt_kind": "search_snippet",
    }
    hits: list[WebSearchHit] = []
    for item in items:
        description = _field(item, "description")
        if description is None:
            raise _unavailable("missing_rss_description")
        text = _plain_text(description)
        if not text:
            raise _unavailable("empty_rss_description")
        title = _field(item, "title")
        try:
            hits.append(
                WebSearchHit(
                    _source_url(_field(item, "link")),
                    text,
                    None if title is None else _plain_text(title),
                    dict(metadata),
                )
            )
        except (UnicodeError, ValueError):
            raise _unavailable("invalid_rss_text") from None
    return hits[:max_results]


class BingRssWebSearcher:
    """调用方拥有 Client，可注入已录制/回放 transport；无重试、无模型调用。"""

    def __init__(self, client: httpx.Client, max_results: int = 8) -> None:
        if type(max_results) is not int or max_results <= 0:
            raise ValueError("RSS 搜索结果上限必须是正整数。")
        self.client = client
        self.max_results = max_results

    async def search(self, query: str) -> list[WebSearchHit]:
        if not query.strip():
            raise _unavailable("empty_query")
        try:
            response = await asyncio.to_thread(
                self.client.get,
                "https://www.bing.com/search",
                params={"format": "rss", "q": query},
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise _unavailable("rss_transport_failure") from None
        if not response.is_success:
            raise _unavailable("rss_http_failure", status=response.status_code)
        return _parse(response, query, self.max_results)
