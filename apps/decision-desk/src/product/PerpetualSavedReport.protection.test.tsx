// @vitest-environment jsdom
// Controlled post-reader presentation only; no new Run, publication, or evidence admission.
import { webcrypto } from 'node:crypto'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import wire from './__fixtures__/saved-probability-definitions-available.json'
import * as reportApi from '../api/perpetualSavedReport'
import { type SavedPerpetualReport } from '../api/perpetualSavedReport'
import { settingsApi } from '../api/decisionSettings'
import { canonicalDecisionBody as canonical, decisionBodyHash as hash } from '../api/decisionOriginals'
import { PerpetualSavedReportBoundary } from './PerpetualSavedReport'

Object.defineProperty(globalThis, 'crypto', { value: webcrypto, configurable: true })
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
let saved: SavedPerpetualReport
beforeAll(async () => {
  vi.spyOn(settingsApi, 'session').mockReturnValue(null)
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(wire)))
  const value = await reportApi.readSavedPerpetualReport(wire.run_id)
  if (!value) throw new Error('Existing controlled saved report was not applicable')
  saved = value
  vi.restoreAllMocks()
})
afterEach(() => vi.restoreAllMocks())

const reference = { ref: 'controlled-existing-quote', hash: 'a'.repeat(64) }
const instrument = { ref: 'controlled-contract', hash: 'b'.repeat(64) }
function declaration() {
  return { schema_version: 'perpetual-protection-declaration.v1', candidate_id: 'controlled-open',
    instrument_id: 'okx:BTC-USDT-SWAP', instrument_ref: instrument,
    reference: { price_type: 'trade', evidence_ref: reference, value: '75591.1',
      provider_observed_at: '2026-11-06T06:03:10.242Z', received_at: '2026-11-06T06:03:05.577135Z',
      declared_max_age_seconds: 37, age_rationale: '作者认为37秒适合本次研究；仍待独审。' },
    stop_loss: '74835.2', take_profit: '77102.9',
    distances: { stop_loss_fraction: '0.01', take_profit_fraction: '0.02',
      rationale: '受控距离依据正文，不代表已核经济合理性。', basis_refs: [reference] },
    narrative: '作者的时间退出、失效与适用范围。' }
}

async function presentation(statement: string, role: 'exit_policy' | 'basis' = 'exit_policy') {
  const value = structuredClone(saved)
  const candidate = reportApi.primarySavedPerpetualSynthesis(value.payload.perpetual_synthesis.synthesis).candidate_set.candidates[0]
  candidate.candidate_id = 'controlled-open'
  const assumption = { schema_version: 'decision-model-assumption.v1', assumption_id: 'controlled-protection',
    role, statement, evidence_refs: [reference] }
  const digest = await hash(assumption), ref = { ref: 'decision_model_assumption_' + digest, hash: digest }
  if (role === 'exit_policy') candidate.exit_ref = ref
  else candidate.basis_refs = [ref]
  value.candidate_definitions = { schema_version: 'perpetual-candidate-definitions.v1',
    binding: { ...value.probability_definitions.binding, prepare_emission_ref: null },
    definitions: [{ role, definition_ref: ref, kind: 'declared_assumption', body_json: canonical(assumption) }] }
  return value
}

async function render(statement: string, role: 'exit_policy' | 'basis' = 'exit_policy') {
  const report = await presentation(statement, role), before = JSON.stringify(report)
  vi.spyOn(settingsApi, 'session').mockReturnValue(null)
  vi.spyOn(reportApi, 'readSavedPerpetualReport').mockResolvedValue(report)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<PerpetualSavedReportBoundary runId={report.run_id}>{null}</PerpetualSavedReportBoundary>))
  const label = role === 'exit_policy' ? '保护与退出原文' : '适用、持仓与失效依据原文'
  const paragraph = host.querySelector(`[aria-label="${label}"] p`)!
  expect(paragraph).not.toBeNull()
  return { host, report, before, text: paragraph.textContent ?? '', close: async () => {
    expect(JSON.stringify(report)).toBe(before)
    await act(async () => root.unmount())
  } }
}

it('shows the recognized author declaration as readable saved text without altering any original', async () => {
  const statement = canonical(declaration()), view = await render(statement)
  try {
    expect(view.text).toContain('作者声明，原件与独立审查仍须核对')
    expect(view.text).toContain('参考价格类型：成交价（trade）')
    expect(view.text).toContain('作者参考价格：75591.1')
    expect(view.text).toContain('提供方原始时点：2026-11-06T06:03:10.242Z')
    expect(view.text).toContain('本地接收时点：2026-11-06T06:03:05.577135Z')
    expect(view.text).toContain('作者声明的最大年龄：37 秒')
    expect(view.text).toContain('止损价：74835.2')
    expect(view.text).toContain('止盈价：77102.9')
    expect(view.text).toContain('止损距离比例原值：0.01')
    expect(view.text).toContain('止盈距离比例原值：0.02')
    expect(view.text).toContain(declaration().distances.rationale)
    expect(view.text).toContain(declaration().reference.age_rationale)
    expect(view.text).toContain(declaration().narrative)
    expect(view.text).toContain(reference.ref)
    expect(view.text).not.toContain('"schema_version"')
    expect(view.report.candidate_definitions!.definitions[0].body_json).toContain(JSON.stringify(statement))
  } finally { await view.close() }
})

it('preserves legacy prose byte-for-byte in the existing paragraph', async () => {
  const statement = '  原保护与退出说明。\n保留空白、作者措辞与未知。  '
  const view = await render(statement)
  try { expect(view.text).toBe(statement) } finally { await view.close() }
})

it('keeps the same codec raw when the saved definition role is not exit_policy', async () => {
  const statement = canonical(declaration()), view = await render(statement, 'basis')
  try { expect(view.text).toBe(statement) } finally { await view.close() }
})

it.each(['trade', 'mark', 'index'] as const)('labels author %s prices without promoting them to verified values', async price_type => {
  const value = declaration(); value.reference.price_type = price_type
  value.stop_loss = '80000'; value.take_profit = '70000'
  const view = await render(canonical(value))
  try {
    expect(view.text).toContain({ trade: '成交价（trade）', mark: '标记价格（mark）', index: '指数价格（index）' }[price_type])
    expect(view.text).toContain('止损价：80000')
    expect(view.text).toContain('止盈价：70000')
    expect(view.text).toContain('作者声明，原件与独立审查仍须核对')
    expect(view.text).not.toContain('新鲜度已通过')
    expect(view.text).not.toContain('距离计算通过')
  } finally { await view.close() }
})

it.each([
  ['unknown schema', (v: any) => { v.schema_version = 'future-protection.v2' }],
  ['missing age', (v: any) => { delete v.reference.declared_max_age_seconds }],
  ['missing reason', (v: any) => { delete v.distances.rationale }],
  ['missing SL', (v: any) => { delete v.stop_loss }],
  ['wrong numeric type', (v: any) => { v.reference.value = 75591.1 }],
  ['unknown price type', (v: any) => { v.reference.price_type = 'spot' }],
  ['zero fraction', (v: any) => { v.distances.stop_loss_fraction = '0' }],
  ['extra key', (v: any) => { v.verified = true }],
] as const)('preserves raw text for %s without inventing a value or pass', async (_name, mutate) => {
  const value = declaration(); mutate(value)
  const statement = canonical(value), view = await render(statement)
  try { expect(view.text).toBe(statement) } finally { await view.close() }
})

it.each(['{not valid JSON', '{"schema_version":"perpetual-protection-declaration.v1"}',
  canonical(declaration()).replace('"stop_loss":"74835.2"', '"stop_loss":"74835.2","stop_loss":"70000"'),
  JSON.stringify(declaration(), null, 2)])('keeps malformed or noncanonical declaration text exactly', async statement => {
  const view = await render(statement)
  try { expect(view.text).toBe(statement) } finally { await view.close() }
})
