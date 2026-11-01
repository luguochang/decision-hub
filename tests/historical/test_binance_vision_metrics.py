from __future__ import annotations

import csv
import hashlib
import importlib
import io
import json
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

DAY = date(2022, 1, 1)
MS = 1640995200000
METRICS = (
    'create_time,symbol,sum_open_interest,sum_open_interest_value,'
    'count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,'
    'count_long_short_ratio,sum_taker_long_short_vol_ratio\n'
    '2022-01-01 00:00:00,BTCUSDT,10,100,1.1,1.2,1.3,1.4\n'
)


def module(name: str = 'binance_vision_metrics') -> Any:
    return importlib.import_module(f'packages.provider_adapters.historical.{name}')


def archive(text: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as zipped:
        zipped.writestr('fixture.csv', text)
    return output.getvalue()


def read_rows(root: Path, dataset: str, day: str = '2022-01-01') -> list[dict[str, str]]:
    with (root / 'BTCUSDT' / dataset / f'{day}.csv').open(newline='') as stream:
        return list(csv.DictReader(stream))


def client_for(payload: bytes, calls: list[str], *, corrupt: bool = False) -> httpx.AsyncClient:
    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        checksum = ('0' * 64 if corrupt else hashlib.sha256(payload).hexdigest())
        body = f'{checksum}  {request.url.path.split("/")[-1][:-9]}\n'.encode()
        return httpx.Response(200, content=body if str(request.url).endswith('.CHECKSUM')
                              else payload)
    return httpx.AsyncClient(transport=httpx.MockTransport(respond))


async def download(root: Path, client: httpx.AsyncClient, dataset: str = 'metrics',
                   end: date = DAY) -> Any:
    return await module().download(root, 'BTCUSDT', dataset, DAY, end, client=client)


@pytest.mark.asyncio
async def test_local_zip_parses_original_fields_and_period_end(tmp_path: Path) -> None:
    calls: list[str] = []
    async with client_for(archive(METRICS), calls) as client:
        summary = await download(tmp_path, client)
    row = read_rows(tmp_path, 'metrics')[0]
    assert row['period_end'] == '2022-01-01T00:00:00+00:00'
    assert row['sum_open_interest_value'] == '100'
    assert row['sum_toptrader_long_short_ratio'] == '1.2'
    assert summary['files'] == 1 and summary['rows'] == 1
    manifest = json.loads((tmp_path / 'BTCUSDT/manifest.json').read_text())
    info = manifest['datasets']['metrics']['files']['2022-01-01']
    assert info['row_count'] == 1 and info['source_url'].endswith('2022-01-01.zip')
    path = tmp_path / 'BTCUSDT' / info['filename']
    assert info['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert datetime.fromisoformat(info['downloaded_at']).tzinfo is not None
    assert summary['partial_dates'] == ['2022-01-01']


@pytest.mark.asyncio
async def test_checksum_mismatch_is_rejected_without_daily_output(tmp_path: Path) -> None:
    async with client_for(archive(METRICS), [], corrupt=True) as client:
        summary = await download(tmp_path, client)
    assert summary['files'] == 0 and summary['missing_dates'] == ['2022-01-01']
    assert len(summary['checksum_failures']) == 1
    assert not list((tmp_path / 'BTCUSDT/metrics').glob('*.csv'))


@pytest.mark.asyncio
async def test_missing_day_stays_a_gap_not_a_fabricated_row(tmp_path: Path) -> None:
    payload = archive(METRICS)
    base = client_for(payload, [])
    async def respond(request: httpx.Request) -> httpx.Response:
        if '2022-01-02' in str(request.url):
            return httpx.Response(404)
        return await base.send(request)
    async with base, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        summary = await download(tmp_path, client, end=date(2022, 1, 2))
    assert summary['missing_dates'] == ['2022-01-02']
    assert summary['files'] == 1
    assert not (tmp_path / 'BTCUSDT/metrics/2022-01-02.csv').exists()


@pytest.mark.asyncio
async def test_resume_hashes_existing_files_and_does_not_request_again(tmp_path: Path) -> None:
    calls: list[str] = []
    async with client_for(archive(METRICS), calls) as client:
        await download(tmp_path, client)
        count = len(calls)
        summary = await download(tmp_path, client)
    assert len(calls) == count == 2
    assert summary['files'] == 1


@pytest.mark.asyncio
async def test_resume_detects_tampered_daily_file(tmp_path: Path) -> None:
    async with client_for(archive(METRICS), []) as client:
        await download(tmp_path, client)
        (tmp_path / 'BTCUSDT/metrics/2022-01-01.csv').write_text('tampered')
        with pytest.raises(ValueError, match='integrity'):
            await download(tmp_path, client)


@pytest.mark.asyncio
@pytest.mark.parametrize('dataset,period_end', [
    ('klines_1m', '2022-01-01T00:01:00+00:00'),
    ('klines_1h', '2022-01-01T01:00:00+00:00'),
])
async def test_klines_use_monthly_archive_and_end_not_open_time(
    tmp_path: Path, dataset: str, period_end: str,
) -> None:
    interval = 60000 if dataset == 'klines_1m' else 3600000
    payload = archive(f'{MS},1,2,0.5,1.5,2,{MS+interval-1},3,1,1,1.5,0\n')
    calls: list[str] = []
    async with client_for(payload, calls) as client:
        await download(tmp_path, client, dataset)
    assert '/monthly/klines/' in calls[0]
    assert read_rows(tmp_path, dataset)[0]['period_end'] == period_end


@pytest.mark.asyncio
async def test_funding_keeps_rate_time_and_interval(tmp_path: Path) -> None:
    calls: list[str] = []
    payload = archive(f'calc_time,funding_interval_hours,last_funding_rate\n{MS},8,0.0001\n')
    async with client_for(payload, calls) as client:
        summary = await download(tmp_path, client, 'funding')
    assert '/monthly/fundingRate/' in calls[0]
    assert calls[0].endswith('/BTCUSDT-fundingRate-2022-01.zip')
    row = read_rows(tmp_path, 'funding')[0]
    assert row['period_end'] == '2022-01-01T00:00:00+00:00'
    assert row['last_funding_rate'] == '0.0001' and row['funding_interval_hours'] == '8'
    assert summary['partial_dates'] == ['2022-01-01']


@pytest.mark.asyncio
async def test_recent_month_gap_falls_back_to_daily_klines(tmp_path: Path) -> None:
    calls: list[str] = []
    payload = archive(f'{MS},1,2,0.5,1.5,2,{MS+59999},3,1,1,1.5,0\n')
    base = client_for(payload, calls)
    async def respond(request: httpx.Request) -> httpx.Response:
        if '/monthly/' in str(request.url):
            return httpx.Response(404)
        return await base.send(request)
    async with base, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await module().download(tmp_path, 'BTCUSDT', 'klines_1m', DAY, DAY,
                                        client=client, today=date(2022, 2, 1))
    assert result['files'] == 1 and result['missing_dates'] == []
    assert '/daily/klines/' in calls[0]


@pytest.mark.asyncio
async def test_rate_limit_has_bounded_backoff_and_records_failure(tmp_path: Path) -> None:
    calls: list[str] = []
    pauses: list[float] = []
    async def pause(seconds: float) -> None:
        pauses.append(seconds)
    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(429, headers={'Retry-After': '1'})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await module().download(tmp_path, 'BTCUSDT', 'metrics', DAY, DAY,
                                        client=client, sleep=pause)
    assert len(calls) == 3 and pauses == [1.0, 2.0]
    assert result['missing_dates'] == ['2022-01-01']
    assert result['failures']


@pytest.mark.asyncio
async def test_oversized_concurrency_is_rejected_before_network(tmp_path: Path) -> None:
    async with client_for(b'', []) as client:
        with pytest.raises(ValueError, match='concurrency'):
            await module().download(tmp_path, 'BTCUSDT', 'metrics', DAY, DAY,
                                    client=client, concurrency=5)


@pytest.mark.asyncio
async def test_dvol_paginates_continuation_and_preserves_end_time(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        result = ({'data': [[MS+3600000, 50, 52, 49, 51]], 'continuation': MS}
                  if len(calls) == 1 else
                  {'data': [[MS, 49, 51, 48, 50]], 'continuation': None})
        return httpx.Response(200, json={'jsonrpc': '2.0', 'result': result})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        summary = await module('deribit_dvol').download(tmp_path, 'BTCUSDT', DAY, DAY,
                                                       client=client)
        count = len(calls)
        await module('deribit_dvol').download(tmp_path, 'BTCUSDT', DAY, DAY, client=client)
    assert len(calls) == count == 2
    assert calls[0].url.params['resolution'] == '3600'
    assert calls[1].url.params['end_timestamp'] == str(MS)
    rows = read_rows(tmp_path, 'dvol')
    assert [row['period_end'] for row in rows] == [
        '2022-01-01T01:00:00+00:00', '2022-01-01T02:00:00+00:00']
    assert rows[0]['timestamp'] == str(MS)
    assert summary['rows'] == 2 and summary['partial_dates'] == ['2022-01-01']


@pytest.mark.asyncio
async def test_dvol_empty_response_reports_missing_day(tmp_path: Path) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, json={'result': {'data': [], 'continuation': None}},
    ))) as client:
        result = await module('deribit_dvol').download(tmp_path, 'ETHUSDT', DAY, DAY,
                                                      client=client)
    assert result['files'] == 0 and result['missing_dates'] == ['2022-01-01']


@pytest.mark.asyncio
async def test_symbol_mismatch_rejects_metrics_file(tmp_path: Path) -> None:
    async with client_for(archive(METRICS.replace('BTCUSDT', 'ETHUSDT')), []) as client:
        result = await download(tmp_path, client)
    assert result['files'] == 0 and result['failures']


@pytest.mark.asyncio
async def test_resume_reaches_failed_second_file_after_cached_first_file(tmp_path: Path) -> None:
    failed = True
    async def pause(seconds: float) -> None:
        return None
    def respond(request: httpx.Request) -> httpx.Response:
        if failed and '2022-01-02' in str(request.url):
            return httpx.Response(429)
        text = METRICS.replace('2022-01-01', '2022-01-02') if '2022-01-02' in str(
            request.url) else METRICS
        payload = archive(text)
        name = request.url.path.rsplit('/', 1)[1].removesuffix('.CHECKSUM')
        check = f'{hashlib.sha256(payload).hexdigest()}  {name}\n'.encode()
        return httpx.Response(200, content=check if str(request.url).endswith('.CHECKSUM')
                              else payload)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first = await module().download(tmp_path, 'BTCUSDT', 'metrics', DAY, date(2022, 1, 2),
                                         client=client, concurrency=1, sleep=pause)
        assert first['missing_dates'] == ['2022-01-02']
        failed = False
        second = await module().download(tmp_path, 'BTCUSDT', 'metrics', DAY, date(2022, 1, 2),
                                          client=client, concurrency=1, sleep=pause)
    assert second['missing_dates'] == [] and second['files'] == 2
    assert second['failures'] == {}


@pytest.mark.asyncio
async def test_dvol_resume_reaches_failed_second_month(tmp_path: Path) -> None:
    failed = True
    async def pause(seconds: float) -> None:
        return None
    def respond(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params['start_timestamp'])
        if failed and start > MS:
            return httpx.Response(429)
        return httpx.Response(200, json={'result': {
            'data': [[start, 50, 52, 49, 51]], 'continuation': None}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await module('deribit_dvol').download(tmp_path, 'BTCUSDT', DAY, date(2022, 2, 1),
                                              client=client, sleep=pause)
        failed = False
        result = await module('deribit_dvol').download(
            tmp_path, 'BTCUSDT', DAY, date(2022, 2, 1), client=client, sleep=pause)
    assert result['files'] == 2 and result['failures'] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('last_offset,partial', [(57600000, []), (28800018, ['2022-01-01'])])
async def test_funding_coverage_uses_intervals_without_rounding_settlement_ms(
    tmp_path: Path, last_offset: int, partial: list[str],
) -> None:
    text = 'calc_time,funding_interval_hours,last_funding_rate\n'
    text += ''.join(f'{point},8,0.0001\n' for point in (MS+6, MS+28800009, MS+last_offset))
    async with client_for(archive(text), []) as client:
        summary = await download(tmp_path, client, 'funding')
    assert summary['partial_dates'] == partial
    assert read_rows(tmp_path, 'funding')[0]['period_end'] == '2022-01-01T00:00:00.006000+00:00'
