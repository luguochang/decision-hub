// 用途：研究发起页占位；第二阶段实现。
import { useEffect, useState, useSyncExternalStore } from 'react'
import type { ResearchHorizon, SymbolName } from '../api/research'
import { ResearchController, pendingFromSearch, rememberInUrl, requestIdFromSearch } from '../api/researchController'
import ResearchStatus from '../components/ResearchStatus'

export default function ResearchPage() {
  const [controller] = useState(() => {
    const search = typeof window === 'undefined' ? '' : window.location.search
    return new ResearchController({ initialId: requestIdFromSearch(search), initialPending: pendingFromSearch(search), remember: rememberInUrl })
  })
  const view = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot)
  const [symbol, setSymbol] = useState<SymbolName>(view.pending?.symbol ?? 'BTC-USDT-PERP')
  const [horizon, setHorizon] = useState<ResearchHorizon>(view.pending?.horizon ?? '4h')
  useEffect(() => { void controller.start(); return () => controller.dispose() }, [controller])
  useEffect(() => { if (view.progress) { setSymbol(view.progress.symbol); setHorizon(view.progress.horizon) } }, [view.progress])

  return <section className="research-page">
    <div className="page-heading"><div><p className="eyebrow">RESEARCH WORKSPACE</p><h1>研究发起</h1>
      <p className="subtitle">固定研究参数，追踪实际进度与数据时点。</p></div><span className="phase-badge">{horizon} 研究</span></div>
    <div className="research-grid">
      <section className="panel request-panel" aria-labelledby="parameters-title">
        <div className="panel-heading"><span className="step-number">01</span><h2 id="parameters-title">研究参数</h2></div>
        <form onSubmit={(event) => { event.preventDefault(); void controller.submit(symbol, horizon) }}>
          <label htmlFor="symbol">交易标的</label>
          <select id="symbol" value={symbol} disabled={view.requestId !== null} onChange={(event) => setSymbol(event.target.value as SymbolName)}>
            <option value="BTC-USDT-PERP">BTC / USDT 永续</option><option value="ETH-USDT-PERP">ETH / USDT 永续</option>
          </select>
          <label htmlFor="horizon">研究期限</label><select id="horizon" value={horizon} disabled={view.requestId !== null} onChange={(event) => setHorizon(event.target.value as ResearchHorizon)}><option value="4h">4 小时</option><option value="24h">24 小时</option><option value="72h">72 小时</option></select>
          <p className="field-note">当前开放 BTC、ETH 的 4h、24h、72h 研究。</p>
          <div className="time-note"><span className="note-icon" aria-hidden="true">◷</span><p>数据截止时间将在输入收取完成后冻结；恢复研究将继续使用原时点。</p></div>
          <button className="primary-button" type="submit" disabled={view.requestId !== null || view.submitting}>
            {view.submitting ? '正在提交…' : '发起研究'}<span aria-hidden="true">↗</span>
          </button>
        </form>
        {view.requestId && <button className="text-button" type="button" disabled={view.submitting} onClick={() => controller.clear()}>发起另一项研究</button>}
        <p className="footnote">刷新页面可继续跟踪这次研究。</p>
      </section>
      <section className="panel progress-panel" aria-labelledby="progress-title">
        <div className="panel-heading"><span className="step-number">02</span><h2 id="progress-title">实际进度</h2>
          {view.requestId && <button className="refresh-button" type="button" disabled={view.checking || view.submitting} onClick={() => { void controller.refresh() }}>{view.checking ? '查询中…' : '刷新状态'}</button>}</div>
        {view.error && <div className="error-message" role="alert"><p>{view.error}</p>
          {view.pending && !view.progress && <button type="button" disabled={view.submitting} onClick={() => { void controller.resubmit() }}>恢复这次提交</button>}</div>}
        {view.progress ? <ResearchStatus progress={view.progress} /> : view.requestId ?
          <div className="pending-state"><h3>{view.submitting ? '正在确认受理结果' : '正在追踪原请求'}</h3><p className="request-id">{view.requestId}</p><p>保留此页面地址即可恢复查询。请求结果尚未确认时，重新提交仍使用原 ID。</p></div> :
          <div className="empty-state"><div className="empty-mark" aria-hidden="true">⌁</div><h3>从一个研究问题开始</h3><p>选择交易标的后发起研究。这里会展示队列状态、当前阶段与冻结的数据时点。</p><span>尚未发起研究</span></div>}
      </section>
    </div>
    <p className="workspace-note">研究输出用于辅助判断。尚未完成的阶段将明确显示等待或失败。</p>
  </section>
}
