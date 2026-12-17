"""官方文档列语义的合成HTML，不是HTTP200实际DOM原件。"""

from datetime import date

from packages.core_v3.feature_store.calendar_models import (
    CalendarSourceSpec,
    EventBinding,
    TimezonePolicy,
)
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.feature_store.test_calendar_support import AT, TZ_SHA

BLS_HTML = b"""<html><h1>2026 Release Calendar</h1><table>
<thead><tr><th>Date</th><th>Time</th><th>Release</th></tr></thead><tbody>
<tr><td>Thursday, November 12, 2026</td><td>08:30 AM</td>
<td>Consumer Price Index for October 2026</td></tr></tbody></table>
<p>All times are Eastern Time.</p><p>SYNTHETIC DOCSHAPE, not captured source</p></html>"""


def bls_source(artifacts: ArtifactStore) -> CalendarSourceSpec:
    support = artifacts.put(
        b"SYNTHETIC BLS document policy: All times are Eastern Time.",
        source_id="synthetic:bls:eastern-policy",
        source_uri="https://www.bls.gov/synthetic-timezone-policy",
        known_at=AT,
        media_type="text/html",
    )
    return CalendarSourceSpec(
        source_id="synthetic:bls:year2026",
        agency="BLS",
        kind="bls_yearly",
        source_uri="https://www.bls.gov/schedule/2026/home.htm",
        year=2026,
        month=None,
        coverage_start=date(2026, 1, 1),
        coverage_end=date(2026, 12, 31),
        configured_at=AT,
        timezone_policy=TimezonePolicy(
            policy_id="synthetic:bls:ny2026.5",
            known_at=AT,
            tzdata_version="2026.5",
            tzif_sha256=TZ_SHA,
            supporting_observation_ids=(support.observation_id,),
        ),
        bindings=(
            EventBinding(
                release_key="synthetic:cpi:2026-10",
                event_group_key="synthetic:cpi:physical:2026-10",
                family="CPI",
                phase="release",
                release_stage="none",
                title="Consumer Price Index",
                reference="October 2026",
                metric_ids=("us.cpi.headline.mom", "us.cpi.core.mom"),
            ),
        ),
    )
