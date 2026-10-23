import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { parseReport } from './report'
import { reportFixture, reportIdFixture as id } from './reportFixture'
import { activationReportFixture } from './reportActivationFixture'
import ReportContent from '../components/reportContent'

function changed(path: string, value: unknown): unknown {
  const raw = activationReportFixture(), names = path.split('.')
  let current = raw
  for (const name of names.slice(0, -1)) current = current[name] as Record<string, unknown>
  current[names.at(-1)!] = value
  return raw
}

describe('v4候选激活契约', () => {
  it.each(['4h', '24h', '72h'] as const)('严格读取%s候选，两侧和实际入场均待核验', horizon => {
    const result = parseReport(activationReportFixture(horizon), id)
    const activation = result.plan.activation!
    expect(result.plan.schema_version).toBe(4)
    expect(activation.execution_authorized).toBe(false)
    expect(activation.selected_candidate).toBe('short')
    expect(activation.sides.map(side => side.side)).toEqual(['long', 'short'])
    expect(activation.sides.every(side => side.state === 'unactivated' && !side.price_trigger_authorizes)).toBe(true)
    expect(activation.recheck_requirements.every(item => item.status === 'unverified')).toBe(true)
    expect(result.plan.forecast.probabilities).toEqual({ up: .37, down: .38, neutral: .25 })
  })
  it.each([
    ['plan.activation', undefined], ['plan.activation', null],
    ['plan.activation.execution_authorized', true], ['plan.activation.execution_authorized', 0],
    ['plan.activation.state', 'activated'], ['plan.activation.selected_candidate', 'long'],
    ['plan.activation.source_binding.inputs_sha256', '0'.repeat(64)],
    ['plan.activation.source_binding.forecast_sha256', '0'.repeat(64)],
    ['plan.activation.source_binding.costs_sha256', '0'.repeat(64)],
    ['plan.activation.source_binding.evidence_sha256', '0'.repeat(64)],
    ['plan.activation.selection_audit.calibrated', true],
    ['plan.activation.selection_audit.historical_point_in_time', true],
    ['plan.activation.selection_audit.directional_leaders', ['up']],
    ['plan.activation.selection_audit.probabilities.down', .4],
    ['plan.activation.selection_audit.target_net_return', 0.048975],
    ['plan.activation.selection_audit.shared_evidence_source_ids', ['source-2']],
    ['plan.activation.sides.0.price_trigger_authorizes', true],
    ['plan.activation.sides.0.release_requirements', []],
    ['plan.activation.sides.1.continue_watch', []],
    ['plan.activation.recheck_requirements.0.status', 'pass'],
    ['plan.activation.recheck_requirements.0.id', 'skip_actual_cost_check'],
    ['plan.activation.unknown_factors.0.knowledge', 'verified'],
    ['plan.activation.unknown_factors.3.effect', 'research_limitation'],
  ])('拒绝错误绑定、伪许可与丢失前置条件 %s', (path, value) => {
    expect(() => parseReport(changed(path as string, value), id)).toThrow('报告内容')
  })
  it('拒绝重复侧别和删除实际入场核验义务', () => {
    const raw = activationReportFixture(), plan = raw.plan as Record<string, unknown>
    const activation = plan.activation as Record<string, unknown>
    const sides = activation.sides as Record<string, unknown>[]
    sides[1] = structuredClone(sides[0])
    expect(() => parseReport(raw, id)).toThrow('报告内容')
    const missing = activationReportFixture(), a = (missing.plan as Record<string, unknown>).activation as Record<string, unknown>
    ;(a.recheck_requirements as unknown[]).pop()
    expect(() => parseReport(missing, id)).toThrow('报告内容')
  })
  it.each(['long', 'watch'])('拒绝完整伪造为%s但不符合程序选择的候选', selected => {
    const raw = activationReportFixture(), plan = raw.plan as Record<string, unknown>
    const activation = plan.activation as Record<string, unknown>
    plan.selected_side = selected
    activation.selected_candidate = selected
    for (const side of activation.sides as Record<string, unknown>[]) side.candidate_status = selected === 'watch' ? 'watch' : side.side === selected ? 'selected' : 'not_selected'
    if (selected === 'watch') {
      plan.watch_reasons = ['neutral_or_tied_direction']; plan.release_conditions = ['重新研究']
      ;(activation.selection_audit as Record<string, unknown>).target_net_return = null
    }
    expect(() => parseReport(raw, id)).toThrow('报告内容')
  })
  it.each([{ up: .3, down: .25, neutral: .45 }, { up: .4, down: .4, neutral: .2 }])('允许真实中性占优或并列时观望 %j', probabilities => {
    const raw = activationReportFixture(), plan = raw.plan as Record<string, unknown>
    const activation = plan.activation as Record<string, unknown>, audit = activation.selection_audit as Record<string, unknown>
    plan.selected_side = 'watch'; plan.watch_reasons = ['neutral_or_tied_direction']; plan.release_conditions = ['重新研究']
    activation.selected_candidate = 'watch'
    for (const side of activation.sides as Record<string, unknown>[]) side.candidate_status = 'watch'
    ;(plan.forecast as Record<string, unknown>).probabilities = { ...probabilities }
    audit.probabilities = { ...probabilities }; audit.target_net_return = null
    audit.directional_leaders = (['up', 'down', 'neutral'] as const).filter(key => probabilities[key] === Math.max(...Object.values(probabilities)))
    expect(parseReport(raw, id).plan.activation!.selected_candidate).toBe('watch')
  })
  it('极小正净值保持十进制原文，不经浮点下溢误判为零', () => {
    const raw = activationReportFixture(), plan = raw.plan as Record<string, unknown>
    const short = plan.short as Record<string, unknown>, activation = plan.activation as Record<string, unknown>
    ;(short.target_scenario as Record<string, unknown>).net_return = '1e-10000'
    ;(activation.selection_audit as Record<string, unknown>).target_net_return = '1e-10000'
    expect(parseReport(raw, id).plan.selected_side).toBe('short')
  })
  it('旧版本投影不增加默认activation字段，也不能混入v4许可', () => {
    const old = reportFixture()
    expect(parseReport(old, id).plan).not.toHaveProperty('activation')
    Object.assign(old.plan, { activation: (activationReportFixture().plan as Record<string, unknown>).activation })
    expect(() => parseReport(old, id)).toThrow('报告内容')
  })
  it('实际页面投影展示未激活、两侧前置条件、未知和变价重核', () => {
    const result = parseReport(activationReportFixture('72h'), id)
    const html = renderToStaticMarkup(<ReportContent report={result} />)
    for (const label of ['做空研究候选 · 未激活', '两侧激活前置条件', '继续观望', '解除与执行前置条件', '实际入场重核', '未核验', '执行阻断', '研究限制']) expect(html).toContain(label)
    for (const side of result.plan.activation!.sides) {
      for (const item of [...side.continue_watch, ...side.release_requirements]) expect(html).toContain(item.description)
    }
    for (const item of result.plan.activation!.recheck_requirements) expect(html).toContain(item.description)
    expect(html).not.toContain('PAPER 已激活')
  })
})
