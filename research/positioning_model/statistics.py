"""State diagnostics and fee-inclusive, explicitly hypothetical paper trades."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from typing import Any

from .dataset import TAILS
from .walk_forward import Prediction, metrics


def monthly(predictions: list[Prediction]) -> list[dict[str, Any]]:
    groups = defaultdict(list)
    for p in predictions:
        groups[(p.sample.symbol, p.sample.as_of.strftime("%Y-%m"))].append(p)
    return [
        {
            "symbol": symbol,
            "month": month,
            **metrics(group),
            "fallback_reasons": dict(Counter(p.reason for p in group)),
        }
        for (symbol, month), group in sorted(groups.items())
    ]


def relative_risk(rows: list[Any], state: str, horizon: int, tail: int) -> dict[str, Any]:
    groups = defaultdict(lambda: [0, 0, 0, 0])
    for row in rows:
        events = row.tail4 if horizon == 4 else row.tail24
        if events is None:
            continue
        block = groups[row.as_of.strftime("%Y-%m")]
        block[2] += events[tail]
        block[3] += 1
        if row.state == state:
            block[0] += events[tail]
            block[1] += 1
    counts = [sum(v[i] for v in groups.values()) for i in range(4)]
    hit, n, base_hit, base_n = counts
    if not n or not base_hit:
        return {"n": n, "risk_ratio": None, "ci95": [None, None], "protective": False}
    ratio = (hit / n) / (base_hit / base_n)
    rng, draws, blocks = random.Random(811 + tail + horizon), [], list(groups.values())
    for _ in range(1000):
        chosen = rng.choices(blocks, k=len(blocks))
        h, k, b, total = (sum(v[i] for v in chosen) for i in range(4))
        if k and b:
            draws.append((h / k) / (b / total))
    draws.sort()
    ci = [draws[int(len(draws) * 0.025)], draws[min(len(draws) - 1, int(len(draws) * 0.975))]]
    return {
        "n": n,
        "frequency": hit / n,
        "base_frequency": base_hit / base_n,
        "risk_ratio": ratio,
        "ci95": ci,
        "protective": state != "C" and n >= 100 and ratio >= 1.5 and ci[0] > 1,
    }


def state_statistics(rows: list[Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "rule": "fixed T3 candidate rules; C lacks historical liquidation corroboration",
        "bootstrap": "1000 paired month blocks; baseline=all same-symbol eligible grid points",
        "coverage": dict(Counter(row.state for row in rows)),
        "states": {},
    }
    for symbol in ("pooled", "BTCUSDT", "ETHUSDT"):
        source = [r for r in rows if symbol == "pooled" or r.symbol == symbol]
        states = {}
        for state in "ABCD":
            group = [r for r in source if r.state == state]
            entry: dict[str, Any] = {"n": len(group), "horizons": {}}
            for horizon in (4, 24):
                valid = [r for r in group if horizon == 4 or r.return24 is not None]
                returns = [r.return4 if horizon == 4 else r.return24 for r in valid]
                labels = [
                    0
                    if value > r.threshold * (horizon / 4) ** 0.5
                    else 2
                    if value < -r.threshold * (horizon / 4) ** 0.5
                    else 1
                    for r, value in zip(valid, returns, strict=True)
                ]
                entry["horizons"][str(horizon)] = {
                    "n": len(valid),
                    "missing": len(group) - len(valid),
                    "direction_counts": dict(Counter(labels)),
                    "mean_return": sum(returns) / len(returns) if returns else None,
                    "tails": {
                        key: relative_risk(source, state, horizon, i) for i, key in enumerate(TAILS)
                    },
                }
            states[state] = entry
        result["states"][symbol] = states
    return result


def paper(predictions: list[Prediction], qualified: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "fee_each_side": 0.0005,
        "slippage_each_side": 0.0002,
        "funding": "actual Binance settlements during (entry,exit], signed by direction",
        "execution": "nonoverlapping 4h entry/exit; no leverage; no compounding",
        "selected_edge": 0.10,
        "selected_edge_reason": "predeclared candidate; no holdout selection",
        "qualified_model": qualified,
        "thresholds": [],
    }
    for threshold in (0.05, 0.10, 0.15):
        profits, funding_costs, missing = [], [], 0
        for prediction in predictions:
            edge = prediction.probabilities[0] - prediction.probabilities[2]
            if abs(edge) < threshold:
                continue
            row = prediction.sample
            if row.funding_cost is None:
                missing += 1
                continue
            direction = 1 if edge > 0 else -1
            funding = direction * row.funding_cost
            profits.append(direction * row.return4 - 0.0014 - funding)
            funding_costs.append(funding)
        result["thresholds"].append(
            {
                "edge": threshold,
                "reference_trades": len(profits),
                "eligible_directional_trades": len(profits) if qualified else 0,
                "missing_funding_excluded": missing,
                "net_return_sum": sum(profits),
                "mean_net_return": sum(profits) / len(profits) if profits else None,
                "funding_sum": sum(funding_costs),
                "roundtrip_cost_sum": 0.0014 * len(profits),
                "win_fraction": sum(p > 0 for p in profits) / len(profits) if profits else None,
            }
        )
    return result
