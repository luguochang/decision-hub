"""v3 测试共享真实临时存储；固定时点与行情均为明确标记的合成样本。"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from packages.core_v3.feature_store.storage import Feature, FeatureStore
from packages.core_v3.research.cassette import CassetteStore
from packages.core_v3.research.state_machine import ResearchStore


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "decision_hub.sqlite3"


@pytest.fixture
def as_of() -> datetime:
    return datetime(2026, 1, 1, 12, tzinfo=UTC)


@pytest.fixture
def feature_store(db_path: Path) -> Iterator[FeatureStore]:
    with FeatureStore(db_path) as store:
        yield store


@pytest.fixture
def research_store(db_path: Path) -> ResearchStore:
    return ResearchStore(db_path)


@pytest.fixture
def cassette(db_path: Path, tmp_path: Path) -> CassetteStore:
    return CassetteStore(db_path, tmp_path / "cassettes")


@pytest.fixture
def db(
    db_path: Path,
    feature_store: FeatureStore,
    research_store: ResearchStore,
    cassette: CassetteStore,
) -> Iterator[sqlite3.Connection]:
    """先由各 store 初始化共享 schema，再暴露独立连接观察提交后的数据。"""
    with closing(sqlite3.connect(db_path)) as connection:
        yield connection


@pytest.fixture
def sample_feature(as_of: datetime) -> Feature:
    """仅为十进制精度测试样本，不代表真实市场报价。"""
    return Feature(
        feature_type="kline_1m",
        symbol="BTC-USDT-PERP",
        known_at=as_of - timedelta(minutes=1),
        data={"close": "123.4500", "synthetic": True},
        source_id="synthetic:fixture:kline_1m:1",
    )
