"""自包含的技术回放结果；传输语义不冒充历史预测效果。"""

import html
from collections import Counter
from datetime import datetime
from pathlib import Path

from packages.core_v3.evaluation.replay_models import CaseResult, SuiteRegistration, SuiteResult
from packages.core_v3.evaluation.replay_registration import write_bytes


def aggregate(
    registration: SuiteRegistration,
    digest: str,
    cases: tuple[CaseResult, ...],
    *,
    started_at: datetime,
    finished_at: datetime,
    elapsed_seconds: float,
) -> SuiteResult:
    counts = Counter(item.status for item in cases)
    actual = {item.operation_id for item in cases if item.audited_actual_failure}
    strata = Counter(
        item.source_stratum
        for item in cases
        if item.audited_actual_failure and item.source_stratum is not None
    )
    return SuiteResult(
        suite_id=registration.suite_id,
        registration_sha256=digest,
        origin_catalog_sha256=registration.origin_catalog.sha256,
        started_at=started_at,
        finished_at=finished_at,
        elapsed_seconds=elapsed_seconds,
        cases=cases,
        registered=len(cases),
        matched=counts["matched"],
        mismatched=counts["mismatched"],
        unavailable=counts["unavailable"],
        corrupt=counts["corrupt"],
        audited_actual_unique_failures=len(actual),
        source_strata=dict(strata),
        qualified_thirty_failures=len(actual) >= registration.required_actual_failures
        and counts["matched"] == len(cases),
    )


def write_report(output: Path, result: SuiteResult) -> None:
    payload = result.model_dump_json(indent=2)
    write_bytes(output / "result.json", payload.encode())
    rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(value))}</td>"
            for value in (
                case.case_id,
                case.status,
                case.reason,
                case.observed.code if case.observed else "未知",
                case.source_provenance or "合成或未审计来源",
                case.audited_actual_failure,
            )
        )
        + "</tr>"
        for case in result.cases
    )
    gate = "通过" if result.qualified_thirty_failures else "未通过"
    text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>历史录制回放评估</title>
<style>body{{font:16px sans-serif;margin:2em;line-height:1.5}}
td,th{{border:1px solid #ccc;padding:.4em}}table{{border-collapse:collapse}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere}}</style>
<h1>历史录制回放评估</h1><p>登记 {result.registered}；匹配 {result.matched}；
不匹配 {result.mismatched}；缺失 {result.unavailable}；损坏 {result.corrupt}。</p>
<p>经独立来源目录确认的不同失败运行：{result.audited_actual_unique_failures}；
30例门槛：{gate}。</p>
<p>仅回放已记录的交互与语义结果。旧关联传输保持 request_correlated_unverified，
不证明原生来源、重跑旧业务内部根因、历史PIT、预测准确度或长期评分。</p>
<table><tr><th>用例</th><th>结果</th><th>原因</th><th>观察错误</th>
<th>来源层级</th><th>实际失败计数</th></tr>{rows}</table>
<details><summary>完整JSON与哈希引用</summary><pre>{html.escape(payload)}</pre></details></html>"""
    write_bytes(output / "report.html", text.encode())
