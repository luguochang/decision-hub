import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from packages.provider_adapters.macro_market.macro_history import (
    available_at,
    download_macro_history,
    load_release_rules,
    read_macro_history,
)


def test_h41_is_not_visible_before_release_and_handles_dst() -> None:
    rules = load_release_rules()
    assert available_at("WALCL", date(2026, 10, 28), rules) == datetime(
        2026, 10, 29, 20, 30, tzinfo=UTC
    )
    assert available_at("WALCL", date(2026, 3, 4), rules).hour == 21
    assert available_at("WALCL", date(2026, 3, 11), rules).hour == 20
    assert available_at("WALCL", date(2026, 10, 28), rules).hour == 20
    assert available_at("WALCL", date(2026, 11, 4), rules).hour == 21


def test_business_day_and_holiday_roll_forward() -> None:
    rules = load_release_rules()
    assert available_at("SOFR", date(2026, 7, 2), rules) == datetime(
        2026, 7, 6, 12, tzinfo=UTC
    )
    assert available_at("VIXCLS", date(2026, 10, 30), rules) == datetime(
        2026, 11, 2, tzinfo=UTC
    )
    assert available_at("WALCL", date(2026, 11, 25), rules) == datetime(
        2026, 11, 27, 21, 30, tzinfo=UTC
    )


def test_unknown_release_mode_is_not_guessed() -> None:
    rules = load_release_rules()
    rules["rules"]["h41"]["mode"] = "unknown"
    with pytest.raises(ValueError, match="release_mode"):
        available_at("WALCL", date(2026, 10, 28), rules)


@pytest.mark.asyncio
async def test_download_manifest_units_missing_and_partial_failure(tmp_path: Path) -> None:
    def response(request: httpx.Request) -> httpx.Response:
        series = request.url.params["id"]
        if series == "SOFR":
            return httpx.Response(503)
        return httpx.Response(200, text=f"observation_date,{series}\n2021-12-31,2\n"
                              "2026-10-21,1000\n2026-10-28,.\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        manifest = await download_macro_history(
            tmp_path, client=client, series_ids=("WALCL", "SOFR")
        )
    assert manifest["series"]["SOFR"]["status"] == "failed"
    item = manifest["series"]["WALCL"]
    assert item["row_count"] == 2
    assert item["missing_count"] == 1
    assert len(item["sha256"]) == 64
    assert item["url"].startswith("https://fred.stlouisfed.org/graph/fredgraph.csv?")
    assert item["downloaded_at"].endswith("+00:00")
    history, gaps = read_macro_history(tmp_path)
    assert history["WALCL"][0].value == 1000
    assert history["WALCL"][1].value is None
    assert "SOFR" in gaps
    assert not (tmp_path / "SOFR.csv").exists()


def test_read_rejects_tampered_csv(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        '{"series":{"WALCL":{"status":"ok","sha256":"bad"}}}', encoding="utf-8"
    )
    (tmp_path / "WALCL.csv").write_text("tampered", encoding="utf-8")
    history, gaps = read_macro_history(tmp_path)
    assert "WALCL" not in history
    assert "WALCL" in gaps


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["rules", "schema", "unit", "count", "structure"])
async def test_read_rejects_inconsistent_manifest(tmp_path: Path, change: str) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, text="observation_date,WALCL\n2026-10-28,6750000\n"
    ))) as client:
        manifest = await download_macro_history(tmp_path, client=client, series_ids=("WALCL",))
    if change == "rules":
        manifest["rules_sha256"] = "changed"
    elif change == "schema":
        manifest["schema_version"] = "wrong"
    elif change == "unit":
        manifest["series"]["WALCL"]["source_unit"] = "billion_usd"
    elif change == "count":
        manifest["series"]["WALCL"]["row_count"] = 999
    else:
        manifest = None
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    history, gaps = read_macro_history(tmp_path)
    assert "WALCL" not in history
    assert "WALCL" in gaps
