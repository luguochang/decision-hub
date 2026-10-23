// 用途：验证 PC 入口与各页面的可见占位内容；T-001。
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import App from './App'
import ResearchPage from './pages/ResearchPage'
import ReportPage from './pages/ReportPage'
import PaperPage from './pages/PaperPage'
import ReviewPage from './pages/ReviewPage'

describe('PC 前端骨架', () => {
  it('显示产品名称和中文占位说明', () => {
    const html = renderToStaticMarkup(<App />)

    expect(html).toContain('<h1>Decision Hub v3</h1>')
    expect(html).toContain('PC 前端占位页面，功能将在后续阶段实现。')
  })

  it.each([
    ['研究发起', ResearchPage, '第二阶段实现。'],
    ['报告展示', ReportPage, '第二阶段实现。'],
    ['模拟交易操作', PaperPage, '第六阶段实现。'],
    ['复盘中心', ReviewPage, '第七阶段实现。'],
  ] as const)('渲染 %s 的中文占位内容', (heading, Page, description) => {
    const html = renderToStaticMarkup(<Page />)

    expect(html).toContain(`<h1>${heading}</h1>`)
    expect(html).toContain(description)
  })
})
