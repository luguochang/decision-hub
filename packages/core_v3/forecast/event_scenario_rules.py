"""事前零带政策与数值向量分类，不把关系解释成经济或资产中性。"""

from packages.core_v3.forecast.event_scenario_models import MetricSurprise


def vector(metrics: tuple[MetricSurprise, ...]) -> str | None:
    relations = {item.relation for item in metrics}
    if None in relations:
        return None
    if len(relations) != 1:
        return "mixed"
    return {
        "above_consensus": "all_above",
        "below_consensus": "all_below",
        "in_line_numeric": "all_inline",
    }[str(next(iter(relations)))]
