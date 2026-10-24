# 原native完整回归的后续修复

状态：两处生产修复及其测试已冻结，新候选已构建，完整strict零诊断；完整51文件实际跑完，548项通过/8项失败，尚不能发布或宣称全套通过。前置构建候选和第一次完整范围失败见 `INCREMENTAL_BUILD_CANDIDATE.md`，原始失败日志和候选均已封存，不覆盖。

两处生产修复、9份测试/helper、generated identity、对应产物和本报告已本地提交 `6b3cadee0ed343c6f39d2c96d9f6764f21f821ff`。精确暂存20路径；默认diff-check对保留CRLF给390行提示（exit2），显式保留原CRLF的空白检查exit0，没有格式化整文件或改Git全局配置。该提交保留已知8项失败，不是release或正式ACCEPTED。

## 已证实的问题与精确范围

按Q-027自主判断，以当前Main原代码和跨语言契约为据修复测试输入；真实产品缺陷另行最小修复，不能把所有失败都算过期测试。

- 根仅改 `tests/provider-receipt-timeout.spec.ts`、`tests/perpetual-event-feedback.spec.ts`：原Main client/route已统一legacy 60000 cap，保留真实传输默认值/超时/重试；更新边界测试覆盖各phase接受60000、拒绝60001。原TS与Python均已对 unavailable/null 只派生自身事件identity，测试保留foreign拒绝并验证不写入概率、原稿不变及原稿hash。
- A仅改 `tests/host.spec.ts`、`tests/lifecycle-harness.ts`、`tests/command-cancellation-host.spec.ts`、`tests/command-lifecycle.spec.ts`：补充实际生产新增的fresh Link/terminal authority关联夹具，保留权限/取消/恰一次/跨代断言，后台取消按既有异步HTTP契约等待。必须先定位失败，不得给生产默认宽松证明。
- C仅改 `tests/independent-review-v2.spec.ts`、`tests/reviewer-repair.spec.ts`、`tests/native-v2-persona.spec.ts`、`tests/decision-synthesis-native.spec.ts`：明确实际candidate协议ref、给negative reviewer完整当前findings、按完整工具union定位历史协议分支，保持原语义断言。
- C另获唯一生产路径 `src/synthesis-tool-schema.ts`：完整model-visible schema容量probe真实107583字节，超过原64000限额；416个本地refs可解析。保留三动作、全部字段/描述/协议语义/64000阈值，只做JSON Schema共享定义因子化。必须保持完整schema容量断言，不能换成28823字节历史子集冒过门，不改生成合同。
- A定向3spec首次93通过/1失败后证实第二个真实产品缺陷：已acknowledged terminal的cancel/inspect只投影权威状态，却留registry在旧的非终态，使下一合法generation被409拒绝。追加tuple精确RED为1失败/1通过/9未选，实际局部registry是admitted而非静态推测的running；foreign ACK不污染负例已通过。追加授权唯一生产路径 `src/host/bridge.ts`：仅在已有fresh Link/current-binding检查及projectAcknowledgedStatus严格校验之后同步state/lastSeq/errorCode，不改terminal时间、取消/closing准入或跨代检查；保next-generation原断言、加registry三元组与mismatched-link不污染负例。

上述路径相对 `extensions/dsh/decision-hub/`。不改原UI、Main生产代码、服务、数据库、真实模型输入预算或已有时限。生产schema变更后，必须生成新的身份和候选，旧 `fd1eef5` 产物保留为历史候选，不能仍称匹配修改后的源。

## 验收安排

1. 三组定向修复各保存真实失败和修复后输出；非作者复核。
2. 正式生产源有变化时先按原三阶段重建新的候选并保存原件/逐SHA来源，补核实际module、map与公开入口冷加载。
3. 单独运行原完整strict，无收窄；完整51文件Vitest范围以8GiB继承内存配置串行执行，保持原产品超时和断言。上次4GiB OOM与失败日志保留；仅增加测试进程内存不能计作产品逻辑修复。
4. 如有新的失败继续按证据修复；未通过前不发布、不标功能验收完成。受控闭环不计真实Host/14天/PAPER/四周指标。

根的2spec第一次18项中13通过/5失败，日志位于旧candidate的 `bounded-f4eba48b-ca9a-4981-8518-197534136faf/`。事件3项均通过；Provider的新legacy上界测试通过，但另4个旧emission预算断言和1个只推进30001ms虚拟clock的用例仍按旧30秒预期。当前Main/D `provider-input.ts`同SHA `3aac7d7916566cea0b171001cd19e102f704f32152713c95059d419f3b6f4e0f`，既有emission cap为60000。仅将预期对齐现有值、虚拟clock推进至60001ms；真实测试默认5000ms、产品budget/timeout/retry均不改。原失败证据保留，其后重跑结果见下。

## 冻结后的实际结果

- 根2spec后续18/18通过、8.08s、Node0，见旧candidate的 `bounded-d2602769-3425-45a9-9efd-c173ed9aec3c/`。随后为内部defs重排，事件测试描述断言改为本地解引用，沿真正prepare/draft/event字段读取并核draft协议版本；三条原描述检查保留。该最终版本另3/3通过、7.98s、Node0，见 `bounded-908efda7-21f8-4c31-b797-f5c51552699d/`。
- A3spec最终95/95通过、Node0、9.594s。生产仅inspect ack净增4行，严格projection后同步局部三元组。之后恢复bridge/harness原CRLF，仅行尾变化的证明及前后SHA已保存；95GREEN对应恢复前LF字节，最终统一strict/full覆盖最终字节，不冒称同SHA。见 `temp/legacy-reuse/native-host-suite-diagnosis/`。
- C4spec最终45/45通过、Node0、10.13s。完整model-visible schema真实 **63346字节、79个共享定义**，原64000门不变；三动作/完整字段、property-map和enum/default字面数据、并存ref sibling注释与约束均覆盖。仅随后恢复independent-review测试原混合行尾（76CRLF+1LF），语义字节一致收据保留，最终统一检查覆盖。

Schema修复为当前位置感知的JSON Schema投影变换：局部ref归一、共享定义、一次引用的内联与内部短键，实际输入wire和Zod业务校验不改。原107583B数据完整封存在 `schema-fixture-repair/unfactored-schema.json`，SHA `306777261292d09ac391cf5cee90a8af74a5f330fc6fb0cdf9cfb5ee62ed1511`。旧展开器遇ref直接返回，漏掉原outcome字段并列description；已纠正为保留disjoint sibling与同时约束。原完整schema独立正确展开390899字节，SHA `90c98ccc72d3b57305178e495ccba2ace4f5845938335a4497558b82e367ba26`，压缩后匹配；原忽略siblings的390125B/f0de摘要只保留为错误版本，不作最终等价依据。注释没有为了体积删除。

各轮真实中间失败（107583超限、初次88621超限、fixtures缺PIT、归一首次拒ref+sibling）均保留，未改成通过。C五路径、A四路径和根两路径均有非作者只读复核C0/I0；复核者未假称重跑runtime。源与收据位置：

- `evidence/legacy-sdk-review/schema-fixture-repair/scope-final.json`，五路径；`session-schema-peer-final.json` 为独立原schema展开及源码复核。
- `evidence/legacy-sdk-review/native-host-four-path-peer.json`，四路径；A scope在前述diagnosis目录。
- `evidence/legacy-test-contract-review/review.json`，根两test最终SHA与实际TS/Python合同依据。

上述evidence均位于 `D:/DecisionHub-v3-development/`，不在正式Main数据目录。

## 新构建候选与完整验收

新候选目录 `D:/DecisionHub-v3-development/evidence/legacy-plugin-candidate/39e4360b-bcdb-4dbf-a9ff-2bd848d5ea96/`。重建前已校验旧候选15文件全SHA并在新目录 `before/lib` 原样备份；无链接的D/lib绝对路径再次确认。旧39e之前的 `53d0c4a6-...` 完整证据及产物仍保留。

```text
node scripts/generate-build-identity.mjs             exit0  0.125s
node --max-old-space-size=8192 <vite> build --config <observer>
                                                   exit0  7.032s
node scripts/build-client.mjs                       exit0  0.062s
15 output files, 27,904,552 bytes
source fingerprint a925ff980f20075b56d40910046775aab70530bf78bb5f1dcf3531c20701ec64
```

71声明输入构建后逐SHA未变，实际module/map来源观察启用，未改生产转换或build参数。四个编译公开入口独立禁网冷加载Node0、0.469s、无网络拦截尝试；不调用apply/Host/Provider。client wrapper与全部输出另由非作者核验，不把冷加载当实际Host成功。

```text
node --max-old-space-size=8192 <typescript>/bin/tsc
  --project <new-candidate>/strict/tsconfig.json --pretty false
actual exit 0; 103.515s; log 0 bytes
```

继承原全部include/strict/noEmit/skipLibCheck，只显式定位既有SDK声明与D合同；完整编译文件清单再次覆盖当前102个TS入口，无收窄。该结果对应最终CRLF/mixed-EOL及根事件描述解引用版本。后续若再修Provider/容量测试，必须单独验证新字节，不能沿用此strict结果冒称已验。

```text
node <vitest>/vitest.mjs run --config <new-candidate>/suite/vitest.config.mts --reporter=verbose
Test Files  2 failed | 49 passed (51)
Tests       8 failed | 548 passed (556)
Duration    85.52s
actual exit 1; wrapper elapsed 86.562s
```

原产品/测试超时未改，worker内存继承8GiB；这次51文件均完成、没有worker OOM。原4GiB中断日志保留。新原始log SHA `ba9ea3872d3d4bb4d99ddbb6d42a2d4de9546b3846793f3747fe82301b1cc4f8`。

剩余两文件：`provider-input.spec.ts` 七项（首轮清点漏掉这一组，现已补入范围）和 `perpetual-review-capacity.spec.ts` 一项（首轮未完成的文件，当前动态proof与封闭capacity原件发生plan identity mismatch）。不能把剩余失败称生产已通过；先按当前Main实际协议判明测试输入或真实缺陷，再最小处理。追加的初始范围只允许这两test的诊断/对齐，若需要新fixture或生产改动须给具体证据后根自主定界，禁止降低身份校验、输入容量拒绝、未知提交不重试、完整catalog/180000填充/800000上界。

## 原研究到报告的复用判断

只读扩查已找到现成同Run测试 `tests/decision_product/test_perpetual_current_account_consumers.py::test_settled_v3_full_material_prompt_writer_advice_manual_and_frozen_history`。其PC POST receipt带入原request_setup/native/Graph/commit/savedreport，再以receipt.run_id重开冻结报告。之前只选三测试而推断缺接线测试的结论已被更正；无需为此重新创建业务主线或复制637个静态上限文件。

下一步可以只读使用Main当前Python来源、D临时数据库/原件/cache与D修复native作为明确装配，但必须先封闭所有写路径和子进程环境。该现成测试包含受控Provider/市场/时间，不是实际付费Host或真实PAPER资格。

临时装配现已准备在 `D:/DecisionHub-v3-development/temp/legacy-reuse/same-run-execution/`，原业务fixtures/断言不改、精确重定向原native子进程。独立审阅发现读守卫重入，已用单D文件小探针真实RED RangeError→同步重入标记最小修复→GREEN0，原读/写边界保留。七文件最终scope与非作者复核已封存。**完整pytest/SQLite/native装配尚未执行**，不把守卫探针算业务闭环通过；留待本轮完整native验证后继续。
