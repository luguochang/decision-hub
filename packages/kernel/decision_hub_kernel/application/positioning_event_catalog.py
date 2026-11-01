"""Small source catalog; measured grades are independent of requested priority."""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Grade = Literal["S", "A", "B"]
CATALOG_PATH = Path(__file__).resolve().parents[4] / "packs/events/catalog.v1.yaml"


def grade_from_measurement(ratio: float | None, sample_count: int) -> Grade | None:
    """Executor's frozen boundaries, independent of requested priority."""
    if ratio is None or sample_count < 12:
        return None
    return "S" if ratio >= 1.50 else "A" if ratio >= 1.15 else "B"


class CatalogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    family: str
    title: str
    publisher: str
    frequency: str
    beijing_time: str
    requested_grade: Grade
    measured_grade: Grade | None = None
    measured_vol_ratio: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    average_btc_impact: float | None = None
    sample_count: int = Field(default=0, ge=0)
    source_url: str
    coverage: dict[str, Any] = Field(default_factory=lambda: {"status": "not_measured"})

    @model_validator(mode="after")
    def honest_measurement(self) -> "CatalogEntry":
        if self.measured_grade is not None and (
            self.sample_count < 12 or self.measured_vol_ratio is None
        ):
            raise ValueError("event_measurement_insufficient")
        if not self.source_url.startswith("https://"):
            raise ValueError("event_source_https_required")
        return self


def load_catalog(path: Path = CATALOG_PATH) -> list[CatalogEntry]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if value["schema_version"] != "event-catalog.v1":
        raise ValueError("event_catalog_schema_invalid")
    rows = [CatalogEntry.model_validate(row) for row in value["catalog"]]
    if len({r.family for r in rows}) != len(rows):
        raise ValueError("event_catalog_duplicate_family")
    return rows


def event_title(family: str) -> str:
    aliases = {"fred-cpi": "cpi", "employment": "nfp", "personal_income": "pce"}
    name = aliases.get(family, family)
    return next((r.title for r in load_catalog() if r.family == name), "已登记事件")
