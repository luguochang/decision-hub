"""纯时钟算术不等于来源时间已被证明，实际 TE 公布延迟仍为未知。"""

from datetime import timedelta

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.forecast.event_scenario_models import PublicationWindow
from packages.core_v3.forecast.event_surprise import publication_latency
from tests.v3.events.test_surprise_math import NOW


@pytest.mark.parametrize("seconds,want", [(0, True), (300, True), (301, False)])
def test_exact_publication_deadline_includes_three_hundred_seconds(
    seconds: int, want: bool
) -> None:
    window = PublicationWindow(earliest=NOW, latest=NOW, evidence_observation_id="e" * 64)
    assert publication_latency(window, NOW + timedelta(seconds=seconds)) == (
        str(seconds),
        str(seconds),
        want,
    )


def test_coarse_publication_time_uses_worst_case_upper_bound() -> None:
    window = PublicationWindow(
        earliest=NOW, latest=NOW + timedelta(seconds=60), evidence_observation_id="e" * 64
    )
    assert publication_latency(window, NOW + timedelta(seconds=320)) == ("260", "320", False)


def test_negative_latency_is_a_clock_error_instead_of_zero() -> None:
    window = PublicationWindow(earliest=NOW, latest=NOW, evidence_observation_id="e" * 64)
    with pytest.raises(CoreError):
        publication_latency(window, NOW - timedelta(microseconds=1))
