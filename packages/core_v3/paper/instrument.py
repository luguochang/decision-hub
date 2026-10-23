"""合约单位只读解释；原件核验与纯行解析分开，缺来源不补建。"""

import hashlib
import json
from datetime import datetime
from decimal import localcontext
from urllib.parse import parse_qsl, urlsplit

from pydantic import TypeAdapter

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.paper.execution_models import InstrumentSpec, VerifiedInstrument
from packages.core_v3.paper.models import PAPER_CONTEXT, Symbol, decimal_text, digest, number, utc
from packages.core_v3.research.artifacts import ArtifactStore
from packages.core_v3.research.state_machine import JsonValue

_JSON = TypeAdapter(dict[str, JsonValue])


def _uri(value: str, symbol: str, *, require_query: bool = False) -> None:
    uri = urlsplit(value)
    pairs = parse_qsl(uri.query, keep_blank_values=True)
    query = dict(pairs)
    if (
        uri.scheme != "https"
        or uri.netloc != "www.okx.com"
        or uri.path != "/api/v5/public/instruments"
        or uri.fragment
        or len(pairs) != len(query)
        or not set(query) <= {"instType", "instId"}
        or (require_query and query.get("instType") != "SWAP")
        or ("instType" in query and query["instType"] != "SWAP")
        or ("instId" in query and query["instId"] != symbol.replace("PERP", "SWAP"))
    ):
        raise ValueError("合约原件必须来自明确的OKX公开instrument路径与对应请求。")


def parse_instrument(
    raw: dict[str, JsonValue],
    *,
    symbol: str,
    known_at: datetime,
    artifact_observation_id: str,
    source_uri: str,
) -> InstrumentSpec:
    _uri(source_uri, symbol)
    return InstrumentSpec.model_validate(
        {
            "symbol": symbol,
            "known_at": known_at,
            "artifact_observation_id": artifact_observation_id,
            "source_uri": source_uri,
            "raw": raw,
        }
    )


def _checked(value: InstrumentSpec) -> InstrumentSpec:
    result = InstrumentSpec.model_validate(value.model_dump(mode="python", warnings="error"))
    _uri(result.source_uri, result.symbol)
    return result


def _positive(value: object) -> str:
    if not isinstance(value, str) or number(value) <= 0:
        raise ValueError("数量和价格必须是明确的正十进制原文。")
    return value


def _multiple(value: str, step: str) -> bool:
    numerator, denominator = number(value).as_integer_ratio()
    unit, scale = number(step).as_integer_ratio()
    return (numerator * scale) % (denominator * unit) == 0


def base_quantity(instrument: InstrumentSpec, contracts: object) -> str:
    checked, quantity = _checked(instrument), _positive(contracts)
    if number(quantity) < number(checked.minimum_contracts) or not _multiple(
        quantity, checked.lot_size
    ):
        raise ValueError("张数不满足真实lot/min，不自动缩量或取整。")
    with localcontext(PAPER_CONTEXT):
        return decimal_text(number(quantity) * number(checked.contract_value))


def validate_price(instrument: InstrumentSpec, price: object) -> str:
    checked, original = _checked(instrument), _positive(price)
    if not _multiple(original, checked.tick_size):
        raise ValueError("价格不满足真实tick，不自动四舍五入。")
    return original


def _unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("合约原件含重复JSON字段。")
        result[key] = value
    return result


def verify_instrument_observation(
    artifacts: ArtifactStore,
    *,
    observation_id: str,
    symbol: Symbol,
    as_of: datetime,
) -> VerifiedInstrument:
    original = artifacts.get_observation(observation_id)
    if original is None:
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND, "未找到实际合约原件。", reason="instrument_missing"
        )
    try:
        _uri(original.source_uri, symbol, require_query=True)
        if original.known_at > utc(as_of) or original.media_type != "application/json":
            raise ValueError("合约原件时点或媒体类型不匹配。")
        body = artifacts.read(original.content_sha256)
        json.loads(body, object_pairs_hook=_unique)
        response = _JSON.validate_json(body, strict=True)
        rows = response.get("data")
        if response.get("code") != "0" or not isinstance(rows, list):
            raise ValueError("合约响应未成功或缺少实际data。")
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("合约原始行结构无效。")
        found = [
            (index, row)
            for index, row in enumerate(rows)
            if isinstance(row, dict) and row.get("instId") == symbol.replace("PERP", "SWAP")
        ]
        if len(found) != 1:
            raise ValueError("合约身份不存在或有歧义。")
        index, row = found[0]
        instrument = parse_instrument(
            row,
            symbol=symbol,
            known_at=original.known_at,
            artifact_observation_id=observation_id,
            source_uri=original.source_uri,
        )
        return VerifiedInstrument(
            instrument=instrument,
            response_sha256=hashlib.sha256(body).hexdigest(),
            row_sha256=digest(row),
            row_index=index,
            source_id=original.source_id,
        )
    except (ValueError, TypeError, OverflowError) as error:
        raise CoreError(
            ErrorCode.REPLAY_MISMATCH,
            "实际合约原件未通过核验。",
            reason="instrument_original_invalid",
        ) from error
