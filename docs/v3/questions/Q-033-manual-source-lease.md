# Q-033：单parent使用现成默认full-pin源码句柄

- 状态：DECIDED，2026-10-24；依据用户自主决策授权及原sameRun唯一新实测5.6261252s仍FAIL原5s门。不是缓存权限或降低时限。
- 只读依据：D:/DecisionHub-v3-development/temp/legacy-reuse/q031-source-lease-applicability.md（f0279142…497e5）及同名pins；Q031现在正常路径仅一个真实prepare_originals parent。现成callback_source_lease_scope需要显式传递，单套with无效；其默认full-pin完整字节HASH后持有Windows真实拒写/删HANDLE，每次仍检查原inventory/作用域及新鲜路径身份。
- 精确实施范围：D当前已验证的perpetual_manual_execution.py、perpetual_manual_preparation.py、perpetual_paper.py及必要新增tests/decision_product/test_perpetual_manual_source_lease.py。原callback_source_lease.py、original_preparation.py、DB.session/仓库SQL-CAS、旧测试断言、Advice、前端只读。新单测support仅为400/60限制必要时拆分；先定具体文件再改。
- 最小接线：normal execute_intent在原terminal/idempotent早退后持有一个同线程scope，显式manual→helper→paper→唯一prepare_originals source_lease；使用默认full-pin，不defer、不extend、不seal选择。原前/后鉴真、联合读集/业务hash、writer当前authority/account/CAS、clock/quote age不删不缓存。None/非Windows保原full-hash和原调用形状；entry_at不移到source capture后。
- 生命周期：scope在writer Database.session外层，跨实际COMMIT或rollback返回后再finally关闭；ACK unknown时保持到完整session退出，不自动重发。不能helper返回前close、跨intent共享、跨线程或伪造lease/PreparedOriginals。terminal旧no-fill parent保持原路径，不冒称全流程只有一个parent。
- 必要验证：先真实RED证明未传lease/提前close的接线错误，再GREEN；正常commit、rollback/取消、ACK unknown仍持锁、过后释放、重复intent与独立两intent、关闭后消费拒绝、None路径兼容和原quote/member/readset负例。真正Windows原生句柄只操作新D私有源/DB，不锁改正式库或生产文件做破坏测试。纯stub不能冒实际Windows生命周期认证。
- 先单测/必要静态/非作者review/精确提交，之后才按旧Main3SHA匹配/备份/受保护端口无监听接回；必要时新未profile控制包真实身份核验原sameRun一次。旧63pin因Q032测试集成已历史化，不能重写它或盲重跑。未实测不称5秒成功；本问题不授权改lease库或放宽完整来源鉴真。
- 重测试单队列；当前Q032已终态，Q033可以接续。真实长期目标及19项新增/变形静态提示仍保留，不自行ACCEPTED/宣告交付。
