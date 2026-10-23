import type { LongWindowContext } from './reportTypes'
import { bad, bool, object, sameIdentity, sha, timeKey, timestamp, type Identity } from './reportValidation'

function weekend(start: string, end: string): boolean {
  const day = new Date(start)
  day.setUTCHours(0, 0, 0, 0)
  while (BigInt(day.getTime()) * 1000n <= timeKey(end)) {
    if (day.getUTCDay() === 0 || day.getUTCDay() === 6) return true
    day.setUTCDate(day.getUTCDate() + 1)
  }
  return false
}
function context(value: unknown, id: Identity): LongWindowContext {
  const raw = sameIdentity(value, id), hours = { '4h': 4n, '24h': 24n, '72h': 72n }[id.horizon]
  const fields = ['schema_version', 'run_id', 'symbol', 'horizon', 'as_of', 'target_end', 'crosses_utc_weekend', 'minute_window_start', 'minute_window_end', 'hourly_window_start', 'hourly_window_end', 'funding_window_start', 'funding_window_end', 'calendar_coverage', 'event_overlap', 'liquidity', 'weekend_impact']
  if (id.horizon === '4h' || Object.keys(raw).length !== fields.length || fields.some(key => !(key in raw)) || raw.schema_version !== 1
    || raw.calendar_coverage !== 'not_connected' || raw.event_overlap !== 'unknown' || raw.liquidity !== 'not_measured' || raw.weekend_impact !== 'unknown'
    || bool(raw.crosses_utc_weekend) !== weekend(id.as_of, id.target_end)) return bad()
  for (const [kind, duration] of [['minute', 4n], ['hourly', hours], ['funding', hours > 24n ? hours : 24n]] as const) {
    if (timeKey(timestamp(raw[kind + '_window_end'])) !== timeKey(id.as_of)
      || timeKey(timestamp(raw[kind + '_window_start'])) !== timeKey(id.as_of) - duration * 3_600_000_000n) return bad()
  }
  return raw as LongWindowContext
}
export function parseLongWindow(forecast: Record<string, unknown>, id: Identity): { long_window?: LongWindowContext; long_window_sha256?: string } {
  if (id.horizon === '4h') {
    for (const value of [forecast.materials, forecast.input_manifest]) {
      if (value !== undefined && ('long_window' in object(value) || 'long_window_sha256' in object(value))) return bad()
    }
    return {}
  }
  const materials = object(forecast.materials), manifest = object(forecast.input_manifest)
  const value = context(materials.long_window, id), frozen = context(manifest.long_window, id)
  const keys = Object.keys(value).sort()
  if (sha(materials.long_window_sha256) !== sha(manifest.long_window_sha256)
    || JSON.stringify(value, keys) !== JSON.stringify(frozen, keys)) return bad()
  return { long_window: value, long_window_sha256: sha(materials.long_window_sha256) }
}
