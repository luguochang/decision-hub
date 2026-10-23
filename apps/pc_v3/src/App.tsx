import ResearchPage from './pages/ResearchPage'

export default function App() {
  return (
    <div className="app-shell">
      <header className="app-header"><div className="brand-mark" aria-hidden="true">D</div>
        <h1>Decision Hub v3</h1><span className="header-divider" /><span className="header-section">研究工作台</span>
        <span className="environment-label"><span /> 本地研究环境</span>
      </header>
      <main><ResearchPage /></main>
      <footer>Decision Hub <span>可追溯的研究过程</span></footer>
    </div>
  )
}
