"""年度文档形状严格解析；403和月度未验证状态不因测试升级。"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from packages.core_v3.errors import CoreError
from packages.core_v3.feature_store.calendar_parser import parse_calendar
from packages.core_v3.research.artifacts import ArtifactStore
from tests.v3.feature_store.test_calendar_bls_support import BLS_HTML, bls_source
from tests.v3.feature_store.test_calendar_support import tzif


def test_bls_yearly_docshape_preserves_full_date_reference_and_pinned_dst(tmp_path: Path) -> None:
    source = bls_source(ArtifactStore(tmp_path / "case.db", tmp_path / "raw"))
    result = parse_calendar(BLS_HTML, source, tzif())
    assert len(result) == 1
    item = result[0]
    assert item.schedule.scheduled_at == datetime(2026, 11, 12, 13, 30, tzinfo=UTC)
    assert item.schedule.binding.reference == "October 2026" and item.row_index == 0


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Thursday, November 12, 2026", b"Friday, November 12, 2026"),
        (b"Thursday, November 12, 2026", b"November 12"),
        (b"Thursday, November 12, 2026", b"Thursday, November 12, 2027"),
        (b"All times are Eastern Time.", b"Timezone unknown."),
        (b"<th>Release</th>", b"<th>Other</th>"),
        (b"08:30 AM", b"08:30"),
        (b"for October 2026", b"for September 2026"),
    ],
)
def test_bls_docshape_does_not_infer_missing_or_inconsistent_identity(
    tmp_path: Path,
    old: bytes,
    new: bytes,
) -> None:
    source = bls_source(ArtifactStore(tmp_path / "case.db", tmp_path / "raw"))
    with pytest.raises(CoreError):
        parse_calendar(BLS_HTML.replace(old, new), source, tzif())
