export type AnalysisReadOrder = { artifact: boolean; createdAt: string; priority?: number }
type Lane = 'report' | 'metadata'
type Job = { lane: Lane; priority: number; createdAt: number; run: string; start: () => void }
const waiting: Job[] = []
const running = { report: 0, metadata: 0 }
const limits = { report: 1, metadata: 4 }
let scheduled = false

function schedule() {
  if (scheduled) return
  scheduled = true
  queueMicrotask(() => {
    scheduled = false
    waiting.sort((a, b) => a.priority - b.priority || b.createdAt - a.createdAt || b.run.localeCompare(a.run))
    let index = waiting.findIndex(job => running[job.lane] < limits[job.lane])
    while (index !== -1) {
      const [job] = waiting.splice(index, 1)
      job.start()
      index = waiting.findIndex(next => running[next.lane] < limits[next.lane])
    }
  })
}

// This queue owns admission only. Results remain in the caller's owner/epoch key.
export function queueAnalysisRead<T>(run: string, signal: AbortSignal | undefined,
  order: AnalysisReadOrder | undefined, read: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let started = false, done = false
    const at = Date.parse(order?.createdAt ?? '')
    const job: Job = { run, lane: order?.artifact === false ? 'metadata' : 'report', priority: order?.priority ?? 0,
      createdAt: Number.isFinite(at) ? at : 0, start: () => {
        if (done) return
        started = true; running[job.lane]++
        Promise.resolve().then(() => { signal?.throwIfAborted(); return read() })
          .then(value => finish(() => resolve(value)), error => finish(() => reject(error)))
      } }
    const finish = (complete: () => void) => {
      if (done) return
      done = true
      signal?.removeEventListener('abort', abort)
      if (started) running[job.lane]--
      else { const index = waiting.indexOf(job); if (index !== -1) waiting.splice(index, 1) }
      complete(); schedule()
    }
    const abort = () => finish(() => reject(signal?.reason ?? new DOMException('analysis_read_cancelled', 'AbortError')))
    if (signal?.aborted) { abort(); return }
    signal?.addEventListener('abort', abort, { once: true })
    waiting.push(job); schedule()
  })
}
