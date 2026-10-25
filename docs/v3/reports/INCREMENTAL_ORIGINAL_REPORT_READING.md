# 原界面读取本次研究报告：实际结果与当前缺口

状态：原API生命周期、原页面正文已验证；完整快照/导出未通过。目标ACTIVE，未交付签收。UTC2026-10-25。

## 实际运行与原件

沿Q-047，以nh07正常迁移至0103_perp_funding_reconcile的私有库做mode=ro/query_only的一致性SQLite backup，包含已提交WAL，不改源库。固定本次Run run_f8b79d4daec342b9b27745fc3fb35641 / artifact art_5cc89552320244c6b4df15366e85f755；仍research_only/degraded、无金融/执行资格，不拼旧ls01结果。

冻结包scope545a12db4913505156b3fcc097f2ccc4be3cc258a50cf9da7f6398e13f8ae04a，Root完整非作者读审和8文件逐字核同。真实Main Database.initialize在新副本3.141秒、expected/current head均0103、engine disposed；原Main API通过原45秒就绪门，提供原Main dist。没有改前端、API协议、产品门、正式服务/profile/data/pointers，也没有Worker/Host/模型或新Run。

唯一App outer session84231/PID25408/FILETIME134373839544418944，同Process.Handle：06:39:14.4009848Z→06:54:47.8500464Z，933.4491936秒/exit0（含备份/初始化/就绪/原900秒hold）。两个exact owned Jobs均closed/root exit observed；源DB SHA3d308bc425f509232bd6597fac051beec713c86b8d277e35f444873cc3191cd4、WAL SHA36cc31fc41b73263c929f5df073658cabf42577317f3c803b192be41c3405bdf前后同；SHM只观察，不宣字节不变。

[terminal-proof](D:/DecisionHub-v3-development/evidence/legacy-sdk-review/private-original-app-nh07-r01/terminal-proof.json) SHAc17d9df435b9007ea399330da76db9cd249ff8c7a4b3796a8a70411877ae38c4。outer0只代表此API验证窗口正常结束，不代表完整报告验收通过。

## 浏览器实际结果

CUA Tab10实际打开原同源 `http://127.0.0.1:18057/#/report?run=run_f8b79d4daec342b9b27745fc3fb35641`。原导航今日研究/市场与事件/研究/资料/管理与审计保留；本次报告正文、9份证据和自动检查记录可读，明确显示“仅研究”“未授权交易”“仅自动检查，独立复核未完成”。原页面同时显示质量原件不可读取，导出按钮不可用。实际截图已在本会话工具输出展示，没有声称本地截图文件已归档。验证结束已关闭临时Tab；API按原hold自然结束，不是持续用户服务。

[浏览器观察](D:/DecisionHub-v3-development/evidence/legacy-sdk-review/private-original-app-nh07-r01/browser-observation.json) SHA7412ccd2acd4b8ccc94467c7738344e0270c356da459189053e457591afc31a1。只是本次受控generic报告，不等于BTC/ETH真实合格研究或完整永续HTML导出。原generic仅JSON+Markdown；原perpetual页面JSON/HTML仍需真实链路实测，不临时扩写generic凑HTML。

## 409与最短后续

除浏览器请求外，仅增加一次精确snapshot GET，实际409/detail research_report_snapshot_verification_failed，57B/SHA b05a33e7f61a96324a1efe7a222044a82e5b4f1f81d86c473822164cec25fcc2。不是可legacy fallback的指定404，所以没有强行status/quality fallback、点击重复读取或下载。

仅对新副本做一次query_only/BEGIN-Rollback三表诊断，本Run的research_publication_bundle_jobs / research_publication_bundles / research_publication_bundle_confirmations均无行，total_changes0/rollback/close。[RO原件](D:/DecisionHub-v3-development/evidence/legacy-sdk-review/private-original-app-nh07-r01/publication-state-readonly.json) SHA844e51abcceb798851256c3e27ad08e7967f86aaaa93aaedc3b36c7cdf3b62dd。原research --once本来包含一次publication tick，不能因无独立进程就断言少跑归档；也不能根据空表认定pending Job。

原reader无Job/无fence通常返回None→404，而本次409可能在factory/更早读边界抛出。当前尚未捕获底层异常，不能先归缺bundle、profile或源码损坏。已安排最小独立诊断候选：仍原物理Main API，仅私有childguard追加限定文件的透明exception trace，未来单次重放同snapshot GET，原300/45及清理保持；不替换函数/Database/__file__、不改409、Job/状态或造bundle/ACK。该候选本记录时仅准备，未执行。

真实Provider单stream canary另仅D私有实现/mock准备，未发真实模型请求。最终仍保独立复核/校准、六组合14自然日≥90%、P50/P95、两真实事件、十笔实际PAPER及恢复、四周评分、30完整真实失败回放、最终质量与手册等全部门。
