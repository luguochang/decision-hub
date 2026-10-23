"""业务块只格式化冻结数据；所有外部文本按文本输出。"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from html import escape
from urllib.parse import urlsplit

from packages.core_v3.forecast.base_rate_models import Direction
from packages.core_v3.forecast.long_window_models import validate_long_window_binding
from packages.core_v3.forecast.plan_models import SidePlan
from packages.core_v3.reporting.offline_report import OfflineReport
from packages.core_v3.reporting.snapshot_models import canonical_bytes

BEIJING = timezone(timedelta(hours=8), "Asia/Shanghai")
SIDE_LABELS = {"long": "做多候选", "short": "做空候选", "watch": "观望"}
WATCH_LABELS = {
    "neutral_or_tied_direction": "区间概率占优或方向并列",
    "invalid_price_geometry": "止损止盈价距无效",
    "nonpositive_net_target": "所选侧含成本目标情景净值未转正",
}
PROBABILITY_LABELS: tuple[tuple[Direction, str], ...] = (
    ("up", "上涨"),
    ("down", "下跌"),
    ("neutral", "区间"),
)


def text(value: object) -> str:
    return escape(str(value), quote=True)


def time_text(value: datetime, *, utc: bool = False) -> str:
    return text(value.astimezone(UTC if utc else BEIJING).isoformat(timespec="seconds"))


def decimal_display(raw: str, places: int = 2, *, percent: bool = False) -> str:
    with localcontext() as context:
        context.prec = max(50, len(raw) + places + 8)
        value = Decimal(raw) * (100 if percent else 1)
        rounded = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    display = format(rounded, f",.{places}f")
    if value and not rounded:
        display = format(value, "f")
    return text(display + ("%" if percent else ""))


def link(uri: str, label: str | None = None) -> str:
    try:
        parsed = urlsplit(uri)
        valid = (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not any(char.isspace() or ord(char) < 32 or char in "\\<>\"'" for char in uri)
        )
        _ = parsed.port
    except ValueError:
        valid = False
    visible = text(uri if label is None else label)
    return f'<a href="{text(uri)}" rel="noreferrer noopener">{visible}</a>' if valid else visible


def hero(value: OfflineReport) -> str:
    plan = value.plan
    decision = SIDE_LABELS[plan.selected_side]
    if plan.schema_version == 4:
        decision += " · 未激活"
    cards = "".join(
        f'<div class="prob"><span>{label}</span><strong>'
        f"{decimal_display(str(plan.forecast.probabilities[key]), percent=True)}</strong>"
        f"<small>原值 {text(plan.forecast.probabilities[key])}</small></div>"
        for key, label in PROBABILITY_LABELS
    )
    reasons = "".join(f"<li>{text(WATCH_LABELS[reason])}</li>" for reason in plan.watch_reasons)
    release = "".join(f"<li>{text(item)}</li>" for item in plan.release_conditions)
    claims = "".join(
        f"<li>{text(item.claim)}</li>" for item in value.evidence.items if item.role == "key"
    )
    return (
        '<section class="hero"><div class="hero-top"><div>'
        f'<span class="tag">{text(plan.horizon)} 研究</span>'
        '<span class="tag warning">PAPER 理论方案</span>'
        f"<h1>{text(plan.symbol)} 决策报告</h1>"
        f'<p class="decision">{decision}</p>'
        '<p class="muted">研究估计，未校准；终点方向概率不代表触价概率。</p></div><dl>'
        f"<dt>研究时点 · Asia/Shanghai</dt><dd>{time_text(plan.as_of)}</dd>"
        f"<dt>目标时点 · Asia/Shanghai</dt><dd>{time_text(plan.target_end)}</dd>"
        f"<dt>参考价 · USDT</dt><dd>{decimal_display(plan.reference_price)}"
        f" <small>原值 {text(plan.reference_price)}</small></dd></dl></div>"
        f'<div class="probabilities">{cards}</div><h3>核心理由</h3><ul>{claims}</ul>'
        + (
            f'<div class="note"><h3>观望条件</h3><ul>{reasons}</ul><h3>解除条件（须全部满足）</h3>'
            f"<ol>{release}</ol></div>"
            if plan.selected_side == "watch"
            else '<p class="note">仅所选侧为候选，另一侧不激活；实际入场须重新核价与成本。</p>'
        )
        + "</section>"
    )


def long_window(value: OfflineReport) -> str:
    plan = value.plan
    context = validate_long_window_binding(
        plan.forecast.input_manifest,
        run_id=plan.run_id,
        symbol=plan.symbol,
        horizon=plan.horizon,
        as_of=plan.as_of,
        target_end=plan.target_end,
    )
    if context is None:
        return ""
    weekend = "是" if context.crosses_utc_weekend else "否"
    return (
        '<section class="note"><h2>长周期窗口与资料边界</h2>'
        f"<p>目标闭区间触及UTC周末：{weekend}；周末价格影响未知。</p>"
        f"<p>分钟材料 {time_text(context.minute_window_start)} → "
        f"{time_text(context.minute_window_end)}；小时材料 "
        f"{time_text(context.hourly_window_start)} → {time_text(context.hourly_window_end)}。</p>"
        "<p>日历尚未接入，事件重叠未知；流动性未测量，不能据此认定没有事件或零影响。</p>"
        "</section>"
    )


def _trigger(side: SidePlan) -> str:
    trigger, invalid = side.trigger, side.invalidation
    if trigger is None or invalid is None:
        return "<p>触发 / 失效：价格几何无效，未生成可用条件。</p>"
    lower = "≤" if trigger.lower_inclusive else "&lt;"
    upper = "≤" if trigger.upper_inclusive else "&lt;"
    stop = "≤" if invalid.stop_operator == "le" else "≥"
    return (
        f"<p><b>触发：</b>{text(trigger.lower_price)} {lower} 市场价 {upper} "
        f"{text(trigger.upper_price)}；"
        f"{time_text(trigger.valid_from)} ≤ 时点 &lt; {time_text(trigger.expires_at)}</p>"
        f"<p><b>失效：</b>价格 {stop} {text(invalid.stop_price)}；到期未入场取消，已入场退出。</p>"
    )


def _side(side: SidePlan, selected: str) -> str:
    status = "候选（待实际执行校验）" if selected == side.side else "不激活"
    rows = "".join(
        f'<tr><td>{label}</td><td>{decimal_display(raw)}</td><td class="raw">{text(raw)}</td></tr>'
        for label, raw in (
            ("参考入场", side.entry_price),
            ("止损", side.stop_price),
            ("止盈", side.target_price),
        )
    )
    scenarios = ""
    for label, item in (("止损情景", side.stop_scenario), ("止盈情景", side.target_scenario)):
        if item is not None:
            scenarios += (
                f"<tr><td>{label}</td><td>{decimal_display(item.gross_return, 6)}</td>"
                f"<td>{decimal_display(item.taker_cost, 6)}</td>"
                f"<td>{decimal_display(item.signed_funding_estimate, 6)}</td>"
                f"<td>{decimal_display(item.net_return, 6)}</td></tr>"
            )
    return (
        f'<article class="card"><h3>{"多头" if side.side == "long" else "空头"} · {status}</h3>'
        f"<table><thead><tr><th>理论价格</th><th>显示值</th><th>原始十进制</th></tr></thead>"
        f'<tbody>{rows}</tbody></table>{_trigger(side)}<div class="scroll"><table>'
        "<thead><tr><th>每1 USDT入场名义</th><th>毛值</th><th>吃单费用</th>"
        "<th>资金费扣减</th><th>净值</th>"
        f"</tr></thead><tbody>{scenarios}</tbody></table></div>"
        + ("<p>价距无效，情景值不可用。</p>" if not side.geometry_valid else "")
        + "</article>"
    )


def plans(value: OfflineReport) -> str:
    plan = value.plan
    return (
        "<section><h2>多空方案</h2>"
        f"<p>{text(plan.price_status)}</p><p>{text(plan.geometry_label)}</p>"
        f"<p>{text(plan.scenario_clock)}</p><p>{text(plan.sizing_basis)}；净值为情景推导，非实际净收益。</p>"
        f'<div class="grid">{_side(plan.long, plan.selected_side)}'
        f"{_side(plan.short, plan.selected_side)}</div>"
        '<p class="muted">EV、止损与止盈触价概率：未估计。'
        "终点收益分位数不表示首次触达路径。</p></section>"
    )


def costs(value: OfflineReport) -> str:
    plan, policy, quote, funding = (
        value.plan,
        value.plan.costs.policy,
        value.plan.costs.quote,
        value.plan.funding,
    )
    first = (
        "无（持有窗口内没有结算时钟）"
        if funding.first_settlement is None
        else time_text(funding.first_settlement)
    )
    return (
        f'<section><h2>费用与资金费</h2><p class="tag warning">{text(policy.label)}</p>'
        f"<p>入场吃单费率 {text(policy.taker_entry_rate)}，"
        f"退出吃单费率 {text(policy.taker_exit_rate)}；"
        "退出费用按退出名义计算。账户实际费率、滑点、点差、深度影响未测量，未计入情景净值。</p>"
        f"<p>政策事前时点 {time_text(policy.configured_at)} · "
        f"{link(policy.source_uri, '政策说明来源')}</p>"
        f"<p>资金费冻结报价 {text(quote.funding_rate)}；"
        f"实际收取时点 {time_text(quote.known_at)}。</p>"
        f"<p>公布结算时钟 {time_text(quote.funding_time)} → {time_text(quote.next_funding_time)}；"
        f"窗口内 {funding.settlement_count} 次（公布 {funding.published_time_count} / 延伸 "
        f"{funding.projected_time_count}），首次：{first}。</p>"
        f"<p>{text(funding.clock_count_label)}。{text(funding.projection_label)}。</p>"
        f"<p>基率：{plan.forecast.base_rate.matched_count} 个匹配样本；经验频率，未校准。"
        f"三视角最大两两总变差 {text(plan.forecast.disagreement)}，不代表模型可靠度。</p></section>"
    )


def evidence(value: OfflineReport) -> str:
    originals = {item.observation_id: item for item in value.snapshot.body.artifacts}
    groups: list[str] = []
    for role, label in (("key", "关键证据"), ("counter", "反证")):
        rows = ""
        for item in value.evidence.items:
            if item.role == role:
                original = originals[item.artifact_observation_id]
                rows += (
                    f'<article class="evidence-item"><b>{text(item.claim)}</b>'
                    f"<blockquote>{text(item.quote)}</blockquote>"
                    f'<p class="muted wrap">已知时点 {time_text(item.known_at)} · '
                    f"{link(original.source_uri, item.source_id)}</p>"
                    f'<small class="wrap">观察原件 {text(item.artifact_observation_id)}'
                    "</small></article>"
                )
        groups.append(f"<section><h2>{label}</h2>{rows}</section>")
    return "".join(groups)


def review(value: OfflineReport) -> str:
    findings = "".join(
        f"<li>{text(item.severity)}：{text(item.message)}"
        f" <small>{text('、'.join(item.evidence_source_ids))}</small></li>"
        for item in value.review.findings
    )
    return (
        f"<section><h2>独立审核 · 通过</h2><p>{text(value.review.summary)}</p>"
        + (
            f"<ul>{findings}</ul>"
            if findings
            else '<p class="muted">本轮审核未列出待修订问题。</p>'
        )
        + '<p class="muted">审核通过不构成收益保证。</p></section>'
    )


def audit(value: OfflineReport) -> str:
    snapshot, plan = value.snapshot, value.plan
    sources = "".join(
        f'<li class="wrap">{link(item.source_uri)}<br><small>{text(item.source_id)} · '
        f"{time_text(item.known_at, utc=True)} · SHA256 {text(item.content_sha256)}</small></li>"
        for item in snapshot.body.artifacts
    )
    raw = canonical_bytes(plan.model_dump(mode="json")).decode("utf-8")
    return (
        '<details class="audit"><summary>审计原件与原始十进制</summary>'
        f"<p>捕获状态 {text(snapshot.body.run.state.value)} / {text(snapshot.body.run.stage)}；"
        "这是原件捕获状态，HTML文件存在不代表当前系统发布终态或质量合格。</p>"
        f"<p>UTC 研究时点 {time_text(plan.as_of, utc=True)}；"
        f"目标 {time_text(plan.target_end, utc=True)}。</p>"
        f"<p>参考行情原件时点 {time_text(plan.reference_at, utc=True)}；已知于 "
        f"{time_text(plan.reference_known_at, utc=True)} · {text(plan.reference_source_id)}</p>"
        f'<p class="wrap">报告ID {text(value.identity.report_id)}<br>研究ID {text(plan.run_id)}<br>'
        f"快照SHA256 {text(snapshot.body_sha256)}<br>方案版本 {plan.schema_version}；"
        f"{len(snapshot.body.artifacts)} 个来源观察 / "
        f"{len(snapshot.body.session_logs)} 个会话日志。</p>"
        f"<details><summary>完整方案原值（含概率、成本和情景）</summary><pre>{text(raw)}</pre></details>"
        f"<details><summary>来源原件目录</summary><ol>{sources}</ol></details>"
        "<p>完整自包含 JSON 快照保存在本文件的 report-snapshot 数据区，含原件字节与会话日志；"
        "可离线提取并重新核验哈希。哈希用于完整性核对，不是来源真实性签名。</p></details>"
    )
