"""All six windows, both symbols, every five minutes; reconstruction is not deployment."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from packages.kernel.decision_hub_kernel.application.positioning_features import iter_features
from packages.kernel.decision_hub_kernel.ports.positioning_risk import PositioningRiskConditionV1

from .replay_history import Archive, sha
from .replay_policy import (
    RULES,
    STATES,
    Episode,
    alert_message,
    annotate,
    candidate_truth,
    evaluate_tick,
    outcome,
    probabilities,
)
from .replay_windows import SYMBOLS, select_windows


def ticks(start: datetime, end: datetime):
    while start < end:
        yield start
        start += timedelta(minutes=5)


def feature_stream(archive: Archive, symbol: str, start: datetime, end: datetime):
    return iter_features(archive.features(symbol, start, end), ticks(start, end))


def _events(row: dict[str, Any], features: Any, episodes: dict[str, Episode], *, candidate: bool):
    events = []
    now, symbol = features.as_of, row["symbol"]
    for name in STATES if candidate else RULES:
        rule = PositioningRiskConditionV1(scope_id="positioning:" + symbol, rule_id=name)  # type: ignore[arg-type]
        truth, reason = (
            candidate_truth(rule, row)
            if candidate
            else (row["rules"][name]["truth"], row["rules"][name]["reason"])
        )
        opposite = {
            "crowding.long.high": "crowding.short.high",
            "crowding.short.high": "crowding.long.high",
        }.get(name)
        reversal = opposite is not None and episodes[opposite].active
        if episodes[name].step(rule, truth, now, now, reversal=reversal, reason=reason):
            if reversal and opposite is not None:
                episodes[opposite].active = False
            events.append(
                {
                    "rule_id": name,
                    "as_of": now.isoformat(),
                    "authorized": not candidate,
                    "probabilities": row["probabilities"],
                    "state": row["state"],
                    "crowding": row["crowding"],
                    "input_sha256": row["input_sha256"],
                    "message": alert_message(symbol, name, features)
                    if not candidate
                    else "未授权候选诊断；不构成有效告警或开仓/保护建议。",
                }
            )
    return events


def replay_asset(
    symbol: str,
    features: Any,
    minutes: dict[datetime, float],
    hours: dict[datetime, float],
    paths: dict[datetime, tuple[float, ...]],
):
    rows, alerts, candidates = [], [], []
    episodes = {name: Episode() for name in RULES}
    candidate_episodes = {name: Episode() for name in RULES}
    for f in features:
        base, theta = probabilities(minutes, hours, f.as_of)
        row = evaluate_tick(symbol, f, base, theta)
        alerts.extend(_events(row, f, episodes, candidate=False))
        candidates.extend(_events(row, f, candidate_episodes, candidate=True))
        rows.append(row)
    # No forward path annotation participates in the preceding decision loop.
    annotate(alerts, paths)
    annotate(candidates, paths)
    return {
        "symbol": symbol,
        "ticks": rows,
        "actual_events": alerts,
        "candidate_events": candidates,
        "summary": summarize(rows, alerts, candidates, paths),
    }


def summarize(
    rows: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    paths: dict[datetime, tuple[float, ...]],
):
    market = [e for e in alerts if e["rule_id"] != "data.stale"]
    data = [e for e in alerts if e["rule_id"] == "data.stale"]
    big_move, unknown_paths = None, 0
    for row in rows:
        label = outcome(paths, datetime.fromisoformat(row["as_of"]))
        unknown_paths += label is None
        if label and any(label.values()) and big_move is None:
            big_move = row["as_of"]
    first = market[0]["as_of"] if market else None
    lead = (
        (datetime.fromisoformat(big_move) - datetime.fromisoformat(first)).total_seconds() / 60
        if (big_move and first)
        else None
    )
    return {
        "tick_count": len(rows),
        "actual_alert_count": len(alerts),
        "actual_market_alert_count": len(market),
        "actual_data_alert_count": len(data),
        "first_market_alert": first,
        "first_data_alert": data[0]["as_of"] if data else None,
        "first_forward4h_3pct_move_start": big_move,
        "market_lead_minutes": lead,
        "market_false_positive_count": sum(e["false_positive"] is True for e in market),
        "data_alarm_financial_false_positives": None,
        "candidate_count": len(candidates),
        "candidate_false_positive_count": sum(e["false_positive"] is True for e in candidates),
        "candidate_unscorable_count": sum(e["false_positive"] is None for e in candidates),
        "unknown_forward_path_ticks": unknown_paths,
        "unknown_probability_ticks": sum(r["probabilities"] is None for r in rows),
        "missing_feature_ticks": dict(Counter(k for row in rows for k in row["feature_missing"])),
        "rule_truth_counts": {
            name: dict(Counter(row["rules"][name]["truth"] for row in rows)) for name in RULES
        },
        "historical_source_times_unknown_ticks": len(rows),
    }


def anchor_check(result: dict[str, Any]) -> dict[str, Any]:
    anchor = datetime(2026, 10, 29, 20, 5, tzinfo=UTC)
    before = [r for r in result["ticks"] if datetime.fromisoformat(r["as_of"]) <= anchor]
    candidates = [
        e for e in result["candidate_events"] if datetime.fromisoformat(e["as_of"]) < anchor
    ]
    return {
        "anchor": anchor.isoformat(),
        "anchor_attribution": "user_supplied_event_time",
        "actual_high_market_risk_before": False,
        "actual_market_warning_after_minutes": None,
        "why": "historical model/permissions unavailable; source freshness unknown",
        "last_at_or_before_anchor": before[-1] if before else None,
        "raw_candidate_events_before": len(candidates),
        "raw_max_long_before": max(
            (r["crowding"]["long"] for r in before if r["crowding"]["long"] is not None),
            default=None,
        ),
        "raw_max_short_before": max(
            (r["crowding"]["short"] for r in before if r["crowding"]["short"] is not None),
            default=None,
        ),
    }


def run_window(archive: Archive, window: dict[str, Any], output: Path):
    result: dict[str, Any] = {
        "window": window,
        "interpretation": "按当前产品规则的历史重建回放，非当年部署实证",
        "assets": {},
        "model_historical_availability": "unknown/unavailable",
        "qualification_injected": False,
        "protection_eligibility": False,
    }
    if window["start"] is None:
        result["unavailable_reason"] = "no_eligible_window_in_exhaustive_search"
        return result
    start, end = (datetime.fromisoformat(window[key]) for key in ("start", "end"))
    for symbol in SYMBOLS:
        raw_minutes = archive.prices(
            symbol, "klines_1m", start - timedelta(days=1), end + timedelta(hours=4)
        )
        raw_hours = archive.prices(symbol, "klines_1h", start - timedelta(days=91), end)
        features = feature_stream(archive, symbol, start, end)
        asset = replay_asset(
            symbol,
            features,
            {t: row[3] for t, row in raw_minutes.items()},
            {t: row[3] for t, row in raw_hours.items()},
            raw_minutes,
        )
        if window["id"] == "2026-crash":
            asset["anchor_check"] = anchor_check(asset)
        result["assets"][symbol] = asset
        print(
            json.dumps({"window": window["id"], "symbol": symbol, "summary": asset["summary"]}),
            flush=True,
        )
    return result


def write(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


def pins() -> dict[str, str]:
    repo = Path(__file__).resolve().parents[2]
    paths = list(Path(__file__).parent.glob("replay*.py")) + [
        repo / "tests/research/test_positioning_replay.py",
        repo / "packs/positioning/thresholds.v1.yaml",
        *[
            repo / "packages/kernel/decision_hub_kernel/application" / name
            for name in (
                "positioning_features.py",
                "positioning_live.py",
                "positioning_liquidation.py",
                "positioning_validation.py",
                "positioning_risk_rules.py",
            )
        ],
        repo / "packages/kernel/decision_hub_kernel/ports/positioning_risk.py",
    ]
    return {str(p): sha(p) for p in paths}


def report(output: Path, results: list[dict[str, Any]], selection: dict[str, Any]):
    lines = [
        "# T7 replay",
        "",
        "按当前产品规则的历史重建回放；不证明当年部署或已保留PIT。",
        "历史采集时间、OKX、爆仓均unknown；所有方向与保护资格false，当前模型未回填到过去。",
        "真实data.stale是数据质量告警，不能充作金融风险提前预警；candidate均未授权。",
        "",
        f"Strict quiet qualifying daily starts={selection['quiet']['strict_count']}; "
        f"exhaustive starts={selection['quiet']['examined_daily_starts']}",
        "大波动起点=首个未来4h完整1m路径有±3%尾部的5m起点，仅事后标注。",
        "候选误报=预测方向3%尾部未出现；路径缺口unscorable，数据告警不计金融误报。",
        "",
    ]
    for result in results:
        w = result["window"]
        lines.extend([f"## {w['id']}", f"{w['start']} .. {w['end']} / {w['selection']}"])
        for symbol, asset in result["assets"].items():
            lines.append(symbol + ": " + json.dumps(asset["summary"], ensure_ascii=False))
            if "anchor_check" in asset:
                lines.append(
                    "10-29 20:05: "
                    + json.dumps(
                        {
                            k: v
                            for k, v in asset["anchor_check"].items()
                            if k != "last_at_or_before_anchor"
                        },
                        ensure_ascii=False,
                    )
                )
        if not result["assets"]:
            lines.append("未满足窗口，原因：" + result["unavailable_reason"])
        lines.append("")
    lines += [
        "## Provenance",
        "Binance Vision为当下取得的历史文件，源时段结束可见是假定。",
        "SHA逐文件核验；90d前史供T3，分钟路径供目标/事后尾部，输入无填充。",
        "没有重复T4 October评分或调参；没有假装历史拥有当前模型/统计资格。",
        "JSON保留每5m概率、建议、规则truth、unknown及实际/候选事件；详细SHA见input-audit.json。",
    ]
    (output / "REPLAY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--t4", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    source = pins()
    write(args.output / "source-pins.json", source)
    archive = Archive(args.data)
    windows, selection = select_windows(archive, args.t4)
    write(args.output / "window-selection.json", {"windows": windows, "selection": selection})
    results = []
    for window in windows:
        result = run_window(archive, window, args.output)
        write(args.output / (window["id"] + ".json"), result)
        results.append(result)
    if pins() != source:
        raise ValueError("replay_source_changed_during_run")
    write(args.output / "input-audit.json", archive.audit)
    report(args.output, results, selection)
    write(
        args.output / "artifact-sha256.json",
        {
            p.name: sha(p)
            for p in args.output.iterdir()
            if p.is_file() and p.name != "artifact-sha256.json"
        },
    )


if __name__ == "__main__":
    main()
