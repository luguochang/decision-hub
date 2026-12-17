// @vitest-environment jsdom
import { act } from 'react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import * as clientApi from '../api/client'
import { researchQualityApi, researchQualitySchema, ResearchQualityReadError, ResearchReportServingError, type ProviderConversationUsageCensus, type ResearchQualityView } from '../api/researchQuality'
import { ResearchQuality } from './ResearchQuality'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers() })
const unavailable = (runId: string): ResearchQualityView => ({
  schema_version: 'research-quality-view.v1', run_id: runId, as_of: '2026-10-08T00:00:00Z',
  status: 'unavailable', reason_code: 'research_quality_legacy_unavailable',
  gate_status: null, published_at: null, publication_ref: null, graph_final_ref: null,
  recipe_selection_ref: null, quality_sidecar_id: null, decision: null, budget: null, unknown_receipt_codes: [],
})

const pendingReport = (runId: string) => new ResearchReportServingError({
  run_id: runId, state: 'queued', state_version: 3, confirmed_at: null, reason_code: null,
})

it('updates an unfinished publication to its terminal failure and stops polling', async () => {
  vi.useFakeTimers()
  const read = vi.spyOn(researchQualityApi, 'read').mockRejectedValueOnce(pendingReport('run'))
    .mockRejectedValue(new ResearchReportServingError({ run_id: 'run', state: 'cancelled', state_version: 8,
      confirmed_at: null, reason_code: 'publication_execution_compute_budget_exceeded' }))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="run" />))
    expect(element.textContent).toContain('报告正在排队整理')
    await act(async () => { vi.advanceTimersByTime(10_000) })
    expect(element.textContent).toContain('本次报告整理已取消')
    expect(element.textContent).toContain('超过本次计算时限')
    expect(element.querySelector('a[download]')).toBeNull()
    await act(async () => { vi.advanceTimersByTime(300_000) })
    expect(read).toHaveBeenCalledTimes(2)
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('bounds pending status reads and permits an explicit parent refresh', async () => {
  vi.useFakeTimers()
  const read = vi.spyOn(researchQualityApi, 'read').mockRejectedValue(pendingReport('run'))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="run" readRevision={0} />))
    for (let index = 0; index < 30; index += 1) {
      await act(async () => { vi.advanceTimersByTime(10_000) })
    }
    expect(read).toHaveBeenCalledTimes(31)
    await act(async () => { vi.advanceTimersByTime(60_000) })
    expect(read).toHaveBeenCalledTimes(31)
    await act(async () => root.render(<ResearchQuality runId="run" readRevision={1} />))
    expect(read).toHaveBeenCalledTimes(32)
    await act(async () => root.render(<ResearchQuality runId="run" visible={false} readRevision={1} />))
    await act(async () => { vi.advanceTimersByTime(60_000) })
    expect(read).toHaveBeenCalledTimes(32)
    expect(element.textContent).toBe('')
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('shows missing historical qualification explicitly and never calls a research command', async () => {
  const read = vi.spyOn(researchQualityApi, 'read').mockResolvedValue(unavailable('old'))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="old" />))
    expect(read).toHaveBeenCalledTimes(1)
    expect(element.textContent).toContain('暂不能补认当前资格')
    expect(element.textContent).not.toContain('研究质量门已通过')
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('clears the prior run on read failure and keeps qualification unconfirmed', async () => {
  vi.spyOn(researchQualityApi, 'read').mockResolvedValueOnce(unavailable('old')).mockRejectedValue(new Error('original damaged'))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="old" />))
    await act(async () => root.render(<ResearchQuality runId="new" />))
    expect(element.querySelector('[role="alert"]')?.textContent).toContain('无法确认结论资格')
    expect(element.textContent).not.toContain('这份历史研究')
    expect(element.textContent).not.toContain('研究质量门已通过')
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('shows a timeout as an unconfirmed read rather than failed original verification', async () => {
  vi.spyOn(researchQualityApi, 'read').mockRejectedValue(new ResearchQualityReadError('timeout'))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="old" />))
    expect(element.querySelector('[role="alert"]')?.textContent).toContain('读取质量原件超时，尚未确认核验结果')
    expect(element.textContent).not.toContain('暂未通过核验')
    expect(element.textContent).not.toContain('研究质量门已通过')
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('lets the user stop waiting, ignores a late reply, and explicitly read again', async () => {
  let finishRead!: (value: ResearchQualityView) => void
  const read = vi.spyOn(researchQualityApi, 'read').mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve }))
    .mockResolvedValueOnce(unavailable('old'))
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId="old" />))
    expect(element.querySelector('[role="status"]')?.textContent).toContain('正在读取并核对质量原件')
    const signal = read.mock.calls[0][1]!
    await act(async () => (Array.from(element.querySelectorAll('button')).find(button => button.textContent === '停止等待')!).click())
    expect(signal.aborted).toBe(true)
    expect(element.textContent).toContain('已停止等待，质量核验结果尚未确认')
    await act(async () => finishRead(unavailable('old')))
    expect(element.textContent).not.toContain('这份历史研究')
    expect(element.querySelector('[role="alert"]')).toBeNull()
    await act(async () => (Array.from(element.querySelectorAll('button')).find(button => button.textContent === '重新读取')!).click())
    expect(read).toHaveBeenCalledTimes(2)
    expect(element.textContent).toContain('暂不能补认当前资格')
  } finally { await act(async () => root.unmount()); element.remove() }
})

it('keeps actual old04 bytes readable and links the exact report to the configured HTTP attachment endpoint', async () => {
  const fixture = researchQualitySchema.parse(JSON.parse(readFileSync(resolve(
    process.cwd(), '../../artifacts/market-risk-implementation-20261007/B2/quality-pc-timeout10/fixtures/eth-quality-raw.json',
  ), 'utf8')))
  const raw = fixture.decision!.full_report_json
  const createUrl = vi.fn()
  const revokeUrl = vi.fn()
  const NativeURL = URL
  vi.stubGlobal('URL', class extends NativeURL {
    static createObjectURL = createUrl
    static revokeObjectURL = revokeUrl
  })
  const actualApiUrl = clientApi.apiUrl
  const downloadUrl = vi.spyOn(clientApi, 'apiUrl').mockImplementation(path => actualApiUrl(path, 'http://127.0.0.1:8047/'))
  vi.spyOn(researchQualityApi, 'read').mockResolvedValue(fixture)
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try {
    await act(async () => root.render(<ResearchQuality runId={fixture.run_id} />))
    expect(element.textContent).toContain('对应资产的日线趋势背景')
    expect(element.textContent).toContain('对应资产的衍生品仓位与拥挤程度')
    expect(element.textContent).toContain('关键市场数据仍未取得')
    expect(element.textContent).toContain('比特币日线')
    expect(element.textContent).not.toContain('market_regime_context')
    expect(element.textContent).not.toContain('derivatives_crowding')
    expect(element.textContent).not.toContain('The DSH round')
    expect(element.textContent).not.toContain('"field_statuses"')
    expect(element.querySelectorAll('pre')).toHaveLength(0)
    const originals = Array.from(element.querySelectorAll('details')).find(item => item.firstElementChild?.textContent === '查看完整原报告 JSON')!
    await act(async () => { originals.open = true; originals.dispatchEvent(new Event('toggle')) })
    expect(originals.querySelector('pre')?.textContent).toBe(raw)
    const link = Array.from(element.querySelectorAll('a')).find(item => item.textContent === '下载完整原报告')!
    expect(link.isConnected).toBe(true)
    expect(link.href).toBe(`http://127.0.0.1:8047/v1/research/runs/${fixture.run_id}/report/download`)
    expect(downloadUrl).toHaveBeenCalledWith(`/v1/research/runs/${fixture.run_id}/report/download`)
    expect(new NativeURL(link.href).search).toBe('')
    expect(link.download).toBe(`research-${fixture.run_id}.json`)
    expect(createUrl).not.toHaveBeenCalled()
    expect(revokeUrl).not.toHaveBeenCalled()
    expect(fixture.decision!.full_report_json).toBe(raw)
    await act(async () => root.render(<ResearchQuality runId="new-run" />))
    expect(element.querySelector('a[download]')).toBeNull()
  } finally { await act(async () => root.unmount()); element.remove() }
})

// These usage values exercise the public contract; they are not native usage receipts.
function usageQualityFixture() {
  return researchQualitySchema.parse(JSON.parse(readFileSync(resolve(process.cwd(),
    '../../artifacts/market-risk-implementation-20261007/B2/quality-pc-timeout10/fixtures/eth-quality-raw.json'), 'utf8')))
}

function completeUsage(runId: string): ProviderConversationUsageCensus {
  const proof = (outputId: string) => ({ output_id: outputId, role: 'provider-proof', schema_version: 'proof.v1',
    payload_hash: 'a'.repeat(64), recorded_at: '2026-10-08T00:00:00Z' })
  const dispatches: ProviderConversationUsageCensus['dispatches'] = [
    { generation: 1, root_session_id: 'root', execution_session_id: 'root', parent_session_id: null,
      dispatch_id: 'root-dispatch', provider: 'provider', model: 'model', input_ref: proof('root-input'), finish_ref: proof('root-finish'),
      finish_status: 'completed', usage_status: 'known', input_tokens: 100, output_tokens: 40, total_tokens: 150, missing_codes: [] },
    { generation: 1, root_session_id: 'root', execution_session_id: 'child', parent_session_id: 'root',
      dispatch_id: 'child-dispatch', provider: 'provider', model: 'model', input_ref: proof('child-input'), finish_ref: proof('child-finish'),
      finish_status: 'completed', usage_status: 'known', input_tokens: 200, output_tokens: 60, total_tokens: 270, missing_codes: [] },
  ]
  return { schema_version: 'research-provider-conversation-usage.v1', run_id: runId, as_of: '2026-10-08T00:00:00Z',
    scope: 'conversation_only', excluded_purposes: ['compaction', 'title'], coverage_status: 'complete', token_status: 'known',
    cost_status: 'unknown', expected_dispatches: 2, observed_dispatches: 2, root_dispatches: 1, child_dispatches: 1, covered_dispatches: 2,
    input_tokens: 300, output_tokens: 100, total_tokens: 420, cost_usd: null,
    missing_codes: ['provider_pricing_authority_unavailable'], missing_sessions: [], dispatches,
    source_refs: dispatches.flatMap(item => [item.input_ref, item.finish_ref!]), census_hash: 'b'.repeat(64),
    proof_scope: 'dsh_llm_generate_options', model_understanding_verified: false, budget_qualified: false, financial_qualified: false }
}

async function renderUsageFixture(view: ResearchQualityView, check: (element: HTMLDivElement) => void) {
  vi.spyOn(researchQualityApi, 'read').mockResolvedValue(view)
  const element = document.createElement('div'); document.body.append(element)
  const root = createRoot(element)
  try { await act(async () => root.render(<ResearchQuality runId={view.run_id} />)); check(element) }
  finally { await act(async () => root.unmount()); element.remove() }
}

it('usage keeps old missing or null ledgers compatible without inventing totals', async () => {
  const old = usageQualityFixture()
  const raw = old.decision!.full_report_json
  expect(researchQualitySchema.safeParse(old).success).toBe(true)
  expect(researchQualitySchema.safeParse({ ...old, usage: null }).success).toBe(true)
  expect(researchQualitySchema.safeParse({ ...unavailable(old.run_id), usage: null }).success).toBe(true)
  await renderUsageFixture(old, element => {
    expect(element.textContent).toContain('没有已保存的对话用量对账记录')
    expect(element.textContent).toContain('实际 Token 和费用保持未知')
    expect(element.textContent).not.toContain('对话 Token 总量0')
  })
  expect(old.decision!.full_report_json).toBe(raw)
})

it('usage displays complete conversation contract totals with separate unknown cost', async () => {
  const old = usageQualityFixture()
  const view = researchQualitySchema.parse({ ...old, usage: completeUsage(old.run_id) })
  await renderUsageFixture(view, element => {
    expect(element.textContent).toContain('不含上下文压缩和标题生成')
    expect(element.textContent).toContain('完整：已核对 2 / 2 次调用')
    expect(element.textContent).toContain('主研究 1 次，协作研究 1 次')
    expect(element.textContent).toContain('对话 Token 总量420')
    expect(element.textContent).toContain('输入 / 输出 Token300 / 100')
    expect(element.textContent).toContain('未知：缺少可信定价凭据')
    expect(element.textContent).toContain('不授予预算或交易资格')
  })
})

it('usage rejects false totals and cost authority while partial zero stays unknown', async () => {
  const old = usageQualityFixture()
  const known = completeUsage(old.run_id)
  const partial: ProviderConversationUsageCensus = { ...known, coverage_status: 'incomplete', token_status: 'unknown',
    expected_dispatches: 3, input_tokens: null, output_tokens: null, total_tokens: null,
    missing_codes: ['conversation_census_missing'], missing_sessions: ['missing-child'],
    dispatches: known.dispatches.map(item => ({ ...item, input_tokens: 0, output_tokens: 0, total_tokens: 0 })) }
  const view = researchQualitySchema.parse({ ...old, usage: partial })
  await renderUsageFixture(view, element => {
    expect(element.textContent).toContain('用量尚不完整：已核对 2 / 3 次调用')
    expect(element.textContent).toContain('对话 Token 总量未知')
    expect(element.textContent).toContain('已知子集不能作为本次研究总用量')
    expect(element.textContent).not.toContain('对话 Token 总量0')
    expect(element.textContent).not.toContain('费用0')
    expect(element.textContent).not.toContain('conversation_census_missing')
    expect(element.textContent).not.toContain('missing-child')
  })
  const invalid = [
    { ...partial, token_status: 'known', input_tokens: 0, output_tokens: 0, total_tokens: 0 },
    { ...partial, total_tokens: 0 }, { ...known, total_tokens: 400 }, { ...known, expected_dispatches: null },
    { ...known, covered_dispatches: 1 }, { ...known, run_id: 'other-run' },
    { ...known, cost_status: 'known', cost_usd: 0 }, { ...known, financial_qualified: true },
    { ...known, dispatches: [known.dispatches[0], known.dispatches[0]] },
    { ...known, dispatches: [{ ...known.dispatches[0], usage_status: 'unknown' }, known.dispatches[1]] },
    { ...known, source_refs: known.source_refs.slice(1) },
    { ...known, dispatches: [{ ...known.dispatches[0], finish_status: 'error' }, known.dispatches[1]] },
    { ...known, source_refs: [{ ...known.source_refs[0], payload_hash: 'c'.repeat(64) }, ...known.source_refs.slice(1)] },
  ]
  for (const usage of invalid) expect(researchQualitySchema.safeParse({ ...old, usage }).success).toBe(false)
  expect(researchQualitySchema.safeParse({ ...unavailable(old.run_id), usage: known }).success).toBe(false)
})
