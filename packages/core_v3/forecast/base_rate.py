"""对冻结小时清单计算未校准经验频率，各期限按 UTC epoch 非重叠采样。"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, DecimalException, localcontext

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.base_rate_models import (
    DECIMAL_CONTEXT,
    BaseRateInputs,
    BaseRateResult,
    BaseRateSample,
    Direction,
    HourlyCandle,
    Regime,
    base_rate_target_definition,
    decimal_text,
)

_DIRECTIONS: tuple[Direction, ...] = ("up", "down", "neutral")
_HOUR = timedelta(hours=1)


def insufficient(reason: str, **context: object) -> CoreError:
    return CoreError(
        ErrorCode.BASE_RATE_INSUFFICIENT,
        "历史基率缺少符合冻结规则的样本。",
        reason=reason,
        **context,
    )


def classify_return(value: Decimal) -> Direction:
    if not value.is_finite():
        raise ValueError("收益必须是有限十进制数。")
    return "up" if value > Decimal("0.005") else "down" if value < Decimal("-0.005") else "neutral"


def empirical_quantile(values: Sequence[Decimal], probability: Decimal) -> Decimal:
    if not values or not probability.is_finite() or not Decimal(0) <= probability <= Decimal(1):
        raise ValueError("分位数需要非空样本和合法概率。")
    if any(not value.is_finite() for value in values):
        raise ValueError("分位数样本必须有限。")
    with localcontext(DECIMAL_CONTEXT):
        ordered = sorted(values)
        position = Decimal(len(ordered) - 1) * probability
        lower = int(position.to_integral_value(rounding=ROUND_FLOOR))
        upper = min(lower + 1, len(ordered) - 1)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - Decimal(lower))


def _index(inputs: BaseRateInputs) -> dict[datetime, HourlyCandle]:
    result: dict[datetime, HourlyCandle] = {}
    for candle in inputs.candles:
        previous = result.get(candle.close_at)
        if (
            previous is not None
            and candle.known_at == previous.known_at
            and candle.raw != previous.raw
        ):
            raise insufficient("ambiguous_hourly_observation")
        if previous is None or candle.known_at > previous.known_at:
            result[candle.close_at] = candle
    return result


def _volatility(
    index: dict[datetime, HourlyCandle], anchor: datetime
) -> tuple[Decimal, tuple[HourlyCandle, ...]] | None:
    times = tuple(anchor - _HOUR * offset for offset in range(24, -1, -1))
    if any(instant not in index for instant in times):
        return None
    bars = tuple(index[instant] for instant in times)
    returns = [
        Decimal(second.close) / Decimal(first.close) - 1
        for first, second in zip(bars, bars[1:], strict=False)
    ]
    return sum(sorted(value * value for value in returns), Decimal(0)).sqrt(), bars


def _anchors(inputs: BaseRateInputs) -> Iterator[datetime]:
    start = inputs.as_of - timedelta(days=inputs.config.window_days)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    step = timedelta(hours=inputs.config.horizon_hours)
    anchor = epoch + ((start - epoch) // step) * step
    if anchor < start:
        anchor += step
    while anchor <= inputs.as_of:
        yield anchor
        anchor += step


@dataclass(frozen=True)
class _Candidate:
    anchor: datetime
    end: datetime
    return_rate: Decimal
    volatility: Decimal
    known_at: datetime
    source_ids: tuple[str, ...]


def _scan(
    inputs: BaseRateInputs, index: dict[datetime, HourlyCandle]
) -> tuple[int, dict[str, int], list[Decimal], list[_Candidate]]:
    excluded = {"missing_history": 0, "missing_target": 0, "immature": 0}
    pool: list[Decimal] = []
    candidates: list[_Candidate] = []
    count = 0
    for anchor in _anchors(inputs):
        count += 1
        historical = _volatility(index, anchor)
        if historical is None:
            excluded["missing_history"] += 1
            continue
        volatility, previous = historical
        pool.append(volatility)
        end = anchor + timedelta(hours=inputs.config.horizon_hours)
        if end > inputs.as_of:
            excluded["immature"] += 1
            continue
        target_times = tuple(
            anchor + _HOUR * offset for offset in range(1, inputs.config.horizon_hours + 1)
        )
        if any(instant not in index for instant in target_times):
            excluded["missing_target"] += 1
            continue
        target = tuple(index[instant] for instant in target_times)
        all_bars = previous + target
        candidates.append(
            _Candidate(
                anchor,
                end,
                Decimal(target[-1].close) / Decimal(previous[-1].close) - 1,
                volatility,
                max(bar.known_at for bar in all_bars),
                tuple(bar.source_id for bar in all_bars),
            )
        )
    return count, excluded, pool, candidates


def _regime(value: Decimal, lower: Decimal, upper: Decimal) -> Regime:
    return "low" if value <= lower else "medium" if value <= upper else "high"


def _probabilities(counts: dict[Direction, int], total: int) -> dict[Direction, float]:
    scale = Decimal(1_000_000)
    exact = {key: Decimal(counts[key]) * scale / Decimal(total) for key in _DIRECTIONS}
    units = {key: int(exact[key].to_integral_value(rounding=ROUND_FLOOR)) for key in _DIRECTIONS}
    order = sorted(
        _DIRECTIONS, key=lambda key: (-(exact[key] - units[key]), _DIRECTIONS.index(key))
    )
    for key in order[: 1_000_000 - sum(units.values())]:
        units[key] += 1
    return {key: float(Decimal(units[key]) / scale) for key in _DIRECTIONS}


def _samples(matched: Sequence[_Candidate], regime: Regime) -> tuple[BaseRateSample, ...]:
    return tuple(
        BaseRateSample(
            anchor=item.anchor,
            end=item.end,
            return_rate=decimal_text(item.return_rate),
            volatility=decimal_text(item.volatility),
            direction=classify_return(item.return_rate),
            regime=regime,
            known_at=item.known_at,
            source_ids=item.source_ids,
        )
        for item in matched
    )


@dataclass(frozen=True)
class _Population:
    reference: HourlyCandle
    current_volatility: Decimal
    candidate_count: int
    excluded: dict[str, int]
    pool: list[Decimal]
    candidates: list[_Candidate]
    lower: Decimal
    upper: Decimal
    regime: Regime
    matched: list[_Candidate]


def _population(inputs: BaseRateInputs) -> _Population:
    index = _index(inputs)
    if not index:
        raise insufficient("no_hourly_candles")
    expected = (inputs.as_of - timedelta(microseconds=1)).replace(minute=0, second=0, microsecond=0)
    reference = index.get(expected)
    if reference is None:
        raise insufficient("current_reference_missing", reference_at=expected.isoformat())
    current = _volatility(index, reference.close_at)
    if current is None:
        raise insufficient("current_volatility_gap")
    current_volatility, _ = current
    count, excluded, pool, candidates = _scan(inputs, index)
    if not pool:
        raise insufficient("no_volatility_environment")
    lower, upper = (empirical_quantile(pool, p) for p in inputs.config.regime_quantiles)
    regime = _regime(current_volatility, lower, upper)
    matched = [item for item in candidates if _regime(item.volatility, lower, upper) == regime]
    if len(matched) < inputs.config.minimum_matches:
        raise insufficient(
            "matching_samples_below_minimum",
            matched_count=len(matched),
            minimum_matches=inputs.config.minimum_matches,
            eligible_count=len(candidates),
        )
    return _Population(
        reference,
        current_volatility,
        count,
        excluded,
        pool,
        candidates,
        lower,
        upper,
        regime,
        matched,
    )


def _calculate(inputs: BaseRateInputs) -> BaseRateResult:
    population = _population(inputs)
    samples = _samples(population.matched, population.regime)
    counts: dict[Direction, int] = {
        key: sum(item.direction == key for item in samples) for key in _DIRECTIONS
    }
    absolute = [abs(item.return_rate) for item in population.matched]
    return BaseRateResult(
        schema_version=inputs.schema_version,
        run_id=inputs.run_id,
        symbol=inputs.symbol,
        horizon=inputs.horizon,
        as_of=inputs.as_of,
        target_end=inputs.as_of + timedelta(hours=inputs.config.horizon_hours),
        window_start=inputs.as_of - timedelta(days=inputs.config.window_days),
        observed_start=min(bar.open_at for bar in inputs.candles),
        observed_end=max(bar.close_at for bar in inputs.candles),
        reference_at=population.reference.close_at,
        reference_close=population.reference.close,
        current_volatility=decimal_text(population.current_volatility),
        current_regime=population.regime,
        environment_thresholds={
            "q33": decimal_text(population.lower),
            "q67": decimal_text(population.upper),
        },
        environment_pool_count=len(population.pool),
        candidate_count=population.candidate_count,
        eligible_count=len(population.candidates),
        excluded_counts=population.excluded,
        matched_count=len(population.matched),
        counts=counts,
        probabilities=_probabilities(counts, len(population.matched)),
        return_abs_quantiles={
            key: decimal_text(empirical_quantile(absolute, p))
            for key, p in (
                ("q50", Decimal("0.5")),
                ("q90", Decimal("0.9")),
                ("q95", Decimal("0.95")),
            )
        },
        samples=samples,
        config=inputs.config,
        config_sha256=inputs.config.sha256,
        manifest_sha256=inputs.manifest_sha256,
        latest_known_at=max(bar.known_at for bar in inputs.candles),
        target_definition=base_rate_target_definition(inputs.horizon),
    )


def calculate_base_rate(inputs: BaseRateInputs) -> BaseRateResult:
    try:
        checked = BaseRateInputs.model_validate(inputs.model_dump(mode="python", warnings="error"))
    except (ValueError, TypeError, OverflowError) as error:
        raise insufficient("invalid_hourly_original") from error
    with localcontext(DECIMAL_CONTEXT):
        try:
            return _calculate(checked)
        except DecimalException as error:
            raise insufficient("invalid_decimal_arithmetic") from error
