import { describe, expect, it } from 'vitest'
import { ReportController } from './reportController'
import { parseReport, ReportApiError } from './report'
import { reportFixture, reportIdFixture as id } from './reportFixture'
import type { ReportData } from './reportTypes'

const other = 'report-' + 'b'.repeat(64)
const report = parseReport(reportFixture(), id)

describe('报告请求身份', () => {
  it('切换ID立即清旧报告并abort，迟到响应不能串报告', async () => {
    let finish: (value: ReportData) => void = () => undefined
    let signal: AbortSignal | undefined
    const controller = new ReportController(id, async (key, requestSignal) => {
      if (key === id) { signal = requestSignal; return new Promise(resolve => { finish = resolve }) }
      return { ...report, report_id: other }
    })
    const old = controller.load(id)
    await controller.load(other)
    expect(signal?.aborted).toBe(true)
    finish(report)
    await old
    expect(controller.getSnapshot().report?.report_id).toBe(other)
    controller.dispose()
  })
  it('同ID刷新失败也不fallback旧成功，404保留可核查状态', async () => {
    let calls = 0
    const controller = new ReportController(id, async () => { if (++calls === 1) return report; throw new ReportApiError('未找到', 404) })
    await controller.load(id)
    expect(controller.getSnapshot().report).toEqual(report)
    await controller.load(id)
    expect(controller.getSnapshot().report).toBeNull()
    expect(controller.getSnapshot().notFound).toBe(true)
    expect(controller.getSnapshot().error).toBe('未找到')
    controller.dispose()
  })
  it('错ID的成功响应不会进入页面', async () => {
    const controller = new ReportController(other, async () => report)
    await controller.load(other)
    expect(controller.getSnapshot().report).toBeNull()
    expect(controller.getSnapshot().error).toContain('身份')
  })
  it('无效链接不发GET，dispose后迟到错误不修改状态', async () => {
    let calls = 0, fail: (value: unknown) => void = () => undefined
    const controller = new ReportController(id, async () => { calls++; return new Promise((_resolve, reject) => { fail = reject }) })
    await controller.load('invalid')
    expect(calls).toBe(0)
    const pending = controller.load(id)
    controller.dispose()
    const stopped = controller.getSnapshot()
    fail(Error('late'))
    await pending
    expect(controller.getSnapshot()).toBe(stopped)
  })
})
