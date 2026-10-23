"""核验后的冻结快照转换为自包含、无可执行脚本的单文件报告。"""

from packages.core_v3.reporting.html_activation import activation
from packages.core_v3.reporting.html_sections import (
    audit,
    costs,
    evidence,
    hero,
    long_window,
    plans,
    review,
    text,
)
from packages.core_v3.reporting.html_styles import STYLE
from packages.core_v3.reporting.offline_report import OfflineReport, verify_report, verify_snapshot
from packages.core_v3.reporting.snapshot_models import ResearchSnapshot, canonical_bytes
from packages.core_v3.reporting.storage import StoredReport


def _snapshot_json(snapshot: ResearchSnapshot) -> str:
    raw = canonical_bytes(snapshot.model_dump(mode="json")).decode("utf-8")
    for character, escaped in (
        ("&", "\\u0026"),
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        raw = raw.replace(character, escaped)
    return raw


def _document(value: OfflineReport) -> str:
    title = text(f"{value.plan.symbol} · {value.plan.horizon} 决策报告")
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{STYLE}</style></head><body>"
        '<header><span class="brand">DECISION HUB</span>'
        '<span class="muted">离线研究报告</span></header>'
        f"<main>{hero(value)}{long_window(value)}{activation(value)}{plans(value)}{costs(value)}"
        f"{evidence(value)}{review(value)}{audit(value)}</main>"
        "<footer>显示采用十进制 HALF_EVEN：价格2位、情景6位、概率百分数2位；"
        "非零小值不舍入为0，原始精度可在审计区查阅。仅理论研究，非可下单报价。</footer>"
        '<script id="report-snapshot" type="application/json">'
        f"{_snapshot_json(value.snapshot)}</script>"
        "</body></html>"
    )


def render_report(stored: StoredReport) -> str:
    return _document(verify_report(stored))


def render_snapshot(snapshot: ResearchSnapshot) -> str:
    return _document(verify_snapshot(snapshot))
