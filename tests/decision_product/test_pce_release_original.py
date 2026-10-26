"""Genuine newly captured pages plus explicitly controlled in-memory mutations."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from bs4 import BeautifulSoup

if TYPE_CHECKING:
    from packages.kernel.decision_hub_kernel.ports.pce_release import PceRelease

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/sources/pce-release-originals"
URL = "https://www.bea.gov/news/2026/personal-income-and-outlays-august-2026"


def parse(body: bytes, url: str = URL) -> PceRelease:
    assert importlib.util.find_spec(
        "packages.kernel.decision_hub_kernel.ports.pce_release"
    ) is not None, "pce_release_parser_missing"
    from packages.kernel.decision_hub_kernel.ports.pce_release import parse_pce_release

    return parse_pce_release(body, source_url=url)


def original(year: int = 2026) -> bytes:
    return (FIXTURES / f"bea-pio-august-{year}.original.html").read_bytes()


def controlled() -> bytes:
    # A controlled transcript, not a downloaded BEA page or historical PIT.
    return b"""<article about="/news/2026/personal-income-and-outlays-august-2026">
    <div class="release-embargo"><div class="field--name-field-release-date">
    EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Wednesday, September 30, 2026
    </div><div>BEA 26-43</div></div>
    <h1>Personal Income and Outlays, August 2026</h1><div class="release-body">
    <p>Personal income increased 9.9 percent. Current-dollar PCE increased 8.8 percent.</p>
    <p>From the preceding month, the PCE price index for August increased 0.3 percent.
    Excluding food and energy, the PCE price index increased 0.2 percent.</p>
    <p>From the same month one year ago, the PCE price index for August increased 3.4 percent.
    Excluding food and energy, the PCE price index increased 3.0 percent from one year ago.</p>
    <table><thead><tr><th>Personal Income and Related Measures
    [Percent change from preceding month]</th></tr></thead><tbody>
    <tr><td></td><td>July</td><td>August</td></tr>
    <tr><td>Current-dollar PCE</td><td>8.7</td><td>8.8</td></tr>
    <tr><td>PCE price index</td><td>0.1</td><td>0.3</td></tr>
    <tr><td>PCE price index excluding food and energy</td><td>0.1</td><td>0.2</td></tr>
    </tbody></table>
    <p>Prior months were revised; those are not this release reference month.</p>
    <p>Next release: October 29, 2026, at 8:30 a.m. EDT</p></div></article>"""


@pytest.mark.parametrize(
    ("year", "release_id", "day", "headline_yoy", "core_yoy", "sha"),
    [
        (2026, "BEA 26-43", 30, "3.4", "3.0",
         "f5899b8b0ceff2af6de0844b1e32fc605f430740cc761c8abbc3b24246debc00"),
        (2025, "BEA 25-41", 26, "2.7", "2.9",
         "626f574dbe6cc06492dcbfa7dea35109269730692f7125d3756dfa0f472e7729"),
    ],
)
def test_genuine_pages_keep_four_price_values_and_publication_identity(
    year: int, release_id: str, day: int, headline_yoy: str, core_yoy: str, sha: str,
) -> None:
    raw = original(year)
    capture = json.loads((FIXTURES / f"bea-pio-august-{year}.capture.json").read_text())
    assert hashlib.sha256(raw).hexdigest() == capture["sha256"] == sha
    assert capture["historical_first_known"] is None
    result = parse(raw, f"https://www.bea.gov/news/{year}/personal-income-and-outlays-august-{year}")
    assert result.reference_period == f"{year}-08"
    assert result.release_number == release_id
    assert result.released_at == datetime(year, 9, day, 12, 30, tzinfo=UTC)
    assert result.raw_body_hash == sha
    assert result.unit == "percent"
    assert (result.headline_mom, result.core_mom) == (Decimal("0.3"), Decimal("0.2"))
    assert (result.headline_yoy, result.core_yoy) == (Decimal(headline_yoy), Decimal(core_yoy))
    for field in ("headline_mom", "core_mom"):
        with pytest.raises(FrozenInstanceError):
            setattr(result, field, Decimal("99"))


def test_controlled_transcript_uses_current_price_column_not_income_or_prior_revision() -> None:
    value = parse(controlled())
    assert (value.headline_mom, value.core_mom) == (Decimal("0.3"), Decimal("0.2"))


def test_controlled_negative_and_explicit_zero_keep_published_precision() -> None:
    raw = controlled().replace(b"increased 0.3 percent", b"decreased 0.10 percent")
    raw = raw.replace(b"increased 0.2 percent", b"increased 0.00 percent")
    raw = raw.replace(b"<td>0.3</td>", b"<td>-0.10</td>")
    raw = raw.replace(b"<td>0.2</td>", b"<td>0.00</td>")
    value = parse(raw)
    assert str(value.headline_mom) == "-0.10"
    assert str(value.core_mom) == "0.00"


def test_controlled_delayed_release_never_derives_reference_month_from_publication() -> None:
    raw = controlled().replace(b"Wednesday, September 30, 2026", b"Wednesday, December 30, 2026")
    raw = raw.replace(b"a.m. EDT", b"a.m. EST")
    value = parse(raw)
    assert value.reference_period == "2026-08"
    assert value.released_at == datetime(2026, 12, 30, 13, 30, tzinfo=UTC)


def test_controlled_decimal_is_independent_of_global_decimal_context_precision() -> None:
    number = b"0.1234567890123456789012345678901234"
    raw = controlled().replace(b"increased 0.3 percent", b"increased " + number + b" percent")
    raw = raw.replace(b"<td>0.3</td>", b"<td>" + number + b"</td>")
    assert str(parse(raw).headline_mom) == number.decode()


def test_controlled_cross_year_release_keeps_explicit_reference_year() -> None:
    raw = controlled().replace(b"Wednesday, September 30, 2026", b"Friday, January 15, 2027")
    raw = raw.replace(b"a.m. EDT", b"a.m. EST").replace(b"BEA 26-43", b"BEA 27-01")
    raw = raw.replace(b'about="/news/2026/', b'about="/news/2027/')
    value = parse(raw, URL.replace("/news/2026/", "/news/2027/"))
    assert value.reference_period == "2026-08"
    assert value.released_at == datetime(2027, 1, 15, 13, 30, tzinfo=UTC)


def test_controlled_release_cannot_describe_a_future_reference_month() -> None:
    raw = controlled().replace(b"Wednesday, September 30, 2026", b"Tuesday, February 17, 2026")
    raw = raw.replace(b"a.m. EDT", b"a.m. EST")
    with pytest.raises(ValueError, match="pce_release_identity"):
        parse(raw)


def test_controlled_url_release_year_is_publishers_local_year_not_utc_rollover() -> None:
    raw = controlled().replace(b"8:30 a.m. EDT, Wednesday, September 30, 2026",
                               b"11:30 p.m. EST, Thursday, December 31, 2026")
    value = parse(raw)
    assert value.reference_period == "2026-08"
    assert value.released_at == datetime(2027, 1, 1, 4, 30, tzinfo=UTC)


def test_controlled_reference_column_is_selected_by_label_not_last_position() -> None:
    raw = controlled().replace(b"<td>July</td><td>August</td>", b"<td>August</td><td>July</td>")
    raw = raw.replace(b"<td>0.1</td><td>0.3</td>", b"<td>0.3</td><td>0.1</td>")
    raw = raw.replace(b"<td>0.1</td><td>0.2</td>", b"<td>0.2</td><td>0.1</td>")
    assert (parse(raw).headline_mom, parse(raw).core_mom) == (Decimal("0.3"), Decimal("0.2"))


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        (b"for August increased 0.3", b"for July increased 0.3", "pce_release_price_paragraph"),
        (b"PCE price index for August", b"current-dollar PCE for August",
         "pce_release_price_paragraph"),
        (b"increased 0.3 percent", b"increased 0.3 percentage points",
         "pce_release_price_paragraph"),
        (b"increased 0.2 percent", b"was unchanged", "pce_release_price_paragraph"),
        (b"increased 0.3 percent", b"increased -0.3 percent", "pce_release_price_paragraph"),
        (b"<td>0.3</td>", b"<td>9.9</td>", "pce_release_table"),
        (b"<td>August</td>", b"<td>July</td>", "pce_release_table"),
        (b"<td>PCE price index</td>", b"<td>Real PCE</td>", "pce_release_table"),
        (b"Wednesday, September 30", b"Thursday, September 30", "pce_release_clock"),
        (b"a.m. EDT", b"a.m. EST", "pce_release_clock"),
        (b"8:30 a.m. EDT, Wednesday, September 30, 2026",
         b"2:30 a.m. EST, Sunday, March 8, 2026", "pce_release_clock"),
        (b"8:30 a.m. EDT", b"13:30 a.m. EDT", "pce_release_clock"),
        (b"8:30 a.m. EDT", b"8:61 a.m. EDT", "pce_release_clock"),
        (b"EMBARGOED UNTIL RELEASE AT", b"", "pce_release_clock"),
        (b"BEA 26-43", b"BEA 25-43", "pce_release_identity"),
        (b"<h1>Personal Income and Outlays, August 2026</h1>", b"", "pce_release_identity"),
        (b"about=\"/news/2026/", b"about=\"/news/2025/", "pce_release_identity"),
    ],
)
def test_controlled_missing_wrong_or_conflicting_inputs_are_rejected(
    old: bytes, new: bytes, error: str,
) -> None:
    assert old in controlled()
    with pytest.raises(ValueError, match=error):
        parse(controlled().replace(old, new))


@pytest.mark.parametrize("selector", ["h1", ".release-embargo", "p", "table"])
def test_controlled_duplicate_identity_or_price_blocks_are_rejected(selector: str) -> None:
    soup = BeautifulSoup(controlled(), "html.parser")
    if selector == "p":
        nodes = soup.select("p")
        node = nodes[1]
    else:
        node = soup.select_one(selector)
    assert node is not None
    node.insert_after(BeautifulSoup(str(node), "html.parser"))
    with pytest.raises(ValueError, match="pce_release_"):
        parse(str(soup).encode())


@pytest.mark.parametrize("url", [
    URL.replace("https:", "http:"), URL.replace("www.bea.gov", "bea.gov.evil.example"),
    URL + "?revision=old", URL + "#new", URL.replace("august-2026", "july-2026"),
    URL.replace("www.bea.gov", "user:pass@www.bea.gov"),
    URL + "\n",
])
def test_controlled_foreign_or_mismatched_url_is_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="pce_release_(source|identity)"):
        parse(controlled(), url)


@pytest.mark.parametrize(
    "body", [b"", b"\xff", b"x" * (2 * 1024 * 1024 + 1)],
    ids=["empty", "non_utf8", "oversized"],
)
def test_invalid_or_oversized_document_is_rejected(body: bytes) -> None:
    with pytest.raises(ValueError, match="pce_release_document"):
        parse(body)
