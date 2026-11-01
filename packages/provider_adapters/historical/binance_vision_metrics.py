"""Offline positioning corpus; numeric fields remain source decimal strings."""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

BASE = 'https://data.binance.vision/data/futures/um'
DATASETS = ('metrics', 'klines_1m', 'klines_1h', 'funding')
KLINE_FIELDS = ('open_time', 'open', 'high', 'low', 'close', 'volume', 'close_time',
                'quote_volume', 'count', 'taker_buy_volume', 'taker_buy_quote_volume', 'ignore')
Sleep = Callable[[float], Awaitable[None]]


def days(start: date, end: date) -> Iterator[date]:
    for offset in range((end - start).days + 1):
        yield start + timedelta(days=offset)


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.part')
    temporary.write_bytes(payload)
    temporary.replace(path)


def timestamp(raw: str) -> datetime:
    return datetime.fromtimestamp(int(raw) / 1000, UTC)


def coverage(dataset: str, day: str, rows: list[dict[str, str]]) -> dict[str, Any]:
    minutes = {'metrics': 5, 'klines_1m': 1, 'klines_1h': 60, 'dvol': 60}
    if dataset == 'funding':
        intervals = {int(row['funding_interval_hours']) for row in rows}
        if len(intervals) != 1 or not 1 <= min(intervals) <= 24 or 24 % min(intervals):
            return {'expected_rows': -1, 'missing_period_ends': [],
                    'coverage_status': 'variable_funding_interval_unverified'}
        step = timedelta(hours=min(intervals))
    else:
        step = timedelta(minutes=minutes[dataset])
    midnight = datetime.fromisoformat(day).replace(tzinfo=UTC)
    offset = timedelta(0) if dataset in ('metrics', 'funding') else step
    expected = {(midnight + offset + i * step).isoformat()
                for i in range(int(timedelta(days=1) / step))}
    actual = {row['period_end'] for row in rows}
    if dataset == 'funding':
        # Settlement processing can occur milliseconds after the scheduled boundary.
        # Check interval occupancy without changing the original availability time.
        actual = {(midnight + ((datetime.fromisoformat(value) - midnight) // step) * step
                   ).isoformat() for value in actual}
    return {'expected_rows': len(expected), 'missing_period_ends': sorted(expected - actual),
            'coverage_status': 'complete' if actual == expected else 'partial',
            'coverage_basis': 'source_interval_buckets' if dataset == 'funding' else 'exact_grid'}


async def request(client: httpx.AsyncClient, url: str, sleep: Sleep) -> httpx.Response:
    for attempt in range(3):
        try:
            response = await client.get(url)
            response.raise_for_status()
            return response
        except (httpx.HTTPStatusError, httpx.RequestError) as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                if exc.response.status_code not in (429, 500, 502, 503, 504):
                    raise
            if attempt == 2:
                raise RuntimeError(f'retry_exhausted:{url}:{type(exc).__name__}') from exc
            retry_after = (exc.response.headers.get('Retry-After', '0')
                           if isinstance(exc, httpx.HTTPStatusError) else '0')
            delay = float(retry_after) if retry_after.isdigit() else 0.0
            await sleep(min(30, max(delay, 2.0 ** attempt)))
    raise AssertionError('unreachable')


class Store:
    def __init__(self, root: Path, symbol: str, dataset: str, start: date, end: date) -> None:
        if symbol not in ('BTCUSDT', 'ETHUSDT') or start > end:
            raise ValueError('symbol_or_range_invalid')
        self.root, self.dataset, self.start, self.end = root / symbol, dataset, start, end
        self.path = self.root / 'manifest.json'
        self.manifest: dict[str, Any] = (json.loads(self.path.read_text(encoding='utf-8'))
                                        if self.path.exists() else
                                        {'schema': 'positioning-history.v1', 'symbol': symbol,
                                         'datasets': {}})
        self.state = self.manifest['datasets'].setdefault(dataset, {
            'files': {}, 'sources': {}, 'failures': {}, 'checksum_failures': []})
        self.state.update(start=start.isoformat(), end=end.isoformat())
        for entry in (*self.state['files'].values(), *self.state['sources'].values()):
            path = self.root / entry['filename']
            if not path.is_file() or digest(path) != entry['sha256']:
                raise ValueError(f'integrity_failed:{path}')
            if 'checksum_filename' in entry:
                check = self.root / entry['checksum_filename']
                if not check.is_file() or digest(check) != entry['checksum_sha256']:
                    raise ValueError(f'integrity_failed:{check}')

    def save(self) -> None:
        self.manifest['updated_at'] = datetime.now(UTC).isoformat()
        atomic(self.path, json.dumps(self.manifest, indent=2, ensure_ascii=False).encode())

    def source(self, name: str, payload: bytes, url: str, checksum: bytes | None = None
               ) -> dict[str, Any]:
        path = self.root / 'raw' / self.dataset / name
        raw_hash = hashlib.sha256(payload).hexdigest()
        if path.exists() and digest(path) != raw_hash:
            raise ValueError(f'integrity_source_conflict:{path}')
        if not path.exists():
            atomic(path, payload)
        entry = {'filename': path.relative_to(self.root).as_posix(), 'sha256': raw_hash,
                 'bytes': len(payload), 'source_url': url,
                 'downloaded_at': datetime.now(UTC).isoformat()}
        if checksum is not None:
            check_path = path.with_suffix(path.suffix + '.CHECKSUM')
            atomic(check_path, checksum)
            entry.update(checksum_filename=check_path.relative_to(self.root).as_posix(),
                         checksum_sha256=hashlib.sha256(checksum).hexdigest())
        self.state['sources'][name] = entry
        return entry

    def rows(self, grouped: dict[str, list[dict[str, str]]], source: dict[str, Any]) -> None:
        for day, rows in grouped.items():
            if not self.start.isoformat() <= day <= self.end.isoformat():
                continue
            rows.sort(key=lambda row: row['period_end'])
            ends = [row['period_end'] for row in rows]
            if len(set(ends)) != len(ends):
                raise ValueError(f'duplicate_period:{day}')
            stream = io.StringIO(newline='')
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
            payload = stream.getvalue().encode()
            path = self.root / self.dataset / f'{day}.csv'
            sha = hashlib.sha256(payload).hexdigest()
            if path.exists() and digest(path) != sha:
                raise ValueError(f'integrity_daily_conflict:{path}')
            if not path.exists():
                atomic(path, payload)
            self.state['files'][day] = {
                'filename': path.relative_to(self.root).as_posix(), 'sha256': sha,
                'bytes': len(payload), 'row_count': len(rows), 'period_end_min': min(ends),
                'period_end_max': max(ends), **coverage(self.dataset, day, rows),
                'source_url': source['source_url'], 'source_sha256': source['sha256'],
                'downloaded_at': source['downloaded_at']}

    def summary(self) -> dict[str, Any]:
        wanted = [day.isoformat() for day in days(self.start, self.end)]
        entries = {day: self.state['files'][day] for day in wanted if day in self.state['files']}
        missing = [day for day in wanted if day not in entries]
        partial = [day for day, e in entries.items() if e['coverage_status'] != 'complete']
        result = {'dataset': self.dataset, 'start': self.start.isoformat(),
                  'end': self.end.isoformat(), 'expected_days': len(wanted), 'files': len(entries),
                  'rows': sum(e['row_count'] for e in entries.values()),
                  'bytes': sum(e['bytes'] for e in entries.values()),
                  'raw_files': len(self.state['sources']),
                  'raw_bytes': sum(e['bytes'] for e in self.state['sources'].values()),
                  'missing_dates': missing, 'partial_dates': partial,
                  'checksum_failures': self.state['checksum_failures'],
                  'failures': self.state['failures']}
        self.state['summary'] = result
        self.save()
        return result


def archive_rows(payload: bytes, dataset: str, symbol: str) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        members = [name for name in archive.namelist() if name.endswith('.csv')]
        if len(members) != 1:
            raise ValueError('archive_member_invalid')
        text = archive.read(members[0]).decode('utf-8-sig')
    fields = KLINE_FIELDS if dataset.startswith('klines') and text[:1].isdigit() else None
    for row in csv.DictReader(io.StringIO(text), fieldnames=fields):
        if None in row or any(value is None for value in row.values()):
            raise ValueError('archive_columns_invalid')
        if dataset == 'metrics':
            end = datetime.fromisoformat(row['create_time']).replace(tzinfo=UTC)
            if row['symbol'] != symbol:
                raise ValueError('archive_symbol_mismatch')
            day = end.date()
        elif dataset == 'funding':
            end = timestamp(row['calc_time'])
            day = end.date()
        else:
            opened = timestamp(row['open_time'])
            end = opened + timedelta(minutes=1 if dataset == 'klines_1m' else 60)
            if timestamp(row['close_time']) + timedelta(milliseconds=1) != end:
                raise ValueError('kline_period_invalid')
            day = opened.date()
        grouped.setdefault(day.isoformat(), []).append({'period_end': end.isoformat(), **row})
    if not grouped:
        raise ValueError('archive_empty')
    return grouped


def archive_urls(symbol: str, dataset: str, start: date, end: date,
                 *, daily: bool = False) -> list[str]:
    if dataset == 'metrics':
        return [f'{BASE}/daily/metrics/{symbol}/{symbol}-metrics-{day}.zip'
                for day in days(start, end)]
    kind, interval = ('fundingRate', '') if dataset == 'funding' else (
        'klines', '/' + dataset.split('_')[1])
    suffix = '-fundingRate' if dataset == 'funding' else '-' + dataset.split('_')[1]
    cadence = 'daily' if daily else 'monthly'
    periods = ([str(day) for day in days(start, end)] if daily else
               sorted({day.strftime('%Y-%m') for day in days(start, end)}))
    return [f'{BASE}/{cadence}/{kind}/{symbol}{interval}/'
            f'{symbol}{suffix}-{period}.zip' for period in periods]


async def fetch_archive(store: Store, client: httpx.AsyncClient, url: str,
                        symbol: str, sleep: Sleep) -> bool:
    name = url.rsplit('/', 1)[1]
    try:
        if name in store.state['sources']:
            source = store.state['sources'][name]
            payload = (store.root / source['filename']).read_bytes()
        else:
            payload = (await request(client, url, sleep)).content
            checksum = (await request(client, url + '.CHECKSUM', sleep)).content
            declaration = checksum.decode().split()
            if (len(declaration) != 2 or declaration[1].lstrip('*') != name
                    or declaration[0] != hashlib.sha256(payload).hexdigest()):
                store.state['checksum_failures'].append(url)
                raise ValueError('checksum_mismatch')
            source = store.source(name, payload, url, checksum)
        rows = archive_rows(payload, store.dataset, symbol)
        store.rows(rows, source)
        source['row_count'] = sum(map(len, rows.values()))
        store.state['failures'].pop(url, None)
        store.save()
        return True
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        store.state['failures'][url] = str(exc)
        store.save()
        return False


async def _download(store: Store, symbol: str, client: httpx.AsyncClient,
                    concurrency: int, today: date, sleep: Sleep) -> dict[str, Any]:
    urls = iter(archive_urls(symbol, store.dataset, store.start, store.end))
    stopped = False
    async def worker() -> None:
        nonlocal stopped
        while not stopped:
            url = next(urls, None)
            if url is None:
                return
            await fetch_archive(store, client, url, symbol, sleep)
            stopped = stopped or 'retry_exhausted' in store.state['failures'].get(url, '')
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    # Only the latest two months may lack a not-yet-published monthly archive.
    recent = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if store.dataset.startswith('klines') and not stopped:
        for day in days(max(store.start, recent), store.end):
            if day.isoformat() not in store.state['files']:
                url = archive_urls(symbol, store.dataset, day, day, daily=True)[0]
                await fetch_archive(store, client, url, symbol, sleep)
                if 'retry_exhausted' in store.state['failures'].get(url, ''):
                    break
    return store.summary()


async def download(root: Path, symbol: str, dataset: str, start: date, end: date, *,
                   client: httpx.AsyncClient | None = None, concurrency: int = 4,
                   today: date | None = None, sleep: Sleep = asyncio.sleep) -> dict[str, Any]:
    if not 1 <= concurrency <= 4:
        raise ValueError('concurrency_must_be_1_to_4')
    if dataset not in DATASETS:
        raise ValueError('dataset_invalid')
    store = Store(root, symbol, dataset, start, end)
    current_day = today or datetime.now(UTC).date()
    if client is not None:
        return await _download(store, symbol, client, concurrency, current_day, sleep)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as network:
        return await _download(store, symbol, network, concurrency, current_day, sleep)


def arguments(*, dvol: bool = False) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='离线历史数据集，只写指定D盘目录')
    parser.add_argument('--symbol', choices=('BTCUSDT', 'ETHUSDT'), required=True)
    if not dvol:
        parser.add_argument('--dataset', choices=DATASETS, required=True)
    parser.add_argument('--start', type=date.fromisoformat, default=date(2022, 1, 1))
    parser.add_argument('--end', type=date.fromisoformat,
                        default=datetime.now(UTC).date() - timedelta(days=1))
    parser.add_argument('--output', type=Path, default=Path('D:/DH-positioning-data'))
    args = parser.parse_args()
    if args.output.resolve().drive.upper() != 'D:' or args.end >= datetime.now(UTC).date():
        parser.error('输出必须在D盘，截止日必须早于UTC今日')
    return args


if __name__ == '__main__':
    args = arguments()
    result = asyncio.run(download(args.output, args.symbol, args.dataset, args.start, args.end))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(2 if any('retry_exhausted' in f for f in result['failures'].values()) else 0)
