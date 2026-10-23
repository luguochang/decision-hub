import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import ResearchStatus from './ResearchStatus'
import type { ResearchProgress } from '../api/research'

const progress: ResearchProgress = {
  request_id: 'b7e1e4da-4c48-4ad2-82df-78f9d721456a', symbol: 'BTC-USDT-PERP', horizon: '4h',
  status: 'waiting', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
  error_code: null, error_reason: 'stage_handler_missing', report_id: null,
  run: { run_id: 'b7e1e4da-4c48-4ad2-82df-78f9d721456a', state: 'running', stage: 'forecast',
    last_active_stage: 'forecast', as_of: '2026-01-01T01:00:00Z', updated_at: '2026-01-01T01:00:00Z', error_code: null },
}

describe('真实研究进度', () => {
  it.each(['BTC-USDT-PERP', 'ETH-USDT-PERP'] as const)('24h进度标签来自%s原请求，收取和研究阶段均不误标4h', symbol => {
    for (const run of [null, progress.run]) {
      const html = renderToStaticMarkup(<ResearchStatus progress={{ ...progress, symbol, horizon: '24h', status: 'active', error_reason: null, run }} />)
      expect(html).toContain(`${symbol.slice(0, 3)} · 24h</span>`)
      expect(html).not.toContain(`${symbol.slice(0, 3)} · 4h</span>`)
      expect(html).toContain(progress.request_id)
    }
    const old = renderToStaticMarkup(<ResearchStatus progress={{ ...progress, symbol }} />)
    expect(old).toContain(`${symbol.slice(0, 3)} · 4h</span>`)
  })
  it('仅可读取的真实终态报告显示阅读链接', () => {
    const id = 'report-' + 'a'.repeat(64)
    const published: ResearchProgress = { ...progress, status: 'settled', error_reason: null, report_id: id,
      run: { ...progress.run!, state: 'published', stage: 'done' } }
    expect(renderToStaticMarkup(<ResearchStatus progress={published} />)).toContain(`href="/reports/${id}"`)
    expect(renderToStaticMarkup(<ResearchStatus progress={published} />)).toContain('阅读研究报告')
    expect(renderToStaticMarkup(<ResearchStatus progress={{ ...published, run: { ...published.run!, stage: 'evidence' } }} />)).not.toContain('href=')
  })
  it('展示实际阶段、北京时间与等待，不编造报告或百分比', () => {
    const html = renderToStaticMarkup(<ResearchStatus progress={progress} />)
    expect(html).toContain('等待阶段能力')
    expect(html).toContain('概率预测')
    expect(html).toContain('2026/01/01 09:00:00')
    expect(html).toContain('尚无可读取的报告')
    expect(html).not.toContain('%')
    expect(html).not.toContain('href=')
  })

  it('收取失败展示失败码，不冒充研究已经完成', () => {
    const html = renderToStaticMarkup(<ResearchStatus progress={{ ...progress, run: null,
      status: 'settled', error_code: 'feature_not_found', error_reason: 'input_collection_failed' }} />)
    expect(html).toContain('研究未完成')
    expect(html).toContain('feature_not_found')
    expect(html).toContain('输入收取失败')
  })

  it('真实取消带失败码时仍明确展示取消', () => {
    const html = renderToStaticMarkup(<ResearchStatus progress={{ ...progress,
      status: 'settled', error_code: 'dsh_session_cancelled', error_reason: 'research_cancelled',
      run: { ...progress.run!, state: 'cancelled', error_code: 'dsh_session_cancelled' } }} />)
    expect(html).toContain('<h3>研究已取消</h3>')
    expect(html).not.toContain('<h3>研究未完成</h3>')
  })
})
