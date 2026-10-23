import { afterEach, describe, expect, it, vi } from 'vitest'
import { ResearchController, pendingFromSearch } from './researchController'
import { ResearchApiError, type ResearchProgress, type ResearchSubmission } from './research'

const id = 'b7e1e4da-4c48-4ad2-82df-78f9d721456a'
const other = '53fdad7e-d5e6-4df1-b991-8de5864e7899'
const pending: ResearchSubmission = { request_id: id, symbol: 'BTC-USDT-PERP', horizon: '4h' }
const progress: ResearchProgress = {
  ...pending, status: 'queued', created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z', error_code: null, error_reason: null,
  run: null, report_id: null,
}

afterEach(() => vi.useRealTimers())

describe('请求身份与恢复', () => {
  it('先持久化 UUID 再提交，丢 ACK 后先 GET，手动重交仍使用原 UUID', async () => {
    const actions: string[] = []
    const submissions: ResearchSubmission[] = []
    const controller = new ResearchController({
      createId: () => id,
      remember: (value) => { actions.push('save:' + value?.request_id) },
      post: async (body) => { submissions.push(body); actions.push('POST'); throw new Error('lost') },
      get: async (value) => { actions.push('GET:' + value); throw new Error('unavailable') },
    })
    await controller.submit('BTC-USDT-PERP')
    expect(actions).toEqual(['save:' + id, 'POST', 'GET:' + id])
    expect(controller.getSnapshot().pending).toEqual(pending)
    await controller.resubmit()
    expect(submissions).toEqual([pending, pending])
    controller.dispose()
  })

  it('刷新 URL 恢复只 GET，不重新提交', async () => {
    const restored = pendingFromSearch(`?request=${id}&symbol=BTC-USDT-PERP&horizon=4h`)
    expect(restored).toEqual(pending)
    const posts: ResearchSubmission[] = []
    const gets: string[] = []
    const controller = new ResearchController({
      initialId: id, initialPending: restored,
      post: async (body) => { posts.push(body); return progress },
      get: async (value) => { gets.push(value); return progress },
    })
    await controller.start()
    expect(gets).toEqual([id])
    expect(posts).toEqual([])
    expect(controller.getSnapshot().progress).toEqual(progress)
    controller.dispose()
  })

  it('切换研究 abort 旧轮询，迟到响应不覆盖当前身份', async () => {
    let resolveOld: (value: ResearchProgress) => void = () => undefined
    let oldSignal: AbortSignal | undefined
    const controller = new ResearchController({
      initialId: id,
      get: async (value, signal) => {
        if (value === id) {
          oldSignal = signal
          return new Promise<ResearchProgress>((resolve) => { resolveOld = resolve })
        }
        return { ...progress, request_id: other }
      },
    })
    const old = controller.start()
    await controller.track(other)
    expect(oldSignal?.aborted).toBe(true)
    resolveOld(progress)
    await old
    expect(controller.getSnapshot().requestId).toBe(other)
    expect(controller.getSnapshot().progress?.request_id).toBe(other)
    controller.dispose()
  })

  it('终结失败不继续轮询，不制造完成报告', async () => {
    vi.useFakeTimers()
    let calls = 0
    const controller = new ResearchController({ initialId: id, get: async () => {
      calls += 1
      return { ...progress, status: 'settled', error_code: 'feature_not_found', error_reason: 'input_collection_failed' }
    } })
    await controller.start()
    await vi.advanceTimersByTimeAsync(6000)
    expect(calls).toBe(1)
    expect(controller.getSnapshot().progress?.report_id).toBeNull()
    controller.dispose()
  })

  it('POST 异参冲突后 GET 原 ETH 不能覆盖本次 BTC 提交或清除错误', async () => {
    const controller = new ResearchController({
      initialId: id, initialPending: pending,
      post: async () => { throw new ResearchApiError('请求参数冲突', 409) },
      get: async () => ({ ...progress, symbol: 'ETH-USDT-PERP' }),
    })
    await controller.resubmit()
    expect(controller.getSnapshot().pending).toEqual(pending)
    expect(controller.getSnapshot().requestId).toBe(id)
    expect(controller.getSnapshot().progress).toBeNull()
    expect(controller.getSnapshot().error).toContain('参数冲突')
    controller.dispose()
  })

  it('GET 同参可恢复网络丢失的 POST 回执', async () => {
    const controller = new ResearchController({
      initialId: id, initialPending: pending,
      post: async () => { throw new ResearchApiError('尚未确认是否受理') },
      get: async () => progress,
    })
    await controller.resubmit()
    expect(controller.getSnapshot().progress).toEqual(progress)
    expect(controller.getSnapshot().pending).toEqual(pending)
    expect(controller.getSnapshot().error).toBeNull()
    controller.dispose()
  })
})
