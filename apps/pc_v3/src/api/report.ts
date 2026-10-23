import { parsePlan } from './reportPlan'
import type { EvidenceItem, ReportData, ReportSource, ReviewFinding } from './reportTypes'
import { array, bad, object, ReportApiError, sameIdentity, sha, text, texts, timeKey, timestamp, type Identity } from './reportValidation'
export { ReportApiError } from './reportValidation'
export type { ReportData } from './reportTypes'

type Options = { fetcher?: typeof fetch; signal?: AbortSignal }
export function isReportId(value: string): boolean { return /^report-[0-9a-f]{64}$/.test(value) }
export function reportIdFromPath(path: string): string | null {
  const match = /^\/reports\/(report-[0-9a-f]{64})\/?$/.exec(path); return match?.[1] ?? null
}
export function reportExportUrl(id: string, format: 'json' | 'html'): string {
  if (!isReportId(id)) return bad()
  return `/api/v3/reports/${id}/${format}`
}
export function safeSourceUrl(value: string): string | null {
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null } catch { return null }
}
function evidence(value: unknown, id: Identity): EvidenceItem[] {
  const raw = sameIdentity(value, id, false)
  const items: EvidenceItem[] = array(raw.items).map(value => {
    const item = object(value), role = item.role, known = timestamp(item.known_at)
    if ((role !== 'key' && role !== 'counter') || timeKey(known) >= timeKey(id.as_of)) return bad()
    return { role, claim: text(item.claim), quote: text(item.quote), source_id: text(item.source_id), known_at: known, artifact_observation_id: sha(item.artifact_observation_id) }
  })
  if (items.filter(item => item.role === 'key').length < 3 || !items.some(item => item.role === 'counter')) return bad()
  return items
}
function sources(value: unknown, items: EvidenceItem[], id: Identity): ReportSource[] {
  const result = array(value).map(value => {
    const raw = object(value), known = timestamp(raw.known_at)
    if (timeKey(known) >= timeKey(id.as_of)) return bad()
    return { observation_id: sha(raw.observation_id), source_id: text(raw.source_id), source_uri: text(raw.source_uri), known_at: known, content_sha256: sha(raw.content_sha256) }
  })
  const byId = new Map(result.map(source => [source.observation_id, source]))
  if (byId.size !== result.length || byId.size !== new Set(items.map(item => item.artifact_observation_id)).size || items.some(item => { const source = byId.get(item.artifact_observation_id); return !source || source.source_id !== item.source_id || timeKey(source.known_at) !== timeKey(item.known_at) })) return bad()
  return result
}
function review(value: unknown, trusted: Set<string>): ReportData['review'] {
  const raw = object(value)
  if (raw.verdict !== 'approve') return bad()
  const findings: ReviewFinding[] = array(raw.findings).map(value => {
    const finding = object(value), ids = texts(finding.evidence_source_ids)
    if (finding.severity !== 'minor' || new Set(ids).size !== ids.length || ids.some(id => !trusted.has(id))) return bad()
    return { severity: 'minor', message: text(finding.message), evidence_source_ids: ids }
  })
  return { verdict: 'approve', summary: text(raw.summary), findings }
}
export function parseReport(value: unknown, expectedId: string): ReportData {
  const raw = object(value), symbol = raw.symbol, horizon = raw.horizon, asOf = timestamp(raw.as_of), end = timestamp(raw.target_end)
  if (!isReportId(expectedId) || raw.report_id !== expectedId || (symbol !== 'BTC-USDT-PERP' && symbol !== 'ETH-USDT-PERP') || (horizon !== '4h' && horizon !== '24h' && horizon !== '72h') || timeKey(end) - timeKey(asOf) !== (horizon === '4h' ? 4n : horizon === '24h' ? 24n : 72n) * 3_600_000_000n) return bad()
  const id: Identity = { run_id: text(raw.run_id), symbol, horizon, as_of: asOf, target_end: end }
  const items = evidence(raw.evidence, id), trusted = new Set(items.map(item => item.source_id))
  return { report_id: expectedId, ...id, created_at: timestamp(raw.created_at), plan: parsePlan(raw.plan, id, trusted), evidence: { items }, review: review(raw.review, trusted), sources: sources(raw.sources, items, id) }
}
export async function getReport(id: string, options: Options = {}): Promise<ReportData> {
  if (!isReportId(id)) throw new ReportApiError('报告链接无效，请返回研究工作台。')
  let response: Response
  try { response = await (options.fetcher ?? fetch)(`/api/v3/reports/${id}`, { signal: options.signal, credentials: 'same-origin' }) }
  catch { if (options.signal?.aborted) throw new DOMException('Aborted', 'AbortError'); throw new ReportApiError('暂时无法读取报告，请稍后重试。') }
  if (!response.ok) throw new ReportApiError(response.status === 404 ? '未找到可读取的已发布报告。' : '报告读取失败，请稍后重试。', response.status)
  let value: unknown
  try { value = await response.json() } catch { throw new ReportApiError('报告内容格式无效，请稍后重试。') }
  return parseReport(value, id)
}
