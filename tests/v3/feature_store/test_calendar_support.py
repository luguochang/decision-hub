"""结构匹配官方页面的合成样本；真实原件另在 D 证据目录验证。"""

import os
from datetime import UTC, date, datetime
from importlib.resources import files
from pathlib import Path

from packages.core_v3.feature_store.calendar_models import (
    CalendarSourceSpec,
    EventBinding,
    TimezonePolicy,
)
from packages.core_v3.research.artifacts import ArtifactStore

AT = datetime(2026, 10, 24, tzinfo=UTC)
TZ_SHA = "d7f2206b3a45989fc9ad63d558922532fa7352280d5f87176bf1db79cb1d1fa9"
FED_HTML = b"""<h2>October 2026</h2><h4>FOMC Meetings</h4>
<div class="row"><div class="col-xs-2"><p>2:00 p.m.</p></div>
<div class="col-xs-7"><p>FOMC Meeting</p><p>Two-day meeting, October 27 - 28</p></div>
<div class="col-xs-3"><p>28</p></div></div>
<div class="row"><div class="col-xs-2"><p>2:30 p.m.</p></div>
<div class="col-xs-7"><p>FOMC Press Conference</p></div>
<div class="col-xs-3"><p>28</p></div></div>"""
BEA_HTML = b"""<table><thead><tr><th>Year 2026</th></tr></thead><tbody>
<tr class="scheduled-releases-type-press"><td><div class="release-date">October 29</div>
<small>8:30 AM</small></td><td class="release-title">
GDP (Advance Estimate), 3rd Quarter 2026</td></tr>
<tr class="scheduled-releases-type-press"><td><div class="release-date">October 29</div>
<small>8:30 AM</small></td><td class="release-title">
Personal Income and Outlays, September 2026</td></tr>
</tbody></table>"""


def tzif() -> bytes:
    for value in os.environ.get("PYTHONTZPATH", "").split(os.pathsep):
        path = Path(value) / "America/New_York"
        if value and path.is_file():
            return path.read_bytes()
    return files("tzdata").joinpath("zoneinfo/America/New_York").read_bytes()


def source(artifacts: ArtifactStore, agency: str = "FED") -> CalendarSourceSpec:
    host = "www.federalreserve.gov" if agency == "FED" else "www.bea.gov"
    support = artifacts.put(
        b"SYNTHETIC timezone policy: source wall clock is Eastern.",
        source_id=f"synthetic-timezone:{agency}",
        source_uri=f"https://{host}/synthetic-timezone-policy",
        known_at=AT,
        media_type="text/html",
    )
    policy = TimezonePolicy(
        policy_id=f"synthetic-ny:{agency}",
        known_at=AT,
        tzdata_version="2026.5",
        tzif_sha256=TZ_SHA,
        supporting_observation_ids=(support.observation_id,),
    )
    if agency == "FED":
        bindings = (binding("meeting"), binding("press"))
        return CalendarSourceSpec(
            source_id="synthetic:fed:2026-10",
            agency="FED",
            kind="fed_monthly",
            source_uri="https://www.federalreserve.gov/newsevents/2026-october.htm",
            year=2026,
            month=10,
            coverage_start=date(2026, 10, 1),
            coverage_end=date(2026, 10, 31),
            configured_at=AT,
            timezone_policy=policy,
            bindings=bindings,
        )
    return CalendarSourceSpec(
        source_id="synthetic:bea:2026",
        agency="BEA",
        kind="bea_yearly",
        source_uri="https://www.bea.gov/news/schedule/full",
        year=2026,
        month=None,
        coverage_start=date(2026, 1, 1),
        coverage_end=date(2026, 12, 31),
        configured_at=AT,
        timezone_policy=policy,
        bindings=(binding("gdp"), binding("pce")),
    )


def binding(kind: str) -> EventBinding:
    values = {
        "meeting": (
            "FOMC",
            "decision",
            "none",
            "FOMC Meeting",
            "Two-day meeting, October 27 - 28",
            ("us.fomc.target_upper",),
        ),
        "press": ("FOMC", "press_conference", "none", "FOMC Press Conference", "", ()),
        "gdp": (
            "GDP",
            "release",
            "advance",
            "GDP (Advance Estimate)",
            "3rd Quarter 2026",
            ("us.gdp.qoq_annualized",),
        ),
        "pce": (
            "PCE",
            "release",
            "none",
            "Personal Income and Outlays",
            "September 2026",
            ("us.pce.headline.mom", "us.pce.core.mom", "us.pce.headline.yoy", "us.pce.core.yoy"),
        ),
    }
    family, phase, stage, title, reference, metrics = values[kind]
    return EventBinding.model_validate(
        {
            "release_key": f"synthetic:{kind}:2026",
            "event_group_key": "synthetic:group:2026",
            "family": family,
            "phase": phase,
            "release_stage": stage,
            "title": title,
            "reference": reference,
            "metric_ids": metrics,
        }
    )
