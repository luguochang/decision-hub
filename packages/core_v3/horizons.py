"""期限只接受预声明的三个精确值；公开入口可另行限制开放范围。"""

from typing import Literal

type Horizon = Literal["4h", "24h", "72h"]


def parse_horizon(value: object) -> Horizon:
    if type(value) is not str or value not in ("4h", "24h", "72h"):
        raise ValueError("研究期限必须为 4h、24h 或 72h。")
    if value == "4h":
        return "4h"
    if value == "24h":
        return "24h"
    return "72h"


def horizon_hours(value: Horizon) -> int:
    return {"4h": 4, "24h": 24, "72h": 72}[parse_horizon(value)]
