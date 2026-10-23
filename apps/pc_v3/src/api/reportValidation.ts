import type { Probabilities, ReportHorizon } from './reportTypes'

export class ReportApiError extends Error {
  constructor(message: string, public readonly status?: number) { super(message) }
}
export function bad(): never { throw new ReportApiError('报告内容或研究身份不一致，无法展示；请保留报告链接后重新查询。') }
export function object(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return bad()
  return value as Record<string, unknown>
}
export function text(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) return bad()
  return value
}
export function array(value: unknown): unknown[] { if (!Array.isArray(value)) return bad(); return value }
export function texts(value: unknown): string[] { return array(value).map(text) }
export function bool(value: unknown): boolean { if (typeof value !== 'boolean') return bad(); return value }
export function integer(value: unknown, minimum = 0): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < minimum) return bad()
  return value
}
export function sha(value: unknown): string {
  const result = text(value); if (!/^[0-9a-f]{64}$/.test(result)) return bad(); return result
}
export function decimal(value: unknown, positive = false, nonnegative = false): string {
  const result = text(value)
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(result)) return bad()
  const nonzero = /[1-9]/.test(result.split(/[eE]/)[0])
  if ((positive && !nonzero) || ((positive || nonnegative) && nonzero && result.startsWith('-'))) return bad()
  return result
}
export function timestamp(value: unknown): string {
  const result = text(value), match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/.exec(result)
  if (!match || !Number.isFinite(Date.parse(result))) return bad()
  const [, y, mo, d, h, mi, s] = match, year = Number(y), month = Number(mo), day = Number(d)
  const days = [31, year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  if (month < 1 || month > 12 || day < 1 || day > days[month - 1] || Number(h) > 23 || Number(mi) > 59 || Number(s) > 59) return bad()
  return result
}
export function timeKey(value: string): bigint {
  const fractional = /\.(\d+)(?:Z|[+-])/.exec(value)?.[1] ?? ''
  return BigInt(Date.parse(value)) * 1000n + BigInt(fractional.padEnd(6, '0').slice(3))
}
export function probabilities(value: unknown): Probabilities {
  const raw = object(value), keys = ['up', 'down', 'neutral'] as const
  if (Object.keys(raw).length !== 3 || keys.some(key => typeof raw[key] !== 'number' || !Number.isFinite(raw[key]) || (raw[key] as number) < 0 || (raw[key] as number) > 1)) return bad()
  const result = { up: raw.up as number, down: raw.down as number, neutral: raw.neutral as number }
  if (Math.abs(result.up + result.down + result.neutral - 1) > 0.000001) return bad()
  return result
}
export type Identity = { run_id: string; symbol: 'BTC-USDT-PERP' | 'ETH-USDT-PERP'; horizon: ReportHorizon; as_of: string; target_end: string }
export function sameIdentity(value: unknown, expected: Identity, target = true): Record<string, unknown> {
  const raw = object(value)
  if (raw.run_id !== expected.run_id || raw.symbol !== expected.symbol || raw.horizon !== expected.horizon || timeKey(timestamp(raw.as_of)) !== timeKey(expected.as_of) || (target && timeKey(timestamp(raw.target_end)) !== timeKey(expected.target_end))) return bad()
  return raw
}
