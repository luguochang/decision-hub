// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'
import { researchRunDetailViewSchema } from '../api/schemas'
import { api } from '../api/client'
import type { ResearchRunDetailView } from '../api/types'
import { ResearchProgressPage, researchTaskScene, researchTitle } from './ResearchProgressPage'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const detail = (status: string, artifact: string | null = null) => ({ run: { run_id: 'run-live', event_title: 'BTC 最新操作建议 · 美元与资金流', status, stage: status === 'researching' ? 'acquiring_evidence' : 'done', artifact_id: artifact, updated_at: '2026-09-29T03:00:00Z' }, evidence: [{}, {}], total_tool_calls: 4 }) as ResearchRunDetailView
async function settle() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) }) }

describe('live research progress', () => {
  it.each([
    ['running', false, 'queued'], ['researching', false, 'queued'], ['admitted', false, 'queued'],
    ['cancelled', false, 'failed'], ['failed', false, 'failed'], ['completed', false, 'queued'],
    ['research_only', true, 'report'], ['rejected', true, 'report'],
  ])('opens the appropriate task destination for %s with report %s', (status, report, scene) => {
    expect(researchTaskScene(String(status), Boolean(report))).toBe(scene)
  })

  it('does not present cached active state as current after a refresh fails and can reconnect', async () => {
    const read = vi.spyOn(api, 'researchRun').mockResolvedValueOnce(detail('researching')).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(detail('completed', 'saved'))
    const container = document.createElement('div'); document.body.append(container)
    const root = createRoot(container); const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const navigate = vi.fn()
    try {
      await act(async () => root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-live" back="#/studies?study=parent" onNavigate={navigate} /></QueryClientProvider>))
      await settle()
      await act(async () => [...container.querySelectorAll('button')].find(button => button.textContent === '刷新进度')!.click())
      await settle()
      expect(container.querySelector('h1')?.textContent).toBe('最新进度暂时无法确认')
      expect(container.textContent).not.toContain('系统正在核查来源')
      expect(container.textContent).toContain('最近一次读取的任务记录')
      await act(async () => [...container.querySelectorAll('button')].find(button => button.textContent === '重新连接')!.click())
      await settle()
      expect(container.textContent).toContain('研究结果已保存')
      await act(async () => [...container.querySelectorAll('button')].find(button => button.textContent === '阅读研究报告')!.click())
      expect(navigate).toHaveBeenCalledWith('report', { run: 'run-live', back: '#/studies?study=parent' })
      expect(read).toHaveBeenCalledTimes(3)
    } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
  })

  it('polls the saved task and exposes its report once it finishes without resubmitting', async () => {
    const read = vi.spyOn(api, 'researchRun').mockResolvedValueOnce(detail('researching')).mockResolvedValue(detail('research_only', 'art-live'))
    const submit = vi.spyOn(api, 'submitResearch')
    const container = document.createElement('div'); document.body.append(container)
    const root = createRoot(container); const client = new QueryClient(); const navigate = vi.fn()
    try {
      await act(async () => { root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-live" onNavigate={navigate} /></QueryClientProvider>) })
      await settle()
      expect(container.textContent).toContain('正在收集并核对证据')
      expect(container.textContent).toContain('美元与资金流')
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 3100)) })
      await settle()
      expect(read).toHaveBeenCalledTimes(2)
      expect(container.textContent).toContain('研究结果已保存')
      const report = [...container.querySelectorAll('button')].find(button => button.textContent === '阅读研究报告')!
      await act(async () => { report.click() })
      expect(navigate).toHaveBeenCalledWith('report', { run: 'run-live' })
      expect(submit).not.toHaveBeenCalled()
    } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
  })

  it('keeps a failed task visibly failed and routes to its recovery record', async () => {
    vi.spyOn(api, 'researchRun').mockResolvedValue(detail('failed'))
    const container = document.createElement('div'); document.body.append(container)
    const root = createRoot(container); const client = new QueryClient(); const navigate = vi.fn()
    try {
      await act(async () => root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-live" onNavigate={navigate} /></QueryClientProvider>))
      await settle()
      expect(container.textContent).toContain('本次研究未完成')
      expect(container.textContent).not.toContain('研究结果已保存')
      await act(async () => { [...container.querySelectorAll('button')].find(button => button.textContent === '查看原因与恢复')!.click() })
      expect(navigate).toHaveBeenCalledWith('failed', { run: 'run-live' })
    } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
  })

  it('preserves the actual topic instead of assigning every task the same label', () => {
    expect(researchTitle(detail('completed').run, '美元与资金流')).toBe('美元与资金流')
    expect(researchTitle({ event_title: 'BTC 最新操作建议' }, '')).toBe('BTC 与宏观快照研究')
    const custom = 'BTC 最新操作建议 · 用户自定义标题'
    expect(researchTitle({ event_title: custom }, null)).toBe(custom)
  })
})


it('keeps the full saved focus accessible without using it as a giant heading', async () => {
  const value = detail('completed', 'saved')
  value.research_focus = '关注第一段\n' + '公开来源核查、'.repeat(30) + '最后的失效条件'
  value.run.event_title = 'BTC 最新操作建议 · ' + value.research_focus.slice(0, 60) + '...'
  vi.spyOn(api, 'researchRun').mockResolvedValue(value)
  const container = document.createElement('div'); document.body.append(container)
  const root = createRoot(container); const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-live" onNavigate={vi.fn()} /></QueryClientProvider>))
    await settle()
    expect(Array.from(container.querySelector('h2')!.textContent!).length).toBeLessThanOrEqual(36)
    expect(container.querySelector('details')?.open).toBe(false)
    expect(container.querySelector('details p')?.textContent).toBe(value.research_focus)
    expect(container.querySelector('summary')?.textContent).toBe('查看研究关注点')
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
})

function preparationWaitingDetail() {
  const at = '2026-10-02T07:00:00Z', runId = 'run-pending'
  const summary = '执行准备尚未确认，原任务与材料保留；等待原租约到期后核对检查点恢复。'
  const error = { error_code: 'research_method_binding_failed', origin: 'orchestration', cause_code: 'cancellation_projection_wait_elapsed', capability_id: null, tool_call_id: null, retryable: true, deadline_ms: 1000, provider_attempts: [] }
  return researchRunDetailViewSchema.parse({
    schema_version: 'research-run-detail-view.v1',
    run: { schema_version: 'research-run-view.v2', run_id: runId, event_id: 'event-pending', event_title: '原研究关注点', admission_origin: 'manual', priority: 'normal', status: 'researching', stage: 'planning', runtime_id: 'dsh-web', profile_ref: null, current_round: 0, budget: null, coverage: null, current_action: summary, stop_reason: null, failure: error, latest_sequence_no: 4, artifact_id: null, available_at: null, parent_run_id: null, created_at: at, updated_at: at },
    research_focus: null, trigger_snapshot: null, decision_snapshot: null, evidence: [], rounds: [], causal_case: null, horizons: [],
    trace: [{ schema_version: 'research-trace-event.v1', run_id: runId, research_session_id: `product:${runId}`, sequence_no: 4, event_type: 'session_stopped', occurred_at: at, stage: 'planning', summary, reference_type: 'run', reference_id: runId, status: 'running', error_code: error.error_code, error }],
    action_summary: { schema_version: 'research-action-summary.v1', recommendation: 'unavailable', headline: '研究进行中，暂不能形成判断', rationale: '原运行记录等待核对。', reliability: 'unavailable', trade_authorized: false, artifact_status: 'pending', data_status: 'insufficient', accepted_evidence_count: 0, stale_evidence_count: 0, rejected_evidence_count: 0, blocking_gap_ids: [], warning_codes: [error.error_code], supporting_evidence_refs: [], next_review_at: null },
    process_steps: [{ step_id: 'step-plan', order: 1, kind: 'plan', label: '制定研究计划', status: 'running', objective: '核对原任务', outcome: '等待恢复核对', evidence_refs: [], tool_call_refs: [], warning_codes: [], occurred_at: at }],
    total_tool_calls: 0, total_subagents: 0, total_tokens: null, estimated_cost_usd: null, scheduled_recheck_at: null,
  })
}

it('presents preparation waiting on progress without promising report generation or resubmitting', async () => {
  const sample = preparationWaitingDetail(), read = vi.spyOn(api, 'researchRun').mockResolvedValue(sample), submit = vi.spyOn(api, 'submitResearch')
  const container = document.createElement('div'); document.body.append(container)
  const root = createRoot(container), client = new QueryClient({ defaultOptions: { queries: { retry: false } } }), navigate = vi.fn()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-pending" back="#/runs?status=researching" onNavigate={navigate} /></QueryClientProvider>))
    await settle()
    expect(container.querySelector('h1')?.textContent).toBe('等待恢复核对')
    expect(container.querySelector('.product-hero')?.textContent).toContain('等待原租约到期后核对检查点恢复')
    expect(container.querySelector('.product-hero')?.textContent).not.toContain('生成报告')
    await act(async () => [...container.querySelectorAll('button')].find(button => button.textContent === '查看已收集的证据')!.click())
    expect(navigate).toHaveBeenCalledWith('report', { run: 'run-pending', focus: 'sources', back: '#/runs?status=researching' })
    expect(read).toHaveBeenCalledTimes(1); expect(submit).not.toHaveBeenCalled()
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
})

it('does not claim current preparation waiting from cached progress after a refresh error', async () => {
  const sample = preparationWaitingDetail(), read = vi.spyOn(api, 'researchRun').mockResolvedValueOnce(sample).mockRejectedValue(new Error('controlled offline'))
  const submit = vi.spyOn(api, 'submitResearch'), container = document.createElement('div'); document.body.append(container)
  const root = createRoot(container), client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><ResearchProgressPage runId="run-pending" onNavigate={vi.fn()} /></QueryClientProvider>)); await settle()
    expect(container.querySelector('h1')?.textContent).toBe('等待恢复核对')
    await act(async () => [...container.querySelectorAll('button')].find(button => button.textContent === '刷新进度')!.click()); await settle()
    expect(container.querySelector('h1')?.textContent).toBe('最新进度暂时无法确认')
    expect(container.querySelector('.product-hero')?.textContent).toContain('最近一次读取的任务记录')
    expect(container.querySelector('.product-hero')?.textContent).not.toContain('等待原租约到期')
    expect(read).toHaveBeenCalledTimes(2); expect(submit).not.toHaveBeenCalled()
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); vi.restoreAllMocks() }
})
