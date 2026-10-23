"""单文件离线报告显示业务，完整快照保持可回查且不执行外部文本。"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.reporting.renderer import render_report, render_snapshot

from ..research.test_review_stage_support import ReviewHarness
from ..research.test_review_stage_support import plan_harness as plan_harness
from ..research.test_review_stage_support import review_harness as review_harness
from .test_renderer_support import Markup, stored_case, with_sources


async def test_business_first_report_keeps_full_snapshot_without_database(
    review_harness: ReviewHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = await stored_case(review_harness, tmp_path)

    def no_database(*args: object, **kwargs: object) -> None:
        pytest.fail("HTML rendering opened a database")

    monkeypatch.setattr("sqlite3.connect", no_database)
    html = render_report(stored)
    detached = render_snapshot(stored.snapshot)
    for document in (html, detached):
        parsed = Markup()
        parsed.feed(document)
        assert json.loads("".join(parsed.snapshot_text)) == stored.snapshot.model_dump(mode="json")
        for text in (
            "BTC",
            "4h",
            "上涨",
            "下跌",
            "区间",
            "观望",
            "多空方案",
            "参考价",
            "关键证据",
            "反证",
            "独立审核",
            "PAPER",
            "未校准",
            "Asia/Shanghai",
            "UTC",
            "资金费",
            "止损",
            "止盈",
            "触发",
            "失效",
            "原始十进制",
        ):
            assert text in document
        assert "123.4500" in document
        assert document.index("观望") < document.index('id="report-snapshot"')
        assert "<style>" in document
        assert parsed.scripts == [{"id": "report-snapshot", "type": "application/json"}]
        assert not {"iframe", "object", "embed", "link"} & set(parsed.tags)
        assert "已发布" not in document[: document.index("<main")]


async def test_model_html_and_close_tags_are_text_and_source_links_are_http_only(
    review_harness: ReviewHarness,
    tmp_path: Path,
) -> None:
    payload = '</pre><script>alert("xss")</script><img src=x onerror=alert(1)>\u2028&\u2029'
    review_harness.backend.response["summary"] = payload
    stored = await stored_case(review_harness, tmp_path)
    snapshot = with_sources(
        stored,
        review_harness,
        (
            "https://example.org/source?q=one&v=two",
            "http://example.org/other",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "//example.org/no-protocol",
            'https://example.org/" onclick=alert(1)',
        ),
    )
    html = render_snapshot(snapshot)
    parsed = Markup()
    parsed.feed(html)
    assert parsed.scripts == [{"id": "report-snapshot", "type": "application/json"}]
    assert "img" not in parsed.tags
    assert all(not key.lower().startswith("on") for key, _ in parsed.attributes)
    assert set(parsed.links) == {
        "https://example.org/source?q=one&v=two",
        "http://example.org/other",
        "https://www.okx.com/en-us/help/trading-fee-rules-faq",
        "https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP",
    }
    assert payload not in html and "&lt;script&gt;" in html
    assert not any(char in "".join(parsed.snapshot_text) for char in "<>&\u2028\u2029")
    assert json.loads("".join(parsed.snapshot_text)) == snapshot.model_dump(mode="json")


@pytest.mark.parametrize("damage", ["snapshot_hash", "nan", "record_sha", "record_length"])
async def test_bad_snapshot_or_record_cannot_render_a_plausible_report(
    review_harness: ReviewHarness,
    tmp_path: Path,
    damage: str,
) -> None:
    stored = await stored_case(review_harness, tmp_path)
    if damage == "snapshot_hash":
        stored = replace(
            stored, snapshot=stored.snapshot.model_copy(update={"body_sha256": "0" * 64})
        )
    elif damage == "nan":
        run = stored.snapshot.body.run
        corrupted = run.model_copy(
            update={"checkpoint": {**run.checkpoint, "unused": float("nan")}}
        )
        stored = replace(
            stored,
            snapshot=stored.snapshot.model_copy(
                update={
                    "body": stored.snapshot.body.model_copy(update={"run": corrupted}),
                }
            ),
        )
    else:
        key, value = ("file_sha256", "0" * 64) if damage == "record_sha" else ("byte_length", 1)
        stored = replace(stored, record=stored.record.model_copy(update={key: value}))
    with pytest.raises(CoreError):
        render_report(stored)
