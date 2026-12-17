# Decision Hub 项目归档

**2026-12-17 停止维护。** 保留代码、测试、依赖锁文件和当时的决策记录，供查阅或提取个别模块。旧 README、AGENTS、路线图和交接记录里的运行指令、继续开发目标、端口及验收状态只反映各自记录时的情况。不要据此恢复自动任务、启动付费研究或执行交易。

## 先看哪个版本

首选分支 `archive/2026-12-17`。它从 2026-11-07 最后一次产品开发提交 `49036189d206c2eee8d0668073ab1ffecf7f8291` 继续，保留了相对原远端开发分支 `ca836ec` 多出的 70 个提交。归档只补齐三个被忽略的配置文件和归档说明。原来的 `main` 停在 `1f5a31d`，原开发分支保持原状。

Decision Hub 采集宏观事件与市场材料，由研究运行时生成候选，经过来源、时间点及审核约束后写入账本并展示。后期工作集中在 BTC、ETH 永续合约的研究报告、评估和纸面验证。最后一次产品修改在付费复审前检查保护声明的完整性。它没有证明价格、数值或交易表现合格。

最后一轮记录仍有未完成的跨币种与周期实跑、发表后读回与导出、长期评分。11 月 7 日开发启动日志还报出文档、实时和研究 worker 未全部就绪。项目结束时没有完成整体验收。历史示例与测试结果不能用来判断策略收益或部署资格。

| 查阅目的 | 入口 |
| --- | --- |
| API、后台任务与原界面 | [Hub API](apps/hub_api/)、[Worker](apps/hub_worker/)、[Decision Desk](apps/decision-desk/) |
| 存储、证据、研究与插件 | [Kernel](packages/kernel/)、[行情与证据适配](packages/provider_adapters/)、[DSH 插件](extensions/dsh/decision-hub/) |
| 领域策略与接口 | [Crypto Macro](packs/crypto_macro/)、[契约](contracts/schemas/) |
| 最后一次实施的边界 | [11 月进度与遗留问题](docs/diagnosis-2026-10-23/FULL_REMEDIATION_PROGRESS_2026-11-05.md)、[准备声明计划](docs/diagnosis-2026-10-23/PREPARATION_DECLARATION_PLAN_2026-11-06.md) |
| 实验与历史流程 | [v3 状态](docs/v3/STATUS.md)、[开发与发布流程](docs/diagnosis-2026-10-23/DEVELOPMENT_WORKFLOW.md) |

## 其他历史与未合并草稿

下表为 Git 标签，统一加前缀 `archive-20261217-`。这些版本各自独立，未合并进最后产品代码。标签指向的是历史记录或筛选过的工作区快照，不承诺任一标签可以单独构建。

| 后缀 | 保留内容 |
| --- | --- |
| `integration` | v3 集成线，原始提交 `1411802` |
| `events`、`markets`、`monitors` | 在各自原分支上补录了 19、13、15 份源码和测试，保留未验收状态 |
| `paper`、`replay` | 纸面账户与历史评估的独立提交。纸面工作区的其他文件版本已存在于集成或回放历史 |
| `repair` | 增量修复历史及三份遗留方案。归档副本去掉顶层 artifacts，避免携带实际报告、运行转录及签名接口样例。测试目录中独立引用的固定样本仍保留 |
| `risk`、`settings` | 从旧基线工作区选取的市场风险、决策设置代码、测试与文档，未复制运行目录、截图包和本地构建目录 |

[提交及分支映射](ARCHIVE_REFS.json) 记录归档前的 37 个本地分支头、各标签与配置摘要。原本地分支共有 364 个提交尚未上远端。增量修复线的 133 个提交中，去掉运行样例后有 132 个提交的对象编号改变，查找旧编号时请使用 `repair_original_to_filtered_commit`。其他分支的提交历史保留原编号。旧提交内已有的构建文件、固定测试夹具及文档中的机器路径仍可能出现。

## 恢复边界

只需阅读时，直接在 GitHub 浏览本分支即可。需要独立副本时可运行以下命令。Windows 上建议在短路径操作并保持 LF，避免影响按字节校验的样本。

```sh
git clone -c core.autocrlf=false -c core.longpaths=true --branch archive/2026-12-17 https://github.com/luguochang/decision-hub.git
cd decision-hub
git tag --list 'archive-20261217-*'
git show archive-20261217-events --stat
```

开发依赖由 Python 3.12、Node 22、pnpm 11.19.0 及仓库锁文件描述。离线测试前，可在隔离环境中用 `uv sync --frozen` 和 `pnpm install --frozen-lockfile` 准备依赖。归档时补齐了观点摘录许可及 1.1.0、1.2.0 两份冻结来源清单。既有环境成功加载 3 条许可，每份清单含 13 个要求。以下定向用例在归档时通过，共 5 项。

```sh
uv run --frozen pytest -q tests/research/test_spot_fallback.py tests/market_risk/test_spot_independent_route.py::test_frozen_manifest_and_prompt_allow_only_declared_own_asset_spot_fallback
```

未重建全套环境，未重跑全量测试、正式打包或真实研究。没有打包本机 SQLite 账本、实例配置、密钥、浏览器状态、实测报告库、模型缓存、历史版本镜像、运行日志、Windows 计划任务和本地依赖。部分历史文档引用这些外部文件，无法仅靠此仓库还原原实例、重放全部研究或验证全部旧回执。如需重新试验，请用空白数据目录和独立配置。
