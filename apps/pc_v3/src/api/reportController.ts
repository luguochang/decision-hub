import { getReport, isReportId, ReportApiError } from './report'
import type { ReportData } from './reportTypes'

type Getter = (id: string, signal?: AbortSignal) => Promise<ReportData>
export type ReportState = { reportId: string; report: ReportData | null; loading: boolean; error: string | null; notFound: boolean }
export class ReportController {
  private listeners = new Set<() => void>()
  private epoch = 0
  private abort: AbortController | null = null
  private state: ReportState
  constructor(id: string, private readonly get: Getter = (id, signal) => getReport(id, { signal })) {
    this.state = { reportId: id, report: null, loading: isReportId(id), error: isReportId(id) ? null : '报告链接无效，请返回研究工作台。', notFound: false }
  }
  getSnapshot = (): ReportState => this.state
  subscribe = (listener: () => void): (() => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener) } }
  private update(state: ReportState): void { this.state = state; for (const listener of this.listeners) listener() }
  dispose(): void { this.abort?.abort(); this.epoch++ }
  async load(id: string): Promise<void> {
    this.dispose()
    const epoch = this.epoch
    this.abort = new AbortController()
    this.update({ reportId: id, report: null, loading: isReportId(id), error: isReportId(id) ? null : '报告链接无效，请返回研究工作台。', notFound: false })
    if (!isReportId(id)) return
    try {
      const report = await this.get(id, this.abort.signal)
      if (epoch !== this.epoch) return
      if (report.report_id !== id) throw new ReportApiError('报告身份与当前链接不一致，无法展示。')
      this.update({ reportId: id, report, loading: false, error: null, notFound: false })
    } catch (error) {
      if (epoch === this.epoch) this.update({ reportId: id, report: null, loading: false,
        error: error instanceof ReportApiError ? error.message : '暂时无法读取报告，请稍后重试。',
        notFound: error instanceof ReportApiError && error.status === 404 })
    }
  }
}
