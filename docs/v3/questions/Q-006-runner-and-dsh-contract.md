# Q-006：主循环恢复与原生 DSH 接入决策

## 问题信息

- 任务：T-101—T-106。
- 日期：2026-10-23。
- 状态：DECIDED，依据用户自主裁决授权，不等待逐项确认。

## 问题与依据

架构写复用旧extensions bridge及3097，但该bridge与旧Hub回调耦合，与新旧隔离目标冲突。固定版本官方源码（本机.cache/dsh-upstream/source，0a53fb55bea101816fa226bb964ae2bed71c343b）提供原生客户端RPC与session/follow。现有研究Store缺同阶段检查点和明确失败恢复；仅CAS不能防止两个worker在提交之前都发出模型请求。详细数据契约文档缺失，必须固定可验证语义后执行。

## 采用方案

1. DSH用原生POST /api/<method> client-request/server-response RPC envelope；会话事件走WebSocket /api/remote.mux、session/follow，历史页为session/page。不存在的/api/sessions与公开session/inspect不使用。
2. 专用DSH_HOME、profile、preset、端口，禁用旧Hub扩展与自动标题额外模型调用；不改旧3097进程。先验证协议与离线回放，再启动隔离Host做实际会话验证。auth为根GET token换cookie，凭据不进入录制/日志；HTTP localhost trust_env=False，WebSocket proxy=None。
3. 使用已在uv.lock中的websockets==16.1.1（原uvicorn[standard]传递依赖），已离线装入独立venv，不增加清单或升级版本。httpx仍0.28.1。
4. 每个run以OS文件锁串行执行，锁文件在新v3目录且不删除重建；崩溃由OS释放。SQLite保存阶段attempt和执行/恢复模式；网络等待不持有SQL事务。
5. handler.execute/resume分开；同阶段save_checkpoint、明确resume_failed和阶段完成+流转原子提交。完整checkpoint是恢复权威，保存DSH session_id/request_id及受理/结果凭据。既有完成阶段不重复执行。
6. 模型副作用前先保存请求意图；prepared也可能已经发送。恢复只按user/message.source.rpcId核对follow/page，不自动重发prompt。没有关联用户消息、同turn有效非中断assistant结果及turn/end reason=completed，均不算完成。
7. 底层runner返回真实研究进度；未接入处理器明确暂停。run_research仅在真实PUBLISH/DONE并有report_id后返回报告ID。
8. 保留FeatureStore通用<=查询契约，研究引用另执行严格known_at < run.as_of。冻结后收取的搜索资料按本机真实收取时刻归档，只可用于后继研究；published_at不能冒充known_at。调用方先预采集再冻结。
9. T-104以字节哈希去重原件，但来源与观察时点分别保留。T-105前缀链允许正常追加，不把上下文增长判为冲突。T-106中间快照可明确缺后续阶段，不能填造概率或报告。
10. 每个执行attempt使用新逻辑cassette_id，构造器拒绝复用已有segment；恢复保存新segment与旧segment关联，不静默追加至旧follow序号。会话级outcome另保存Manager最终成功/领域错误/外部取消；可快速复现截止超时语义，不谎称复刻墙钟。高层成功必须由真实原件重新证明，恢复baseline不能抬高。
11. 所需before-baseline控制事件也保留为真实原件；已知event先验证结构再允许付费副作用。认证/握手日志用当前异步任务限定的精准脱敏，保持其他日志。嵌入式Alembic保留既有logger，避免迁移关闭连接器审计。

## 验证与限制

要求本地真实多进程锁争用/进程退出释放、实际SQLite中断恢复、协议关联/错误/取消/受理不确定负例、严格离线回放。真实Host验收单列，mock不替代。后续实现如出现缺口，继续记录具体自主决策；不降低真实交付门槛。

## 官方源码定位（只读）

packages/client/connection/src/rpc-host.ts；apps/web/tests/smoke-real.e2e.ts；packages/core/session/src/types.ts；client session-controller history；packages/client/connection/src/browser-auth.ts与api-request-trust.ts。没有导入旧Hub业务代码。
