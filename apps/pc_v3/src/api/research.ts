import { isReportId } from './report'

export type SymbolName = 'BTC-USDT-PERP' | 'ETH-USDT-PERP'
export type ResearchHorizon = '4h' | '24h' | '72h'
export type ResearchSubmission = { request_id: string; symbol: SymbolName; horizon: ResearchHorizon }
export function isResearchHorizon(value: unknown): value is ResearchHorizon { return value === '4h' || value === '24h' || value === '72h' }
export type RunProgress = {
  run_id: string; state: 'idle' | 'running' | 'published' | 'failed' | 'cancelled'
  stage: string | null; last_active_stage: string | null
  as_of: string; updated_at: string; error_code: string | null
}
export type ResearchProgress = ResearchSubmission & {
  status: 'queued' | 'active' | 'waiting' | 'settled'
  created_at: string; updated_at: string; error_code: string | null
  error_reason: string | null; run: RunProgress | null; report_id: string | null
}
type Options = { fetcher?: typeof fetch; signal?: AbortSignal }

export class ResearchApiError extends Error {
  constructor(message: string, public readonly status?: number) { super(message) }
}

export function isRequestId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value)
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function nullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string'
}

function timestamp(value: unknown): value is string {
  return typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value))
}

const stages = ['prepare', 'evidence', 'forecast', 'plan', 'review', 'publish', 'done', 'failed']
function stage(value: unknown): value is string | null {
  return value === null || (typeof value === 'string' && stages.includes(value))
}

function validRun(value: unknown, id: string): value is RunProgress | null {
  if (value === null) return true
  return object(value) && value.run_id === id && typeof value.state === 'string'
    && ['idle', 'running', 'published', 'failed', 'cancelled'].includes(value.state)
    && stage(value.stage) && stage(value.last_active_stage) && timestamp(value.as_of)
    && timestamp(value.updated_at) && nullableString(value.error_code)
}

export function parseProgress(value: unknown, expectedId: string): ResearchProgress {
  if (!object(value) || !isRequestId(expectedId) || value.request_id !== expectedId
    || !['BTC-USDT-PERP', 'ETH-USDT-PERP'].includes(String(value.symbol)) || !isResearchHorizon(value.horizon)
    || !['queued', 'active', 'waiting', 'settled'].includes(String(value.status))
    || !timestamp(value.created_at) || !timestamp(value.updated_at)
    || !nullableString(value.error_code) || !nullableString(value.error_reason)
    || !validRun(value.run, expectedId)
    || (value.report_id !== null && (typeof value.report_id !== 'string' || !isReportId(value.report_id)
      || value.run === null || value.run.state !== 'published' || value.run.stage !== 'done'))) {
    throw new ResearchApiError('服务器响应格式或研究身份不一致，请保留请求 ID 后重新查询。')
  }
  return value as ResearchProgress
}

async function send(url: string, init: RequestInit, id: string, options: Options): Promise<ResearchProgress> {
  let response: Response
  try {
    response = await (options.fetcher ?? fetch)(url, { ...init, signal: options.signal, credentials: 'same-origin' })
  } catch {
    if (options.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    throw new ResearchApiError(init.method === 'POST'
      ? '网络中断，尚未确认是否受理。正在使用原请求 ID 查询，请勿重复创建研究。'
      : '暂时无法查询研究，请保留请求 ID 后重新查询。')
  }
  if (!response.ok) {
    const message = response.status === 409 ? '此请求 ID 已用于另一组研究参数，请核对原研究。'
      : response.status === 404 ? '尚未查到此请求；若提交回执丢失，可使用原 ID 再次提交。'
      : response.status === 422 ? '研究参数无效，当前支持 BTC/ETH 的 4h、24h、72h 研究。'
      : '研究服务暂时不可用，请保留请求 ID 后重新查询。'
    throw new ResearchApiError(message, response.status)
  }
  let value: unknown
  try { value = await response.json() } catch { throw new ResearchApiError('服务器响应格式无效，请稍后查询。') }
  return parseProgress(value, id)
}

export async function requestResearch(body: ResearchSubmission, options: Options = {}): Promise<ResearchProgress> {
  const value = await send('/api/v3/research', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }, body.request_id, options)
  if (value.symbol !== body.symbol || value.horizon !== body.horizon) {
    throw new ResearchApiError('服务器响应格式与提交参数不一致，请保留请求 ID。')
  }
  return value
}

export function getResearch(id: string, options: Options = {}): Promise<ResearchProgress> {
  if (!isRequestId(id)) return Promise.reject(new ResearchApiError('研究请求 ID 格式无效。'))
  return send(`/api/v3/research/${encodeURIComponent(id)}`, { method: 'GET' }, id, options)
}
