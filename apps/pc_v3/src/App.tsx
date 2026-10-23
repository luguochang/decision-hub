import ResearchPage from './pages/ResearchPage'
import ReportPage from './pages/ReportPage'
import { reportIdFromPath } from './api/report'

export default function App({ path = typeof window === 'undefined' ? '/' : window.location.pathname }: { path?: string }) {
  const reportRoute = path === '/reports' || path.startsWith('/reports/')
  return (
    <div className="app-shell">
      <header className="app-header"><div className="brand-mark" aria-hidden="true">D</div>
        <h1>Decision Hub v3</h1><span className="header-divider" /><span className="header-section">{reportRoute ? '研究报告' : '研究工作台'}</span>
        <span className="environment-label"><span /> 本地研究环境</span>
      </header>
      <main>{reportRoute ? <ReportPage key={path} reportId={reportIdFromPath(path) ?? ''} /> : <ResearchPage />}</main>
      <footer>Decision Hub <span>可追溯的研究过程</span></footer>
    </div>
  )
}
