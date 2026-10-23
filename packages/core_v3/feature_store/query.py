"""实时与历史研究均从同一个时点查询入口读取冻结特征。"""

from datetime import datetime

from packages.core_v3.feature_store.storage import DEFAULT_DB_PATH, Feature, FeatureStore


def get_features_as_of(symbol: str, as_of: datetime, feature_types: list[str]) -> list[Feature]:
    with FeatureStore(DEFAULT_DB_PATH) as store:
        return store.get_features_as_of(symbol, as_of, feature_types)
