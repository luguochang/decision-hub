# Q-004：错误码数量与异常基类名称冲突

## 问题信息

- **问题 ID:** Q-004
- **关联任务:** T-006、使用领域错误的 T-002 / T-003 / T-005
- **提出者:** Codex
- **提出时间:** 2026-10-23（Asia/Shanghai）
- **优先级:** HIGH
- **状态:** DECIDED（用户授权自主采用推荐方案）

## 问题描述

TASK_MASTER_LIST 的 T-006 要求 30 个错误码和 DecisionHubError 基类，02_ARCHITECTURE §6.1 却只给出 13 个精确枚举值与 CoreError 基类。AGENTS.md §3 要求使用架构定义的 ErrorCode，并明确“不要发明新错误码；需要新错误码先写 Question”。

## 现象 / 错误信息

架构列出的全部 13 个枚举值：

```text
FEATURE_NOT_FOUND = feature_not_found
FEATURE_IMMUTABLE_VIOLATION = feature_immutable_violation
PROBABILITY_SUM_INVALID = probability_sum_invalid
BASE_RATE_INSUFFICIENT = base_rate_insufficient
STAGE_TRANSITION_INVALID = stage_transition_invalid
DSH_SESSION_TIMEOUT = dsh_session_timeout
DSH_SESSION_CANCELLED = dsh_session_cancelled
EVIDENCE_INSUFFICIENT = evidence_insufficient
REVIEW_REJECTED = review_rejected
PAPER_INSUFFICIENT_EQUITY = paper_insufficient_equity
PAPER_POSITION_NOT_FOUND = paper_position_not_found
CASSETTE_NOT_FOUND = cassette_not_found
REPLAY_MISMATCH = replay_mismatch
```

基类构造契约为 CoreError(code: ErrorCode, message: str, **context)，保留 code/message/context，异常文字为 [code.value] message。

## 根因分析

总表的数量与名称尚未与具体架构同步；被架构引用的 03_DATA_CONTRACTS.md 不存在，无法从别处补齐另外 17 个定义。数量目标不构成自行设计错误分类的依据。

## 已尝试的方案

已完整核对总表、架构、核心需求与诊断；独立只读复核确认相同冲突。尚未发明额外错误码或别名，也未声称 T-006 已完成。

## 建议方案

以架构 §6.1 的 13 个 ErrorCode 与 CoreError 作为当前正式接口；本轮先测试并实现这部分。请确认 T-006 是否可依这 13 个定义验收，另 17 个在提供正式定义后另行补充。如果必须保留 30 个门槛，请提供额外 17 个名称、值和语义，并明确基类名称。

## 阻塞范围

冲突仅影响 T-006 的最终验收范围与命名，不停止 T-004、T-002 已定义的 Feature/查询部分，也不重新阻塞于旧 archive。错误类型的明确部分依架构推进；不将局部实现伪报为 30 个。

## 决策记录

用户最新指令：“后续所有文档里面有不合理的地方，你都自主按你推荐的决策不要什么都问我”。据此采用本问题建议：13 个架构已定义错误码与 CoreError 为 T-006 当前验收契约，不发明额外 17 个，不增加兼容别名。保持原始冲突记录供审查；后续领域确需错误码时，先记录明确语义再实现。

## 相关链接

- docs/v3/TASK_MASTER_LIST.md：T-006
- docs/v3/02_ARCHITECTURE.md：§6.1
- AGENTS.md：§3
