// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { RiskAlertRecheck } from './RiskAlertRecheck'
import * as api from '../api/riskAlertRecheck'
import { ApiRequestError } from '../api/client'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const at = '2026-10-12T00:00:00+00:00'
const state: api.RecheckState = {
  schema_version: 'risk-alert-recheck-state.v1', alert_id: 'original-alert', scope_id: 'btc-scope', instrument: 'BTC-USDT',
  observed_at: at, original_triggered_at: '2026-10-08T00:00:00+00:00', original_resolved_at: '2026-10-08T00:02:00+00:00',
  original_request_id: 'original-failed-request', head_hash: 'a'.repeat(64), eligible: true, reason_code: null,
  capacity: {}, receipt: null, research_request: null, timeline: [], scope_preparation_required_on_claim: true,
}
let root: Root
let container: HTMLDivElement
async function mount(scopeId = 'btc-scope') {
  container = document.createElement('div'); document.body.append(container); root = createRoot(container)
  await act(async () => root.render(<RiskAlertRecheck alertId="original-alert" scopeId={scopeId} onNavigate={vi.fn()} />))
}
async function click(text: string) {
  const button = [...container.querySelectorAll('button')].find(b => b.textContent === text)!
  expect(button).toBeTruthy()
  await act(async () => button.click())
}
afterEach(async () => {
  if (root) await act(async () => root.unmount())
  container?.remove(); localStorage.clear(); vi.restoreAllMocks()
})

it('does not POST on mount or read, preserves unknown original key and checks receipt before same-key retry', async () => {
  const load = vi.spyOn(api.riskAlertRecheckApi, 'state').mockResolvedValue(state)
  const submit = vi.spyOn(api.riskAlertRecheckApi, 'accept').mockRejectedValue(new Error('network'))
  const get = vi.spyOn(api.riskAlertRecheckApi, 'receipt').mockResolvedValue(null)
  await mount()
  expect(submit).not.toHaveBeenCalled(); expect(load).not.toHaveBeenCalled()
  await click('核对历史事件补查条件')
  expect(submit).not.toHaveBeenCalled()
  await click('提交一次历史事件补查')
  expect(submit).toHaveBeenCalledTimes(1)
  const original = submit.mock.calls[0][2]
  expect(api.readRecheckIntent('original-alert', 'btc-scope')).toEqual(original)
  expect(container.textContent).toContain('提交结果尚未确认')
  await click('核对原补查回执')
  expect(get).toHaveBeenCalledWith('original-alert', 'btc-scope', original)
  await click('按原请求补查这次历史事件')
  expect(submit).toHaveBeenCalledTimes(2)
  expect(submit.mock.calls[1][2]).toEqual(original)
})

it('fresh head change disables unknown original-key replay and never chooses a new key', async () => {
  const original = { request_id: 'unknown-original-key', expected_head_hash: state.head_hash }
  api.saveRecheckIntent('original-alert', 'btc-scope', original)
  vi.spyOn(api.riskAlertRecheckApi, 'receipt').mockResolvedValue(null)
  vi.spyOn(api.riskAlertRecheckApi, 'state').mockResolvedValue({ ...state, head_hash: 'b'.repeat(64) })
  const submit = vi.spyOn(api.riskAlertRecheckApi, 'accept')
  await mount(); await click('核对原补查回执')
  const button = [...container.querySelectorAll('button')].find(b => b.textContent === '按原请求补查这次历史事件')!
  expect(button.disabled).toBe(true)
  expect(submit).not.toHaveBeenCalled()
  expect(api.readRecheckIntent('original-alert', 'btc-scope')).toEqual(original)
})

it('only explicit GET 404 plus changed fresh eligible head permits a new key and preserves the old unaccepted record', async () => {
  const scope = 'changed-head-scope'
  vi.spyOn(api.riskAlertRecheckApi, 'state').mockResolvedValue({ ...state, scope_id: scope })
  const submit = vi.spyOn(api.riskAlertRecheckApi, 'accept').mockRejectedValue(new ApiRequestError('risk_alert_recheck_head_changed', 'http', 409))
  const get = vi.spyOn(api.riskAlertRecheckApi, 'receipt').mockResolvedValue(null)
  await mount(scope); await click('核对历史事件补查条件'); await click('提交一次历史事件补查')
  const old = submit.mock.calls[0][2]
  vi.mocked(api.riskAlertRecheckApi.state).mockResolvedValue({ ...state, scope_id: scope, head_hash: 'c'.repeat(64) })
  await click('核对原补查回执')
  expect(submit).toHaveBeenCalledTimes(1)
  await click('按新条件补查并保留原未受理记录')
  expect(get).toHaveBeenCalledWith('original-alert', scope, old)
  expect(submit).toHaveBeenCalledTimes(2)
  const next = submit.mock.calls[1][2]
  expect(next.request_id).not.toBe(old.request_id)
  expect(next.expected_head_hash).toBe('c'.repeat(64))
  const archivedKey = Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i)!).find(k => k.endsWith(`:unaccepted:${old.request_id}`))!
  expect(JSON.parse(localStorage.getItem(archivedKey)!).command).toEqual(old)
  expect(api.readRecheckIntent('original-alert', scope)).toEqual(next)
})

it('a failed original receipt GET keeps the original key locked even if fresh head has changed', async () => {
  const original = { request_id: 'still-unknown-key', expected_head_hash: state.head_hash }
  api.saveRecheckIntent('original-alert', 'btc-scope', original)
  vi.spyOn(api.riskAlertRecheckApi, 'receipt').mockRejectedValue(new Error('network'))
  vi.spyOn(api.riskAlertRecheckApi, 'state').mockResolvedValue({ ...state, head_hash: 'd'.repeat(64) })
  const submit = vi.spyOn(api.riskAlertRecheckApi, 'accept')
  await mount(); await click('核对历史事件补查条件'); await click('核对原补查回执')
  expect(container.textContent).not.toContain('按新条件补查并保留原未受理记录')
  expect(submit).not.toHaveBeenCalled()
  expect(api.readRecheckIntent('original-alert', 'btc-scope')).toEqual(original)
})
