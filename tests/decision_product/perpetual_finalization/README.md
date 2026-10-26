# 永续 Graph 最终化原 C22 本地交付测试包

本目录封装 `D:/DH-perpetual-finalization01/tests` 的原三份测试及其 harness。保留原测试名称、参数化、完整业务函数 AST 和全部 `assert` AST；未新增测试。测试文件内的 `owner`、`foreign`、`run`、`session`、固定时间、原始 `{}` 字节及 SHA 都是既有合成夹具。原 `data/` 为空，这组测试不需要外部 raw/canonical 数据、账号数据、历史 SQLite 或产品源码副本。

## 源码与依赖

- `DECISION_HUB_TEST_SOURCE_ROOT` 可指定完整 checkout。不设置时，从当前工作目录及其父目录推导含 `pyproject.toml`、`packages/` 的 repo root，并检查本范围必要源文件。
- 当前可用完整 Main 是 `E:/project/study/codex/dsh/decision-hub`。`D:/DecisionHub-legacy-incremental` 是依赖不完整的增量树，不能作为这组测试的完整源码根。请从 Main 的 cwd 运行，或显式指定 Main / 其他完整 checkout。
- 使用该完整 checkout 已安装的 Python 3.12 环境及 `pyproject.toml` 依赖。不安装新依赖、不复制依赖树。直接依赖为 contracts 模型、kernel application/persistence/ports、orchestration Graph/owned_work 及其真实传递依赖；另需原 `research_graph_recipe` 导入解析器。`source-pins.json` 列出六份原 Main22 SHA 和必要完整性文件。
- `load_candidate(name, relative)` 接口保留，`MAIN` 与 `CANDIDATE` 都指向所选完整根；内部仅 `importlib.import_module` 正常导入。原来源断言保留。无候选 overlay、`sys.modules` 替换或 `__file__` 改写。
- conftest 在开始前核六源实际字节 SHA，在收集结束及会话结束核所有已加载 `packages` / `apps` 模块的真实路径、import spec origin 与 SHA；同名来源或字节在本会话内改变会失败。额外共享模块也必须来自所选完整根。
- 旧 `FINALIZATION_BASELINE=1` 不属于本交付范围，harness 会明确拒绝；无需设置旧 `FINALIZATION_PHYSICAL_MAIN` / `FINALIZATION_PROVENANCE`。

## 复现命令（不要求额外重复已完成的统一执行）

从 PowerShell 运行，使用未存在的输出子目录，以保留 create-only 来源收据：

```powershell
$source = 'E:/project/study/codex/dsh/decision-hub'
$package = 'D:/DecisionHub-legacy-incremental/tests/decision_product/perpetual_finalization'
$env:DECISION_HUB_TEST_SOURCE_ROOT = $source
$env:DECISION_HUB_TEST_OUTPUT_ROOT = 'D:/DH-delivery-tests-package01/finalization/replay01'
$env:DECISION_HUB_DATA_DIR = Join-Path $env:DECISION_HUB_TEST_OUTPUT_ROOT 'runtime-data'
$env:PYTHONDONTWRITEBYTECODE = '1'
Set-Location -LiteralPath $source
& "$source/.venv/Scripts/python.exe" -B -X utf8 -m pytest $package `
  -c "$source/pyproject.toml" `
  --confcutdir 'D:/DecisionHub-legacy-incremental/tests/decision_product' `
  -q -o addopts= `
  -o "cache_dir=$env:DECISION_HUB_TEST_OUTPUT_ROOT/pytest-cache" `
  --basetemp "$env:DECISION_HUB_TEST_OUTPUT_ROOT/tmp"
```

`DECISION_HUB_TEST_OUTPUT_ROOT` 必须是所选源码和本测试包之外的私有目录。`Database(url=tmp)` 构造函数仍会创建其默认 data 目录，因此 `DECISION_HUB_DATA_DIR` 必须指向上述输出根的 `runtime-data`；harness 会设置这个值，并拒绝其他显式值。`-B`、`PYTHONDONTWRITEBYTECODE`、私有 `cache_dir` / `basetemp` 避免把缓存、日志或临时数据库写到 Main。`--confcutdir` 避免加载不完整增量树上层 `tests/conftest.py`，本目录 conftest 仍正常加载。

运行时 provenance 写到 `$env:DECISION_HUB_TEST_OUTPUT_ROOT/perpetual-finalization/loaded-sources.json`。终端输出由调用方保存到同一私有输出根。可与相邻历史材料包在统一命令中执行同范围 42 项；这里的单包命令仅说明这组原 C22 的复现方法，不要求额外重复执行。

## 原证据与包装检查

`evidence/original/` 按原字节保留 `scope-final.json` 以及原 Main22 的 terminal、stdout、loaded-sources。原实际执行时间为 `2026-10-26T12:44:41.0978566Z` 至 `12:44:52.3848494Z`，终端 `returncode=0`，原 stdout 为 `22 passed in 9.39s`。这次包装没有重新执行它；原 Main22 通过证据不会被包装静态检查或后续统一运行替代、改写。

`packaging-verification.json` 记录原文件 SHA、测试名清单、22 个参数化 item 的静态计数、全部断言和完整业务测试函数 AST 对比、源 SHA 核对，以及保留的既有合成夹具信息。所有 pytest 运行结果仍以调用方真实 terminal 为准。

静态包装检查实际确认 12 个原测试定义、22 个参数化 item、23 个原断言 AST 全等，六源 SHA 与原 Main22 provenance 相同。经后续明确授权，仅整理过 `test_finalization_fences.py` 顶层 imports；最后按 Main cwd 和显式 Main `--config` 的规则排序后，fences 与 source_closure 两文件均与原件逐字相同。`load_candidate` 仅补 `Any` 返回及反射模块注解，正常 import 的运行值与原来源断言不变。

最终按 Main cwd、Main Python、`ruff check --no-cache --config <Main>/pyproject.toml` 检查全目录为 0。此前私有证据 cwd 会影响 known-first-party 分类，不作为最终统一规则。四个显式 Python 文件的 basic Pyright 实际仍有 3 条既有业务类型诊断：fences 的 SQLAlchemy `FromClause.create` 一条，以及 source_closure 的协议与 Literal 容器两条；loader 新引入的两条 nullable `__file__` 诊断已消除。未为处理这些旧类型诊断改变业务函数，未声明 strict 清零。

本包执行者仅执行静态检查，没有单独重跑 C22。主执行者在 `2026-10-26T13:46:54.703202Z` 启动唯一统一 Python 执行，原 C22 与历史材料 20 项合计 `42 passed in 32.67s`、exit 0；随后 event guard 和 Host 两项均 exit 0。实际 terminal 位于 `D:/DH-delivery-tests-package01/regression/`。统一通过后仅授权整理三个文件的顶层 imports，再次静态确认业务函数和原断言不变，没有重复业务测试；原 Main22 证据仍独立保留。

本包证明范围是既有合成 proof / 私有真实 SQLite writer 与许可栅栏、取消、来源闭包。它不构成真实研究、Provider、模型、金融结果、正式库、旧 Run 补写、normal 构建或最终项目交付认证。
