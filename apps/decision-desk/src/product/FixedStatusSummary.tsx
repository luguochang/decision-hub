import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { OperationsOverview } from '../api/types'
import { readSettingsSelection, type DecisionSettingsPartitionV1 } from '../api/decisionSettings'
import { perpetualResearchSchedules, type ScheduleView } from '../api/perpetualResearchSchedules'
import type { PositioningOverview } from '../api/positioningOverview'
import type { AnalysisRecord } from './analysisRecordsApi'
import type { AnalysisRecordsState, AnalysisRowValue } from './AnalysisRecords'
import { signalPercent, signalTime } from './PositioningSummary'

type Horizon = '4h' | '24h' | '72h'
export type SummaryOperations = { data?: OperationsOverview; loading?: boolean; failed?: boolean }
type Props = { records: AnalysisRecordsState; snapshot: PositioningOverview | null; snapshotFailed: boolean; operations?: SummaryOperations }
const samePartition = (a: DecisionSettingsPartitionV1, b: DecisionSettingsPartitionV1) =>
  a.account_kind === b.account_kind && a.account_id === b.account_id && a.instrument_id === b.instrument_id && a.profile_ref === b.profile_ref
const code = (value: string | null | undefined) => value && /^[A-Za-z][A-Za-z0-9_]{0,159}$/.test(value) ? value : null
const failureCode = (row?: AnalysisRowValue) => code(row?.detail?.error_code) ?? code(row?.run.failure?.error_code) ?? code(row?.run.failure?.cause_code)
const failureExplanation = (value: string | null) => value === 'research_perpetual_repair_unsupported'
  ? '报告未完成交付，本轮未发表，不能自动续补。原始原因：' : ''
const failed = (row: AnalysisRowValue) => row.detail?.run_status === 'failed' || row.run.status === 'failed'
const runNames: Record<string, string> = { admitted: '已接收', queued: '排队中', researching: '研究中', running: '研究中', retry_wait: '等待重试', completed: '研究完成', degraded: '受限完成', research_only: '仅供研究', failed: '研究失败', rejected: '未通过审核', cancelled: '已取消', unsupported_protocol: '协议暂不支持', pending_admission: '等待准入' }

function ServiceSummary({ operations }: { operations?: SummaryOperations }) {
  const services = [['hub-api', '业务接口'], ['hub-realtime-worker', '来源与采样调度'], ['hub-research-worker', '自动研究通道'], ['hub-research-priority-worker', '用户研究通道']]
  return <article><h3>后台服务</h3>
    {(operations?.failed || operations?.loading || !operations?.data) && <p role={operations?.failed ? 'alert' : 'status'}>{operations?.failed ? '服务状态读取失败，当前未确认；下方仅保留上次读回。' : '服务状态尚未确认。'}</p>}
    <dl>{services.map(([id, title]) => {
      const service = operations?.data?.services.find(row => row.service_id === id)
      return <div key={id}><dt>{title}</dt><dd>{service ? ({ online: '在线', stale: '心跳过期', offline: '离线' })[service.status] : '未知'} · 最后心跳 {signalTime(service?.heartbeat_at)}</dd></div>
    })}</dl><p>状态核对：{signalTime(operations?.data?.checked_at)}。服务在线不代表行情完整或周期预测已启用。</p>
  </article>
}

function SamplingSummary({ snapshot, failed: readFailed }: { snapshot: PositioningOverview | null; failed: boolean }) {
  return <article><h3>免费行情采样</h3>{readFailed && <p role="alert">采样记录读取失败，当前未确认；下方为上次读回。</p>}
    {(['BTCUSDT', 'ETHUSDT'] as const).map(symbol => {
      const row = snapshot?.instruments.find(item => item.symbol === symbol)
      const metrics = row?.metrics ?? [], ok = metrics.filter(item => item.status === 'ok' && item.value !== null).length
      const errors = metrics.filter(item => item.status === 'error').length, partial = metrics.filter(item => item.status === 'partial').length
      const unknown = metrics.length - ok - errors - partial
      const stale = row?.status === 'stale' || row?.gaps.includes('positioning_snapshot_stale')
      return <div key={symbol} data-sampling-symbol={symbol}><strong>{symbol.replace('USDT', '')}：{!row?.as_of ? '数据未知' : stale ? '数据已陈旧' : ok ? errors || partial || unknown ? '部分可用' : '已保存有效观测' : '无有效观测'}</strong>
        <p>成功 {ok} / 已记录 {metrics.length}；部分 {partial}；失败 {errors}；未知 {unknown}；缺口 {row?.gaps.length ?? '未知'} 项。数据时点：{signalTime(row?.as_of)}。</p></div>
    })}<p>下一次采样：未知。</p><p>页面读取时点：{signalTime(snapshot?.as_of)}；免费采样与付费研究分开核对。模型{snapshot?.model.status === 'qualified' ? '已通过验证' : snapshot?.model.status === 'not_qualified' ? '未通过验证' : '资格未知'}。</p>
  </article>
}

function ProbabilityLine({ value }: { value?: AnalysisRecord['final_probabilities'] }) {
  return <p>{(['up', 'neutral', 'down'] as const).map((id, index) => <span key={id}>{['涨', '横', '跌'][index]} {signalPercent(value?.find(row => row.outcome_id === id) ? Number(value.find(row => row.outcome_id === id)!.value) : null)}{index < 2 ? ' / ' : ''}</span>)}</p>
}

function PublicationSummary({ rows, unverified, owner, loading, readFailed, now }: { rows: AnalysisRowValue[]; unverified: AnalysisRowValue[]; owner: string | null; loading: boolean; readFailed: boolean; now: number }) {
  const ordered = [...rows].sort((a, b) => b.run.created_at.localeCompare(a.run.created_at) || b.run.run_id.localeCompare(a.run.run_id))
  const latest = ordered[0], lastFailure = ordered.find(failed)
  const reportFailure = ordered.find(row => row.detail?.report_error || row.run.artifact_id && row.error)
  const pendingReports = ordered.some(row => row.run.artifact_id && row.detail?.read_scope === 'metadata_only' && !row.error)
  const published = ordered.filter(row => row.run.artifact_id && row.detail?.final_probabilities && !row.detail.report_error)
    .sort((a, b) => (b.detail?.published_at ?? b.run.created_at).localeCompare(a.detail?.published_at ?? a.run.created_at))[0]
  const unverifiedNewer = unverified.some(row => !latest || row.run.created_at >= latest.run.created_at)
  const value = published?.detail, uncertain = unverifiedNewer || readFailed || unverified.some(row => row.run.artifact_id) || ordered.some(row => row.run.artifact_id && !row.detail?.published_at)
  const expired = Boolean(value?.forecast_window_end && Date.parse(value.forecast_window_end) <= now)
  const adviceExpired = Boolean(value?.valid_until && Date.parse(value.valid_until) <= now)
  return <article><h3>已发表概率与最近研究</h3>
    {!owner ? <p>请连接本机身份，当前研究未知。</p> : loading ? <p role="status">正在读取研究记录…</p> : <>
      {readFailed && <p role="alert">研究列表读取失败，最新覆盖未确认。</p>}
      {unverifiedNewer && <p role="alert">较新研究范围尚未核验，最新覆盖未确认。</p>}
      {pendingReports && <p role="status">已核对准入资料；报告原件仍待核验，最新覆盖未确认。</p>}
      {!published ? <p>尚无可核验的已发表概率。</p> : <div data-published-run={published.run.run_id}>
        <strong>{!value?.partition ? '历史参考（账户分区未保存）' : uncertain || !value.published_at ? '已核验历史发表（最新覆盖未确认）' : '最近已核验发表'} · {expired ? '预测窗口已过期' : value?.forecast_window_end ? '预测窗口尚未结束' : '预测窗口未知'}</strong>
        <ProbabilityLine value={value?.final_probabilities} />
        <p>资料截止：{signalTime(value?.forecast_as_of)}；发表：{signalTime(value?.published_at)}。</p>
        <p>预测窗口：{signalTime(value?.forecast_window_start)} 至 {signalTime(value?.forecast_window_end)}。</p>
        <p>建议有效至：{signalTime(value?.valid_until)}；{adviceExpired ? '建议已过期' : value?.valid_until ? '请核对原账户条件' : '建议有效期未知'}。{!value?.partition && '旧记录账户分区未保存，仅作历史参考。'}</p>
        <a href={`#/report?run=${encodeURIComponent(published.run.run_id)}`}>查看这份发表原报告</a>
      </div>}
      <p>{latest && !latest.detail?.partition ? '历史研究（账户分区未保存）' : unverifiedNewer || readFailed ? '已核验历史研究' : '最近一次研究'}：{latest ? runNames[latest.detail?.run_status ?? latest.run.status] ?? '状态未知' : '暂无记录'}{latest && ` · 发起 ${signalTime(latest.run.created_at)}`}。</p>
      {lastFailure && <div data-failed-run={lastFailure.run.run_id}><strong>{lastFailure.detail?.partition ? '最近研究失败' : '历史研究失败（账户分区未保存）'}</strong><p>发起 {signalTime(lastFailure.run.created_at)}；最后更新 {signalTime(lastFailure.run.updated_at)}；原因：{failureExplanation(failureCode(lastFailure))}{failureCode(lastFailure) ?? '请核对原任务'}。</p><a href={`#/runs?run=${encodeURIComponent(lastFailure.run.run_id)}`}>查看失败原任务</a></div>}
      {reportFailure && <div data-report-failed-run={reportFailure.run.run_id}><strong>{reportFailure.detail?.partition ? '报告原件核验失败' : '历史报告原件核验失败（账户分区未保存）'}</strong>
        <p>{reportFailure.detail?.report_error === 'FileNotFoundError' ? '资料缺失；保留原件失败状态。' : '原报告当前未能核验。'} 已核验的历史发表仍保留。</p>
        <details><summary>报告读取原码</summary>{code(reportFailure.detail?.report_error ?? reportFailure.error) ?? '读取失败'}</details>
        <a href={`#/report?run=${encodeURIComponent(reportFailure.run.run_id)}`}>查看失败原报告</a></div>}
      <p>当前额度未核验。</p>
      {lastFailure?.detail?.failure_cause?.code === 'provider_credits_rejected' && <p>推理通道／上游报告额度不足；服务商账户余额未独立核验。记录时点：{signalTime(lastFailure.detail.failure_cause.known_at)}。<a href={`#/runs?run=${encodeURIComponent(lastFailure.run.run_id)}`}>核对额度拒绝原任务</a></p>}
      {lastFailure?.detail?.failure_cause?.code === 'provider_transport_failed' && <p>模型连接失败；检查当前模型网络或代理。记录时点：{signalTime(lastFailure.detail.failure_cause.known_at)}。<a href={`#/runs?run=${encodeURIComponent(lastFailure.run.run_id)}`}>核对连接失败原任务</a></p>}
    </>}<p>研究试算；金融资格未通过，发表概率不授予交易权限。方向、路径尾部、保护先触和含成本盈利概率分别核验；缺项保持未知。</p>
  </article>
}

function ScheduleSummary({ partition, view, failed: readFailed, loading }: { partition: DecisionSettingsPartitionV1 | null; view?: ScheduleView; failed: boolean; loading: boolean }) {
  const slot = view?.last_slot
  return <article><h3>账户与周期预测</h3>
    <p>{partition ? `所选${partition.account_kind === 'paper' ? '模拟账户' : '手填账户'} · ${partition.account_id}` : '当前标的未选择已保存账户，周期状态未核验。'}</p>
    {partition?.account_kind === 'user_declared' && <p>新周期授权需要独立模拟账户；当前账户不会自动改为模拟账户。</p>}
    {readFailed && <p role="alert">周期状态读取失败，当前未确认；下方仅保留上次读回。</p>}
    <strong>{!partition || !view ? loading ? '正在核对周期状态…' : '周期状态未知' : view.state === 'not_enabled' ? '周期研究未启用（当前分区无计划）' : view.state === 'paused' ? '周期研究已暂停' : '周期研究已启用'}</strong>
    <p>下次计划：{view?.state === 'active' ? signalTime(view.next_due_at) : view?.state === 'not_enabled' || view?.state === 'paused' ? '无' : '未知'}；每小时研究槽与预测期限分别核对。</p>
    <p>最近{slot?.trigger_kind === 'perpetual_event' ? '事件' : slot?.trigger_kind === 'perpetual_periodic' ? '计划' : ''}槽：{slot ? `${signalTime(slot.scheduled_at)} · ${runNames[slot.run_status ?? slot.status] ?? '准入状态待核对'}` : view ? '无已记录槽位' : '未知'}{slot?.error_code && `；阻断 ${code(slot.error_code) ?? '请查看原任务'}`}。</p>
    {slot?.run_id && <a href={`#/runs?run=${encodeURIComponent(slot.run_id)}`}>查看最近槽位任务</a>}
    {Boolean(view?.missed_slots) && <p>已错过 {view!.missed_slots} 个计划槽，未补造历史。</p>}
    <p>账户资金、预算与执行资格需按原设置核对；服务在线或保存设置不代表已启用周期。</p><a href="#/settings">查看原账户与周期设置</a>
  </article>
}

export function FixedStatusSummary({ records, snapshot, snapshotFailed, operations }: Props) {
  const [symbol, setSymbol] = useState<'BTC' | 'ETH'>('BTC'), [horizon, setHorizon] = useState<Horizon>('4h')
  const [now, setNow] = useState(Date.now)
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 30_000); return () => window.clearInterval(timer) }, [])
  const saved = records.owner ? readSettingsSelection(records.owner) : null
  const partition = saved?.instrument_id === `okx:${symbol}-USDT-SWAP` ? saved : null
  const schedule = useQuery({ queryKey: ['fixed-status-schedule', records.owner, records.epoch, partition, horizon],
    queryFn: () => perpetualResearchSchedules.current(partition!, horizon), enabled: Boolean(records.owner && partition),
    retry: false, refetchInterval: 15_000, refetchOnWindowFocus: false })
  const rows = records.owner ? records.rows.filter(row => row.detail?.owner_id === records.owner && row.detail.instrument_id === `okx:${symbol}-USDT-SWAP`
    && row.detail.horizon === horizon && (!row.detail.partition || Boolean(partition && samePartition(partition, row.detail.partition)))) : []
  const scheduleView = records.owner && schedule.data?.owner_id === records.owner && partition && samePartition(schedule.data.partition, partition) && schedule.data.horizon === horizon ? schedule.data : undefined
  const currentSnapshot = records.owner && snapshot?.owner_id === records.owner ? snapshot : null
  return <section id="signal-status" className="product-card signal-section fixed-status-summary" aria-label="后台与预测摘要">
    <div className="product-card-head"><h2>后台与预测摘要</h2><a href="#/management">查看完整系统状态</a></div>
    <p className="fixed-status-headline" data-fixed-status-headline><strong>{symbol} · {horizon} · {schedule.isError ? '周期状态读取失败，当前未确认' : scheduleView?.state === 'not_enabled' ? '周期研究未启用（当前分区0计划）' : scheduleView?.state === 'paused' ? '周期研究已暂停' : scheduleView?.state === 'active' ? '周期研究已启用' : '周期状态未知（未确认启用）'}</strong></p>
    <p>免费数据采样、已发表研究和已启用周期分别核对；页面刷新只读取保存记录。</p>
    <div className="fixed-status-controls"><label>摘要标的 <select aria-label="摘要标的" value={symbol} onChange={event => setSymbol(event.target.value as 'BTC' | 'ETH')}><option>BTC</option><option>ETH</option></select></label>
      <label>预测期限 <select aria-label="摘要预测期限" value={horizon} onChange={event => setHorizon(event.target.value as Horizon)}><option value="4h">4小时</option><option value="24h">24小时</option><option value="72h">72小时</option></select></label></div>
    <div className="fixed-status-grid"><ServiceSummary operations={operations} /><SamplingSummary snapshot={currentSnapshot} failed={snapshotFailed} />
      <PublicationSummary rows={rows} unverified={[...records.rows.filter(row => !row.detail), ...rows.filter(row => row.run.artifact_id && row.detail?.read_scope === 'metadata_only')]} owner={records.owner} loading={records.runs.isLoading} readFailed={records.runs.isError} now={now} />
      <ScheduleSummary partition={partition} view={scheduleView} failed={schedule.isError} loading={schedule.isFetching} /></div>
    <p>事件日期/窗口与方向概率见<a href="#/home?focus=signal-events">下方重要事件固定区域</a>；事件缺样本或无公开预期时，方向概率保持未知。</p>
  </section>
}
