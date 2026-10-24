# 原启动链：直接导入与真实回执前提

2026-10-24。继续保留原UI和业务流程；本报告只记已运行诊断与source-only前置事实，不证明API/Host或金融验收。

## 已执行的有限导入

新私有目录D:/DH-fact-im1024a，真实Main Python，完全原写/网络防护，无sys.setprofile/sys.settrace/faulthandler；子脚本再拒SQLite/network/subprocess，仅import apps.hub_api.fact_routes。命令为Main python `-X importtime -B <fact-import-probe/child.py>`，由既有OwnedProcess启动并归属Windows Job。

实际import6.165805299999192s，外层7.063s、child0；完成后226个apps/packages模块origin均指真Main并逐SHA重核一致，direct具名源前后pin相同。创建应用/DB/API/Host/Worker/admission均未执行。PID21072/FILETIME134373060083251154，Jobclosed/rootexitobserved。来源清单是post-import观察，不冒完整transitive before/after audit。

[导入收据](D:/DecisionHub-v3-development/temp/legacy-reuse/original-host-execution/fact-import-probe/receipt.json)与[D原件](D:/DH-fact-im1024a/)。importtime累计值嵌套，不能相加或扣旧45s；这个成功不证明完整API ready。fact_assets包init会额外加载workbench/mcp/runtime等，但尚未证明它们是故障根因，未重排import。

## source-only确认的正常入口缺口

正常API配置函数在无两项DECISION_HUB_RETAINED_RECIPE_RECEIPT及其SHA时直接return；fresh history registry初始化None，factory在Root/registry前置检查拒绝。原ScenarioRuntime只继承ambient env，不创建该来源；sterile执行器也没有传入。必须走原正常guard/producer的真实receipt，不用fixture/replay或动态赋值伪造binding；此缺口不是此前超时/AV的已证原因。

真实installed locator指49c，receipt SHA2bc144fc…567e6、registry SHA9e2c…2ff27b与文件匹配。旧receipt的Main源与Q031/Q033/Q034/Q035/Q036等当前源不符，不能冒当前安装通过。原producer保留历史并生成含retention证据的新回执，不运行会配置凭据和启动服务的完整run-product。

[有界正常build准备清单](D:/DecisionHub-v3-development/temp/legacy-reuse/original-host-next-step/normal-build-readiness-review.md)是较早观察，里面manual1ac已由Q036 d83取代；最新可获性为[1790项清单](D:/DecisionHub-v3-development/evidence/legacy-sdk-review/prior49c-source-availability/availability-final.json)，SHA82578b00…8788d0。exact旧字节1772当前Main+12旧mirror+3Q037备份+3具名修复备份，缺件/读取错误0，recipe inputs914可获。未展开63499历史shards或执行完整normalguard，不夸大材料齐备结论。

## 当前接点

Q036已完成纯注解修复与实际strict差量；[Q037](INCREMENTAL_REVIEWED_SOURCE_ADOPTION.md)已精确采纳32源并由标准generator得到a925指纹。现8051进程CIM实证是pc_v3独立预览，不能代表原Main产品。

Q038卡范围f14f827e…0857已三处记录：18旧源只按真实hash补入全新Main/artifacts树；bce为已封合成测试材料，非实际金融数据；完整备份Main既有lib/dist/编译cache后，原build-product只各一次UI/host构建，真实source-stability、retention union、产物guard和2MiB边界不变，不安装/更新依赖，不指定Spot/capture/DB。成功仍需实际API/Host等验证；失败保新stage/log后定位，不自动再跑。

完整V5审计封包仍缺typed envelope、正常issuer内全物料捕获及可信离线验证；[有限方案](D:/DecisionHub-v3-development/temp/legacy-reuse/original-host-next-step/perpetual-full-bundle-plan.md)已明确generic下载/reading-only不是替代品。实际PAPER/六组合14天/四周等长期指标未完成；没有新增ACCEPTED，目标ACTIVE。

## 后续实证与需求范围纠偏

Q038实际原build-only在retention失败：archive要求builder内唯一literal initial，Q028缓存把它移到global。UI/Host各attempt0，旧输出未变；详见 [正常构建失败原件](INCREMENTAL_NORMAL_BUILD.md)。Q039恢复声明兼容性，同时保留已有memo动态root失效/cold fallback契约，不放松归档器或旧断言。

上文“完整V5审计封包仍缺”是额外方案状态，不能作为01_REQUIREMENTS §5.4/T106/T207的强制推论。需求要求所有合格研究PC一键自包含JSON+HTML、快照脱DB可读；不等于每次下载必须全部后台Python/SQL/session。Q034已具阅读副本，但仍需实际脱库浏览器和真实合格报告路径验收，不能用方案复杂度代替验收。

旧sameRun的5秒失败发生在合成manual helper前置（tests/decision_product/test_perpetual_manual_execution.py:241–254），未到研究POST；它不是需求的P50≤15分钟/P95≤30分钟。保持失败/风险记录及旧断言，独立官方Host功能验证继续。生产报价新鲜度≤5秒是另一真实业务守门，不改它，也不据此称PAPER/性能通过。
