// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'
import type { Positioning } from '../api/perpetualForecastBasis'
import { PositioningSummary, ProbabilityComparison } from './PositioningSummary'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const value: Positioning = { status: 'qualified', model_version: 'm1', probabilities: { up: 0.6, neutral: 0.2, down: 0.2 },
  crowding: { long: 0.9, short: 0.8 }, tail: { up_3pct: null, down_3pct: 0.1, up_5pct: null, down_5pct: 0 },
  as_of: '2026-11-01T00:00:00Z', input_sha256: 'a'.repeat(64), state: 'A', reason: null }
async function render(node: React.ReactNode, verify: (host: HTMLDivElement) => void) {
  const host = document.createElement('div'), root = createRoot(host)
  try { await act(async () => root.render(node)); verify(host) } finally { await act(async () => root.unmount()) }
}
it('两条拥挤度独立显示90/80分位，尾部null未知且真实0正常显示', async () => {
  await render(<PositioningSummary value={value} frozenAt={value.as_of} />, host => {
    expect(Array.from(host.querySelectorAll('[role="meter"]')).map(node => node.getAttribute('aria-valuenow'))).toEqual(['90', '80'])
    expect(Array.from(host.querySelectorAll('.signal-tail strong')).map(node => node.textContent)).toEqual(['未知', '10%', '未知', '0%'])
    expect(host.textContent).toContain('研究冻结时间'); expect(host.textContent).toContain('多头拥挤')
  })
})
it.each(['qualified', 'not_qualified', 'unavailable'] as const)('三列使用独立的条件模型及最终研究值：%s', async status => {
  await render(<ProbabilityComparison baseline={[{ outcome_id: 'up', value: '0.4' }]} final={[{ outcome_id: 'up', value: '0.7' }]}
    positioning={{ ...value, status, reference_probabilities: status === 'not_qualified' ? { up: 0.5, neutral: 0.3, down: 0.2 } : null }} />, host => {
    expect(Array.from(host.querySelectorAll('tbody tr:first-child td')).map(node => node.textContent)).toEqual(['40%', '60%', '70%'])
    expect(host.textContent).toContain(status === 'qualified' ? '已通过验证' : status === 'not_qualified' ? '已回退基准率' : '不可用')
    if (status === 'not_qualified') expect(host.textContent).toContain('仅供参考')
  })
})
it('旧响应无positioning保持条件概率未知，不复制最终值', async () => {
  await render(<ProbabilityComparison final={[{ outcome_id: 'up', value: '0.7' }]} />, host => {
    expect(Array.from(host.querySelectorAll('tbody tr:first-child td')).map(node => node.textContent)).toEqual(['未知', '未知', '70%'])
    expect(host.textContent).toContain('未接入')
  })
})
it('已合格材料的ok原因不会被翻译成条件不足', async () => {
  await render(<ProbabilityComparison positioning={{ ...value, reason: 'ok' }} />, host => {
    expect(host.textContent).toContain('已通过验证'); expect(host.textContent).not.toContain('条件不足')
  })
})
it.each(['not_qualified', 'unavailable'] as const)('未资格或缺输入的尾部值明确标成冻结历史基准频率：%s', async status => {
  await render(<PositioningSummary value={{ ...value, status }} />, host => {
    expect(host.textContent).toContain('冻结历史基准路径触及频率')
    expect(host.textContent).toContain('不等于当前状态触发概率')
    expect(host.textContent).toContain('10%')
  })
})
it('正常none状态明确显示为已观测条件正常', async () => {
  await render(<PositioningSummary value={{ ...value, state: 'none' }} />, host => {
    expect(host.textContent).toContain('已观测条件正常')
    expect(host.textContent).not.toContain('状态待核对')
  })
})
it('中文reason直接可读，不被当作内部英文错误隐藏', async () => {
  const reason = '训练月份不足，不能使用条件模型'
  await render(<ProbabilityComparison positioning={{ ...value, status: 'unavailable', reason }} />, host => {
    expect(Array.from(host.querySelectorAll('p')).some(node => node.textContent === reason)).toBe(true)
    expect(host.textContent).not.toContain('资格或输入条件不足，具体原因见原件')
  })
})
