"""Hourly DVOL history, raw JSON pages plus daily CSV, no database writes."""
from __future__ import annotations

import asyncio
import calendar
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from packages.provider_adapters.historical.binance_vision_metrics import (
    Sleep,
    Store,
    arguments,
    request,
    timestamp,
)

BASE = 'https://www.deribit.com/api/v2/public/get_volatility_index_data'


def page_rows(payload: bytes, start: int, end: int) -> tuple[list[dict[str, str]], int | None]:
    result = json.loads(payload)['result']
    rows: list[dict[str, str]] = []
    for raw in result['data']:
        if len(raw) != 5:
            raise ValueError('dvol_row_invalid')
        point = int(raw[0])
        if point < start or point > end:
            continue
        if point % 3600000 or any(not Decimal(str(v)).is_finite() for v in raw[1:]):
            raise ValueError('dvol_value_or_time_invalid')
        # The API calls it a candle timestamp without specifying open/close.
        # Waiting one resolution avoids claiming the closing value at its start.
        rows.append({'period_end': (timestamp(str(point)) + timedelta(hours=1)).isoformat(),
                     **dict(zip(('timestamp', 'open', 'high', 'low', 'close'),
                                map(str, raw), strict=True))})
    continuation = result['continuation']
    if continuation is not None and (not isinstance(continuation, int) or continuation >= end):
        raise ValueError('dvol_continuation_not_decreasing')
    return rows, continuation


async def month(store: Store, client: httpx.AsyncClient, currency: str,
                start: date, end: date, sleep: Sleep) -> bool:
    lower = int(datetime.combine(start, datetime.min.time(), UTC).timestamp() * 1000)
    upper = int(datetime.combine(end + timedelta(days=1), datetime.min.time(), UTC).timestamp()
                * 1000) - 1
    cursor = upper
    selected: dict[str, dict[str, str]] = {}
    sources: list[dict[str, Any]] = []
    try:
        while cursor >= lower:
            name = f'{currency}-{lower}-{cursor}.json'
            url = str(httpx.URL(BASE, params={'currency': currency, 'resolution': '3600',
                                             'start_timestamp': lower, 'end_timestamp': cursor}))
            if name in store.state['sources']:
                source = store.state['sources'][name]
                payload = (store.root / source['filename']).read_bytes()
            else:
                payload = (await request(client, url, sleep)).content
                source = store.source(name, payload, url)
            rows, continuation = page_rows(payload, lower, cursor)
            sources.append(source)
            source['row_count'] = len(rows)
            for row in rows:
                key = row['timestamp']
                if key in selected and row != selected[key]:
                    raise ValueError('dvol_conflicting_duplicate')
                selected[key] = row
            store.save()
            if continuation is None or continuation < lower:
                break
            cursor = continuation
        grouped: dict[str, list[dict[str, str]]] = {}
        for row in selected.values():
            day = timestamp(row['timestamp']).date().isoformat()
            grouped.setdefault(day, []).append(row)
        # Daily rows can span pages: retain the complete page chain for provenance.
        store.rows(grouped, sources[0])
        for day in grouped:
            store.state['files'][day]['source_pages'] = [s['filename'] for s in sources]
        store.state['failures'].pop(start.isoformat(), None)
        store.save()
        return True
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        store.state['failures'][start.isoformat()] = str(exc)
        store.save()
        return False


async def _download(store: Store, symbol: str, client: httpx.AsyncClient,
                    sleep: Sleep) -> dict[str, Any]:
    store.state['timestamp_semantics'] = (
        'Original API timestamp retained; period_end=timestamp+3600s conservatively; '
        'official endpoint does not specify candle open/close timestamp semantics.')
    cursor = store.start
    while cursor <= store.end:
        month_end = cursor.replace(day=calendar.monthrange(cursor.year, cursor.month)[1])
        end = min(month_end, store.end)
        await month(store, client, symbol.removesuffix('USDT'), cursor, end, sleep)
        if 'retry_exhausted' in store.state['failures'].get(cursor.isoformat(), ''):
            break
        cursor = end + timedelta(days=1)
    return store.summary()


async def download(root: Path, symbol: str, start: date, end: date, *,
                   client: httpx.AsyncClient | None = None,
                   sleep: Sleep = asyncio.sleep) -> dict[str, Any]:
    store = Store(root, symbol, 'dvol', start, end)
    if client is not None:
        return await _download(store, symbol, client, sleep)
    async with httpx.AsyncClient(timeout=30) as network:
        return await _download(store, symbol, network, sleep)


if __name__ == '__main__':
    args = arguments(dvol=True)
    result = asyncio.run(download(args.output, args.symbol, args.start, args.end))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(2 if any('retry_exhausted' in f for f in result['failures'].values()) else 0)
