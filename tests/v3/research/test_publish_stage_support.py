"""同一临时研究从事前成本到独立批准，所有外部会话均为明确合成。"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from packages.core_v3.reporting.storage import ReportStore
from packages.core_v3.research.state_machine import ResearchStage

from .test_review_stage import review_runner
from .test_review_stage_support import ReviewHarness
from .test_review_stage_support import plan_harness as plan_harness
from .test_review_stage_support import review_harness as review_harness


@dataclass
class PublicationHarness:
    review: ReviewHarness
    reports: ReportStore
    directory: Path


@pytest.fixture
async def publication_harness(review_harness: ReviewHarness, tmp_path: Path) -> PublicationHarness:
    complete = await review_runner(review_harness).run_until("r1", ResearchStage.REVIEW)
    assert complete.stage is ResearchStage.PUBLISH
    directory = tmp_path / "reports"
    reports = ReportStore(review_harness.forecast.env.runs.db_path, directory)
    return PublicationHarness(review_harness, reports, directory)
