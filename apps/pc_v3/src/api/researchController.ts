import { getResearch, isRequestId, isResearchHorizon, requestResearch, ResearchApiError, type ResearchHorizon, type ResearchProgress, type ResearchSubmission, type SymbolName } from './research'

export type ResearchView = {
  requestId: string | null; pending: ResearchSubmission | null; progress: ResearchProgress | null
  error: string | null; submitting: boolean; checking: boolean
}
type Dependencies = {
  initialId?: string | null; initialPending?: ResearchSubmission | null
  createId?: () => string; remember?: (pending: ResearchSubmission | null) => void
  post?: (body: ResearchSubmission, signal?: AbortSignal) => Promise<ResearchProgress>
  get?: (id: string, signal?: AbortSignal) => Promise<ResearchProgress>
}

export function requestIdFromSearch(search: string): string | null {
  const id = new URLSearchParams(search).get('request')
  return id && isRequestId(id) ? id : null
}

export function pendingFromSearch(search: string): ResearchSubmission | null {
  const query = new URLSearchParams(search), id = requestIdFromSearch(search)
  const symbol = query.get('symbol'), horizon = query.get('horizon')
  return id && (symbol === 'BTC-USDT-PERP' || symbol === 'ETH-USDT-PERP') && isResearchHorizon(horizon)
    ? { request_id: id, symbol, horizon } : null
}

export function rememberInUrl(pending: ResearchSubmission | null): void {
  const url = new URL(window.location.href)
  for (const key of ['request', 'symbol', 'horizon']) url.searchParams.delete(key)
  if (pending) {
    url.searchParams.set('request', pending.request_id)
    url.searchParams.set('symbol', pending.symbol)
    url.searchParams.set('horizon', pending.horizon)
  }
  window.history.replaceState(null, '', url)
}

function terminal(value: ResearchProgress): boolean {
  return value.status === 'settled' || ['published', 'failed', 'cancelled'].includes(value.run?.state ?? '')
}

export class ResearchController {
  private listeners = new Set<() => void>()
  private epoch = 0
  private abort: AbortController | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private state: ResearchView
  constructor(private readonly deps: Dependencies = {}) {
    this.state = { requestId: deps.initialId ?? null, pending: deps.initialPending ?? null,
      progress: null, error: null, submitting: false, checking: false }
  }
  getSnapshot = (): ResearchView => this.state
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }
  private update(patch: Partial<ResearchView>): void {
    this.state = { ...this.state, ...patch }
    for (const listener of this.listeners) listener()
  }
  private stop(): number {
    this.abort?.abort()
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
    return ++this.epoch
  }
  dispose(): void { this.stop() }
  start(): Promise<void> { return this.refresh() }
  async track(id: string): Promise<void> {
    this.stop()
    this.update({ requestId: id, pending: null, progress: null, error: null, submitting: false })
    await this.refresh()
  }
  clear(): void {
    this.stop()
    this.deps.remember?.(null)
    this.update({ requestId: null, pending: null, progress: null, error: null, submitting: false, checking: false })
  }
  async submit(symbol: SymbolName, horizon: ResearchHorizon = '4h'): Promise<void> {
    if (this.state.requestId !== null || this.state.submitting) return
    const pending: ResearchSubmission = { request_id: (this.deps.createId ?? (() => crypto.randomUUID()))(), symbol, horizon }
    this.deps.remember?.(pending)
    this.update({ requestId: pending.request_id, pending })
    await this.resubmit()
  }
  async resubmit(): Promise<void> {
    const pending = this.state.pending
    if (pending === null || this.state.submitting) return
    const epoch = this.stop()
    this.abort = new AbortController()
    this.update({ submitting: true, checking: false, error: null })
    try {
      const value = await (this.deps.post ?? ((body, signal) => requestResearch(body, { signal })))(pending, this.abort.signal)
      if (epoch === this.epoch) this.update({ progress: value })
    } catch (error) {
      if (epoch === this.epoch) this.update({ error: error instanceof Error ? error.message : '尚未确认是否受理，请查询原请求。' })
    } finally {
      if (epoch === this.epoch) {
        this.update({ submitting: false })
        await this.refresh()
      }
    }
  }
  async refresh(): Promise<void> {
    const id = this.state.requestId
    if (id === null || this.state.submitting) return
    const epoch = this.stop()
    this.abort = new AbortController()
    this.update({ checking: true })
    try {
      const value = await (this.deps.get ?? ((key, signal) => getResearch(key, { signal })))(id, this.abort.signal)
      if (epoch !== this.epoch) return
      const pending = this.state.pending
      if (pending && (pending.symbol !== value.symbol || pending.horizon !== value.horizon)) {
        throw new ResearchApiError('请求参数冲突：此 ID 对应另一组研究参数，不能将其视为这次提交已受理。', 409)
      }
      this.update({ progress: value, error: null })
      if (!terminal(value)) this.timer = setTimeout(() => { void this.refresh() }, 2000)
    } catch (error) {
      if (epoch === this.epoch) this.update({ error: error instanceof Error ? error.message : '查询失败，请保留请求 ID。' })
    } finally {
      if (epoch === this.epoch) this.update({ checking: false })
    }
  }
}
