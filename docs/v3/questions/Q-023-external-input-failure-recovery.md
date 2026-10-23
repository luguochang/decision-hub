# Q-023：零模型外源连接失败后的有界人工恢复

- 状态：DECIDED，2026-10-24；依据用户自主裁决并继续主流程的明确授权，以及 Q-022。根执行者决策，独立只读复核保留。
- 适用批次：`six-combinations-v4-20261023T231314937807Z`；原配置 SHA `10b528fdb97ec5657bd2b62429275d18e5f82ff25325f4a527e29fedff2deee5`，209 个冻结文件均不改变。

## 问题与事实

原执行器 `main` 将任何 `failed` 结果都视为不可继续；Q-018 §3 要求代码修复后更换配置批次，§6 要求网络失败先停止、录制、离线诊断。对于无需改代码、尚未调用模型的外源连接失败，直接丢弃整批并重做成功样本会增加付费调用，也不符合保留失败分母的目的。

第 4 项 ETH 24h，UUID `09c14447-27f0-42ab-9ad3-2523995aba03`，于 `2026-10-23T23:27:31.554846+00:00` 返回失败。前三条 OKX 请求为 HTTP 200，第四条 Bing RSS 出现 `ConnectError / SSL UNEXPECTED_EOF_WHILE_READING`，没有收到 HTTP 响应。原请求已 durable settled，错误为 `evidence_insufficient / input_collection_failed`；无 ResearchRun、stage attempt、报告、原生模型意图或 armed/未知模型 ACK。

独立原件 Replay 精确消耗原 4 条交互，复现 `evidence_insufficient / rss_transport_failure`；不需要修改生产代码。独立诊断 `D:/DecisionHub-v3-development/monitors/temp/t303-v4-case4-failure/diagnosis.json` SHA `3713df536ff7e38ce272198d63394cc8c8e0c2c68deff37dc8966d7e2f73aca4`；Replay 日志 SHA `dac8f3a2689d06d3a6c6e8a80e753da3f3f38a5c95a55cc435020e30192f21d7`。根只读复查亦为无 Run/attempt/report、仅四条 public-inputs cassette、零 SQL 改动。

## 决策与边界

1. 只对上述已诊断的第 4 项给予一次人工继续例外；不重发该 UUID、不改失败类别、时钟、原录制、检查结果、模型金额未知值，不补造缺失 RSS。原 60 个登记 ID、分组、顺序、阈值及失败分母全部保留。
2. 使用新建的可审查操作员脚本 `D:/DecisionHub-v3-development/temp/t303-q023/recover_case4.py`，调用原冻结 `execute`，继续原第 5 项 BTC 72h UUID `d1bcf77f-6365-46d9-8d48-61418b5ab1b4`。原 `main`、`execute`、生产源码、数据源、超时、0 重试和验收统计程序均不修改。
3. 启动前重新验证：精确四项原序前缀；前三份全部非重启检查为真；第 4 项 durable terminal 且无 Run/attempt/report/模型 cassette；原件 SHA 和独立诊断相符；209 文件 SHA 相符；待处理队列为空；研究 Worker 文件锁可取得；原 Host 完整停止证据有效且所属 PID 当前不存活。任一不符即不启动新请求。
4. 操作脚本保存恢复前 summary、只读库事实、四份原始录制副本、当下 OS 原件、政策/脚本 SHA/UTC 决策和下一 ID。只为后续新 ID 采集当下输入；不把第 4 项残留缓存当作补全输入。
5. 后续任一失败仍按原执行器停止，逐件保存、Replay、诊断；本条不自动授权其他失败恢复。代码缺陷、模型调用、未知受理或 ACK、未完成核验不适用本例外。
6. 60 项完成后仍需真实重启回读；之前 `restart_readable` 保持未知，第 4 项继续不合格。阶段门槛与最终 14 自然日等要求不改变。

## 披露与验证

这是**批次进行中的操作恢复政策澄清**，不是首次受理前已登记的恢复流程。报告须同时披露原 `main` 的禁止规则、新脚本及生效时点；不得声称整批严格走过原 `main` 的未修改路径。生产预测配置一致与统计分母完整可以验证，操作流程的这项中途偏离亦须明确保留，不能用技术 REVIEW 代替外部验收。

操作保护的 9 个离线边界检查通过（0.09 秒）：精确前缀继续原第 5 项；当前状态不明、既往发布未核验、存在 Run、出现报告、错误不符、顺序改变、额外失败、开启重试均拒绝。根真实只读预检通过，209 文件未变、原 Host PID 不存活、Worker 锁可取得；没有在预检中发送 HTTP、调用模型或修改 SQL。
