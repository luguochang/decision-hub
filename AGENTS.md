# AGENTS.md — 执行智能体（Codex）必须遵守的规则

本仓库正在按 `docs/v3/` 重建产品主链（代号 v3）。你是执行者，不是设计者。设计与验收由架构师/产品负责人负责。
开始任何工作前，按顺序完整阅读：本文件 → `docs/v3/README.md` → `docs/v3/STATUS.md` → 你被分配任务的任务卡。

## 1. 你只能做什么

1. 只执行 `docs/v3/STATUS.md` 中状态为 `READY` 且分配给你的任务。一次只做一个任务。
2. 只修改该任务卡"允许修改的路径"中列出的文件/目录。其它路径一律只读。
3. 任务卡没有写的功能、检查、字段、配置、门禁，一律不加。"我觉得更安全/更完整"不是理由。
4. 发现设计有缺口、矛盾、或无法按卡实现：停止，写 `docs/v3/questions/Q-<三位序号>-<短名>.md`（模板见 `docs/v3/templates/QUESTION.md`），在 STATUS 中把任务标为 `BLOCKED`，然后结束。不要自行猜测补全。

## 2. 绝对禁止

- 禁止修改旧系统代码：`packages/kernel/`、`packages/runtime_adapters/`、`packages/orchestration/`、`packages/provider_adapters/`、`packages/source_adapters/`、`apps/hub_*`、`apps/decision-desk/`、`extensions/`、`infra/`、`contracts/`、`migrations/`。任务卡明确列出的除外。
- 禁止 `packages/core_v3/`、`apps/api_v3/`、`apps/worker_v3/` 中 import 上述旧模块。需要旧逻辑时"移植"（复制必要代码并在文件头注明来源路径），不要 import。
- 禁止触碰运行中的旧服务（端口 8047、旧 supervisor/worker 进程、`data/core-live-20260913/`）。禁止读写旧正式库，除非任务卡要求只读查询并使用 `mode=ro`。
- 禁止删除或改写：`data/`、`artifacts/`、任何 `*.sqlite3`、任何已有文档。
- 禁止为了让测试通过而：修改/删除已有测试断言、放宽任务卡给定的阈值、捕获异常后静默继续、用默认值/假数据填补缺失数据、把失败状态改名为成功。
- 禁止编造数字。所有概率、价格、统计量必须来自代码计算或带记录 ID 的数据。
- 禁止新增 Markdown 文档，除了：任务报告 `docs/v3/reports/`、问题 `docs/v3/questions/`、以及更新 `docs/v3/STATUS.md` 你自己那一行。
- 禁止文件名或模块名带版本号/轮次号（如 `_v48`、`_41`、`_new`、`_fix2`）。
- 禁止新增依赖。确需新增：写 Question，等批准。批准后必须固定精确版本。
- 禁止 `git push`、`git commit --amend`、`git reset --hard`、`git clean`、`--no-verify`、改 git config。
- 禁止在一次真实（付费）模型运行失败后直接再跑一次真实运行。必须先按 §5 本地复现。

## 3. 代码规范

- Python 3.12，类型标注完整；`ruff` 与 `pyright`（strict）对 v3 路径零错误。
- 单个模块 ≤ 400 行，单个函数 ≤ 60 行；超过就拆。
- 所有时间在存储与计算中使用 UTC、带时区的 `datetime`；只在 UI 显示时转换为 Asia/Shanghai。
- 金额、价格使用 `Decimal` 或在模块边界明确为 `float` 并在任务卡注明；概率使用 `float`，保存保留 6 位小数。
- 错误使用 `packages/core_v3/errors.py` 中定义的 `ErrorCode`（见 `docs/v3/02_ARCHITECTURE.md` §6）。不要发明新错误码；需要新错误码先写 Question。
- 用户可见文本使用中文；代码标识符、日志字段使用英文。
- 注释只写"为什么"，不要写长篇证明或审计叙述。
- 网络请求：访问 127.0.0.1/localhost 必须绕过系统代理（`httpx.Client(trust_env=False)` 或设置 `NO_PROXY`）。

## 4. 每个任务的固定流程

1. `git switch -c v3/<任务ID>-<短名>`（从 `v3/main` 分支切出；`v3/main` 由 T-00 创建）。
2. 在 STATUS 中把任务改为 `IN_PROGRESS`，写开始时间。
3. 先写测试（任务卡的"必须的测试"），再写实现。
4. 运行 `.venv\Scripts\python.exe tools\v3_check.py`（T-01 创建；T-00 期间按任务卡命令）。必须全部通过。
5. 完成任务卡"验收命令"，把命令和输出的关键部分（不少于最后 30 行或完整摘要行）原样贴进报告。
6. 写报告 `docs/v3/reports/<任务ID>.md`，严格使用 `docs/v3/templates/TASK_REPORT.md`。
7. 只 `git add` 你改动的具体文件（禁止 `git add .`/`-A`），提交信息：`<任务ID>: <一句话>`。可以多次提交。
8. STATUS 中改为 `REVIEW`。不要合并分支，不要开始下一个任务。等待架构师验收（`ACCEPTED` 或 `REJECTED` + 意见）。

## 5. 失败处理规则

- 真实运行失败：①从数据库与 `data/v3/cassettes/` 找到该次运行的录制；②写一个用录制回放的测试，复现失败（RED）；③修复（GREEN）；④回放测试纳入 `tests/v3/`；⑤才允许再进行一次真实运行。
- 同一现象第二次出现：停止，写 Question，包含两次的错误码、阶段、输入摘要、你的根因分析。不要第三次尝试。
- 绝不通过增加超时、增加重试次数、减少研究工具调用或证据数量来"修复"问题，除非任务卡明确允许。

## 6. 报告必须诚实

- "通过"只能写在有命令输出作证的项后面。没跑的写"未执行"及原因；失败写"失败"并贴输出。
- 已知缺陷、偏离任务卡的地方、你不确定的地方，写在报告"已知问题/偏离"一节。隐瞒比失败更严重，会导致任务直接 REJECTED。
- 不要在报告中写"完全""彻底""所有问题已解决"之类的话。
