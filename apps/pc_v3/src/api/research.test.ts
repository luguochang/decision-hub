import { describe, expect, it } from 'vitest'
import { getResearch, parseProgress, requestResearch, type ResearchSubmission } from './research'

const id = 'b7e1e4da-4c48-4ad2-82df-78f9d721456a'
const pending: ResearchSubmission = { request_id: id, symbol: 'BTC-USDT-PERP', horizon: '4h' }
export const progressFixture = {
  ...pending, status: 'queued', created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z', error_code: null, error_reason: null,
  run: null, report_id: null,
}

describe('研究 HTTP 契约', () => {
  it('仅严格report-ID且真实published/done允许阅读报告', () => {
    const published = { ...progressFixture, status: 'settled', report_id: 'report-' + 'a'.repeat(64),
      run: { run_id: id, state: 'published', stage: 'done', last_active_stage: 'publish', as_of: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T01:00:00Z', error_code: null } }
    expect(parseProgress(published, id).report_id).toBe(published.report_id)
    for (const changes of [{ report_id: 'report-' + 'A'.repeat(64) }, { run: { ...published.run, state: 'running' } }, { run: { ...published.run, stage: 'publish' } }, { run: null }]) {
      expect(() => parseProgress({ ...published, ...changes }, id)).toThrow('响应格式')
    }
  })
  it('只提交一次固定身份，保留币种和期限', async () => {
    const calls: { url: string; init?: RequestInit }[] = []
    const fetcher: typeof fetch = async (input, init) => {
      calls.push({ url: String(input), init })
      return new Response(JSON.stringify(progressFixture), { status: 202 })
    }
    const result = await requestResearch(pending, { fetcher })
    expect(calls).toHaveLength(1)
    expect(calls[0].url).toBe('/api/v3/research')
    expect(calls[0].init?.method).toBe('POST')
    expect(JSON.parse(String(calls[0].init?.body))).toEqual(pending)
    expect(result.request_id).toBe(id)
    expect(result.report_id).toBeNull()
  })

  it('网络丢失不重试 POST，错误信息不输出底层凭据', async () => {
    let calls = 0
    const fetcher: typeof fetch = async () => {
      calls += 1
      throw new Error('token=secret')
    }
    await expect(requestResearch(pending, { fetcher })).rejects.toThrow('尚未确认是否受理')
    expect(calls).toBe(1)
  })

  it('保留 404 身份供相同请求重新确认', async () => {
    const fetcher: typeof fetch = async () => new Response('{}', { status: 404 })
    await expect(getResearch(id, { fetcher })).rejects.toMatchObject({ status: 404 })
  })

  it.each([
    { ...progressFixture, request_id: '11111111-1111-1111-1111-111111111111' },
    { ...progressFixture, report_id: 'invented' },
    { ...progressFixture, created_at: '2026-01-01T00:00:00' },
    { ...progressFixture, status: 'success' },
    { ...progressFixture, horizon: '48h' },
    { ...progressFixture, run: { state: 'running' } },
  ])('拒绝不完整或身份错误的服务器响应', (value) => {
    expect(() => parseProgress(value, id)).toThrow('响应格式')
  })
})
