// 明确合成的长周期业务投影；不冒充真实发布或模型原件。
import { reportFixture } from './reportFixture'

export function longReportFixture(horizon: '24h' | '72h' = '24h'): Record<string, unknown> {
  const raw = reportFixture()
  const end = horizon === '24h' ? '2026-01-02T00:00:00Z' : '2026-01-04T00:00:00Z'
  function extend(value: unknown): unknown {
    if (value === '4h') return horizon
    if (value === '2026-01-01T04:00:00Z') return end
    if (Array.isArray(value)) return value.map(extend)
    if (value !== null && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, extend(item)]))
    return value
  }
  const result = extend(raw) as Record<string, unknown>
  const plan = result.plan as Record<string, unknown>, forecast = plan.forecast as Record<string, unknown>
  plan.schema_version = 3
  plan.geometry_label = `${horizon}绝对终点收益价距工程规则，非首次触达分位`
  const windowStart = horizon === '24h' ? '2025-12-31T00:00:00Z' : '2025-12-29T00:00:00Z'
  const context = { schema_version: 1, run_id: raw.run_id, symbol: raw.symbol, horizon, as_of: raw.as_of, target_end: end,
    crosses_utc_weekend: horizon === '72h', minute_window_start: '2025-12-31T20:00:00Z', minute_window_end: raw.as_of,
    hourly_window_start: windowStart, hourly_window_end: raw.as_of,
    funding_window_start: windowStart, funding_window_end: raw.as_of,
    calendar_coverage: 'not_connected', event_overlap: 'unknown', liquidity: 'not_measured', weekend_impact: 'unknown' }
  const binding = { long_window: context, long_window_sha256: 'c'.repeat(64) }
  forecast.materials = structuredClone(binding)
  forecast.input_manifest = structuredClone(binding)
  return result
}
