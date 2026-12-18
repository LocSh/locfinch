import { useEffect, useState } from 'react'
import { api } from '../lib/api'

type Log = { ts: string; level: string; logger: string; message: string }

const LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']

export default function LogsPage() {
  const [records, setRecords] = useState<Log[]>([])
  const [note, setNote] = useState('')
  const [windowStart, setWindowStart] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [level, setLevel] = useState('')
  const [search, setSearch] = useState('')

  useEffect(() => {
    const load = async () => {
      try {
        const d = await api.logs.list(level || undefined, 200)
        setRecords(d.records)
        setNote(d.note)
        setWindowStart(d.window_start)
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 3000)
    return () => clearInterval(t)
  }, [level])

  const tone = (l: string): string =>
    l === 'ERROR' || l === 'CRITICAL' ? 'text-[var(--vf-err)]'
      : l === 'WARNING' ? 'text-[var(--vf-warn)]'
      : l === 'DEBUG' ? 'text-[var(--vf-ink-dim)]'
      : 'text-[var(--vf-ink)]'

  const shown = search
    ? records.filter((r) => `${r.logger} ${r.message}`.toLowerCase().includes(search.toLowerCase()))
    : records

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Logs</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            What the backend itself logged, newest first. {note}{' '}
            <span>
              Right now {shown.length} of the last {records.length} line(s) match the filter on screen — newest
              at the top, and this page reads the server every 3 seconds.
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">log read failed</span>}
          <span className="vf-chip-ok">
            lines read: {records.length}
          </span>
          <span className="vf-chip-idle">
            filter: {level ? level : 'all levels'} · search {search ? `"${search}"` : 'off'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">What is on screen</div>
          <div className="vf-kv">
            <div>window starts <span className="font-mono">{windowStart ? new Date(windowStart).toLocaleTimeString() : 'at app startup'}</span></div>
            <div>lines kept <span className="font-mono">{records.length} newest</span></div>
            <div>matching <span className="font-mono">{shown.length}</span></div>
          </div>
          <div className="vf-warnbox">
            Nothing from earlier runs is kept — the window above is as far back as this server's log goes.
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Filter the window</div>
          <div className="flex items-center gap-2 flex-wrap">
            <select aria-label="the lowest level to show" value={level} onChange={(e) => setLevel(e.target.value)} className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-40">
              <option value="">all levels</option>
              {LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              aria-label="text to filter the log by"
              placeholder="filter text (logger or message)"
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
            />
          </div>
        </div>

        <div className="vf-card">
          {shown.length === 0 && <div className="text-sm text-[var(--vf-ink-dim)]">Nothing matches right now.</div>}
          {shown.map((r, i) => (
            <div key={`${r.ts}-${i}`} className={`text-xs font-mono ${tone(r.level)}`}>
              {new Date(r.ts).toLocaleTimeString()} {r.level} [{r.logger}] {r.message}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
