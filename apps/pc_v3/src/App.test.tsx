// 入口接通真实研究与报告读取，其余后续页面保留实际能力说明。
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import App from './App'
import ResearchPage from './pages/ResearchPage'
import ReportPage from './pages/ReportPage'
import PaperPage from './pages/PaperPage'
import ReviewPage from './pages/ReviewPage'

describe('PC 前端入口', () => {
  it('显示产品名称与可操作的研究表单', () => {
    const html = renderToStaticMarkup(<App />)

    expect(html).toContain('<h1>Decision Hub v3</h1>')
    expect(html).toContain('发起研究')
    expect(html).toContain('BTC / USDT 永续')
    expect(html).toContain('ETH / USDT 永续')
    expect(html).toContain('4 小时')
    expect(html).not.toContain('PC 前端占位页面')
  })

  it('研究发起页有中文标题、参数标签与真实进度说明', () => {
    const html = renderToStaticMarkup(<ResearchPage />)
    expect(html).toContain('<h1>研究发起</h1>')
    expect(html).toContain('交易标的')
    expect(html).toContain('研究期限')
    expect(html).toContain('实际进度')
    expect(html).not.toContain('第二阶段实现。')
  })

  it.each([
    ['模拟交易操作', PaperPage, '第六阶段实现。'],
    ['复盘中心', ReviewPage, '第七阶段实现。'],
  ] as const)('渲染 %s 的中文占位内容', (heading, Page, description) => {
    const html = renderToStaticMarkup(<Page />)

    expect(html).toContain(`<h1>${heading}</h1>`)
    expect(html).toContain(description)
  })

  it('报告URL可直接打开且SSR保持真实加载状态，缺ID不冒充报告', () => {
    const id = 'report-' + 'a'.repeat(64)
    const html = renderToStaticMarkup(<App path={`/reports/${id}`} />)
    expect(html).toContain('正在读取研究报告')
    expect(html).toContain('返回研究工作台')
    expect(html).not.toContain('发起研究</button>')
    const missing = renderToStaticMarkup(<ReportPage />)
    expect(missing).toContain('报告链接无效')
    expect(missing).not.toContain('第二阶段实现。')
  })
})
