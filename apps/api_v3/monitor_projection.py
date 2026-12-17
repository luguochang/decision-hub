"""严格 HTTP JSON 和固定安全错误，不解析凭据或建立任何 Store。"""

import json
import math
import re
import sqlite3
from collections.abc import Callable
from decimal import DecimalException
from pathlib import Path
from typing import NoReturn, Protocol

from fastapi import HTTPException, Request
from pydantic import ValidationError

from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.monitoring.models import MonitorModel


class DatabaseDependency(Protocol):
    db_path: Path


def selected_path(
    explicit: Path | None,
    dependencies: tuple[DatabaseDependency | None, ...],
    default: Callable[[], Path],
) -> Path:
    path = (
        explicit
        or next((item.db_path for item in dependencies if item is not None), None)
        or default()
    ).resolve()
    if any(item is not None and item.db_path != path for item in dependencies):
        raise ValueError("API 注入的存储必须位于同一显式数据库。")
    return path


def fail(
    status: int, reason: str, message: str, code: ErrorCode = ErrorCode.STAGE_TRANSITION_INVALID
) -> NoReturn:
    raise HTTPException(
        status_code=status, detail={"code": code.value, "reason": reason, "message": message}
    )


def invoke[T](action: Callable[[], T]) -> T:
    try:
        return action()
    except CoreError as error:
        if error.context.get("reason") in (
            "monitor_page_limit_invalid",
            "monitor_cursor_invalid",
            "monitor_history_cursor_invalid",
            "monitor_template_condition_invalid",
        ):
            fail(422, "monitor_query_invalid", "查询参数无效，请检查页数、游标或条件。", error.code)
        if error.code is ErrorCode.FEATURE_NOT_FOUND:
            fail(404, "monitor_resource_not_found", "未找到可用的监控资料。", error.code)
        fail(
            409,
            "monitor_conflict_or_integrity_error",
            "监控已变化或资料核验未通过，请刷新并复核。",
            error.code,
        )
    except (ValueError, TypeError, DecimalException):
        fail(422, "monitor_input_or_record_invalid", "监控参数或已存资料格式无效。")
    except (sqlite3.Error, OSError):
        fail(503, "monitor_storage_unavailable", "监控存储暂不可用。")


def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("重复JSON键。")
        result[key] = value
    return result


def constant(_: str) -> NoReturn:
    raise ValueError("非有限JSON。")


def finite(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("非有限JSON。")
    return result


async def parse_command[T: MonitorModel](
    request: Request, model: type[T], origins: tuple[str, ...]
) -> T:
    origin = request.headers.get("origin")
    if origin is not None and origin not in origins:
        fail(403, "monitor_origin_forbidden", "此来源不能修改监控。")
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        fail(415, "monitor_json_required", "请使用 JSON 提交监控命令。")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 65536:
            fail(413, "monitor_body_too_large", "监控命令超过允许大小。")
    try:
        json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=constant,
            parse_float=finite,
        )
        return model.model_validate_json(raw)
    except (ValueError, UnicodeError, ValidationError, RecursionError, DecimalException):
        fail(422, "monitor_command_invalid", "监控命令格式无效，请检查定义、ID 和时钟。")


def query_integer(request: Request, name: str, *, default: int | None) -> int | None:
    value = request.query_params.get(name)
    if value is None:
        return default
    if not re.fullmatch(r"[0-9]{1,10}", value):
        fail(422, "monitor_query_invalid", "查询页数或游标格式无效。")
    return int(value)
