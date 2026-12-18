import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { HaEntity } from '../lib/api'

type HaStatus = Awaited<ReturnType<typeof api.ha.status>>

const TOGGLE_DOMAINS = new Set(['light', 'switch'])

// Where a value that is in force came from, in words the operator can act on: something
// set on this page is edited here; something from .env is edited in that file (ADR-094).
function where(src: HaStatus['url_source']): string {
  return src === 'database' ? 'set on this page'
    : src === 'environment' ? 'set in .env as LF_HA_*'
    : 'not set at all'
}

export default function HomeAssistantPage() {
  const [status, setStatus] = useState<HaStatus | null>(null)
  const [entities, setEntities] = useState<HaEntity[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  const loadEntities = useCallback(async () => {
    setError('')
    try {
      setEntities(await api.ha.entities('light,switch,climate'))
    } catch (e: any) {
      setError(String(e?.message ?? e))
      setEntities(null)
    }
  }, [])

  useEffect(() => {
    api.ha.status().then(s => {
      setStatus(s)
      if (s.configured && s.reachable) void loadEntities()
    }).catch(e => setError(String(e?.message ?? e)))
  }, [loadEntities])

  // While the HA link is up, keep the panel fresh: entity poll every 2 s
  // (served from the backend's WS-pushed cache when push is live) + status every 5 s.
  useEffect(() => {
    if (!status?.configured || !status.reachable) return
    const a = setInterval(() => void loadEntities(), 2000)
    const b = setInterval(() => { void api.ha.status().then(setStatus).catch(() => {}) }, 5000)
    return () => { clearInterval(a); clearInterval(b) }
  }, [status?.configured, status?.reachable, loadEntities])

  async function toggle(e: HaEntity) {
    setBusy(e.entity_id)
    setError('')
    try {
      await api.ha.call(e.domain, 'toggle', { entity_id: e.entity_id })
      // pushed state lands in the backend cache via HA WS; give it a beat, then re-read
      await new Promise(r => setTimeout(r, 700))
      await loadEntities()
    } catch (err: any) {
      setError(String(err?.message ?? err))
    } finally {
      setBusy('')
    }
  }

  if (!status) {
    return (
      <div className="vf-page space-y-4">
        <div className="vf-hero flex items-center justify-between gap-6">
          <div className="max-w-3xl space-y-2">
            <h2 className="text-base font-semibold tracking-[-0.01em]">Home Assistant</h2>
            <p className="text-sm text-[var(--vf-ink-dim)]">
              Your smart-home devices, read from the backend. Nothing is known yet — the first read of the
              backend's own state is on its way.
            </p>
          </div>
          <div className="flex flex-wrap gap-2 justify-end">
            {error ? <span className="vf-chip-err">read failed</span> : <span className="vf-chip-idle">first read pending</span>}
          </div>
        </div>
        <div className="vf-stack">
          {error
            ? <div className="text-sm text-[var(--vf-err)]">{error}</div>
            : <div className="text-sm text-[var(--vf-ink-dim)]">Checking connection…</div>}
        </div>
      </div>
    )
  }

  if (!status.configured) {
    return (
      <div className="vf-page space-y-4">
        <div className="vf-hero flex items-center justify-between gap-6">
          <div className="max-w-3xl space-y-2">
            <h2 className="text-base font-semibold tracking-[-0.01em]">Home Assistant</h2>
            <p className="text-sm text-[var(--vf-ink-dim)]">
              No link to a Home Assistant server yet, so there are no devices to show and nothing to act on.
              The conversation itself works fully without one.
            </p>
          </div>
          <div className="flex flex-wrap gap-2 justify-end">
            <span className="vf-chip-err">no Home Assistant link</span>
          </div>
        </div>

        <div className="vf-stack">
          <div className="vf-card space-y-2">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">Not configured</div>
            <p className="text-sm text-[var(--vf-ink-dim)]">
              Set these on the backend and restart it — entities and controls show up here:
            </p>
            <pre className="text-xs font-mono bg-zinc-950 border border-zinc-800 rounded p-3 text-[var(--vf-ink)] whitespace-pre-wrap">
{`LF_HA_URL=http://homeassistant.local:8123
LF_HA_TOKEN=<long-lived access token from HA → profile → security>`}
            </pre>
            <p className="text-xs text-[var(--vf-ink-dim)]">
              Scope v1: REST connection + entity panel with on/off toggles. Once configured,
              the assistant can also operate these entities from a conversation turn
              ("turn on the desk lamp") when the model supports tools.
            </p>
            <div className="vf-warnbox">
              There is no in-app form for these settings yet — they are environment settings on the backend
              today, so this page shows the state instead of pretending to set it.
            </div>
          </div>
        </div>
      </div>
    )
  }

  const grouped = new Map<string, HaEntity[]>()
  for (const e of entities ?? []) {
    const list = grouped.get(e.domain) ?? []
    list.push(e)
    grouped.set(e.domain, list)
  }

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h2 className="text-base font-semibold tracking-[-0.01em]">Home Assistant</h2>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            The devices your Home Assistant server exposes, read live. Right now{' '}
            <span className="font-mono">{entities ? entities.length : 0}</span> light/switch/climate device(s) are
            listed, states shown exactly as the server reports them; lights and switches can be switched here,
            thermostats are shown but not driven from this page.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {status.reachable && status.push?.connected
            ? <span className="vf-chip-ok">live push (WebSocket)</span>
            : status.reachable
              ? <span className="vf-chip-ok">connected</span>
              : <span className="vf-chip-warn">unreachable</span>}
          {error && <span className="vf-chip-err">last read failed</span>}
          {busy && <span className="vf-chip-idle">one call running</span>}
        </div>
      </div>

      <div className="vf-stack">
        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">The link</div>
          <div className="vf-kv">
            <div>server <span className="font-mono">{status.url}</span>
              <span className="text-[var(--vf-ink-dim)]"> · {where(status.url_source)}</span></div>
            <div>device domains <span className="font-mono">{(status.allowed_domains ?? []).join(', ') || 'none'}</span>
              <span className="text-[var(--vf-ink-dim)]"> · {where(status.domains_source)}</span></div>
            <div>credentials <span className="font-mono">
              {status.has_token
                ? `token held by the backend — ${status.token_length} characters, ${where(status.token_source)}`
                : 'no token is set, so Home Assistant will refuse every read'}
            </span></div>
          </div>
          {status.error && <div className="text-xs text-[var(--vf-err)]">backend said: {status.error}</div>}
          <button onClick={() => void loadEntities()} className="vf-btn">Read the devices again</button>
        </div>

        {error && <div className="text-sm text-[var(--vf-err)]">{error}</div>}

        {entities && (
          <>
            {[...grouped.entries()].map(([domain, list]) => (
              <div key={domain} className="vf-card space-y-2">
                <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">{domain}s</div>
                <div className="grid gap-2">
                  {list.map(e => (
                    <div key={e.entity_id} className="flex items-center gap-3">
                      <span className="flex-1 text-sm">{e.friendly_name}</span>
                      <span className="font-mono text-xs text-[var(--vf-ink-dim)]">{e.entity_id}</span>
                      <span className="text-xs text-[var(--vf-ink)] w-16 text-right">{e.state}</span>
                      {TOGGLE_DOMAINS.has(e.domain) && (
                        <button onClick={() => void toggle(e)} disabled={busy === e.entity_id}
                          className="vf-btn disabled:opacity-40">
                          Switch it
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ))}
            {entities.length === 0 && (
              <div className="vf-card">
                <div className="text-sm text-[var(--vf-ink-dim)]">No light/switch/climate entities found.</div>
              </div>
            )}
          </>
        )}

        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">How these states are obtained</div>
          <div className="vf-kv">
            <div>read again every <span className="font-mono">2 s</span></div>
            <div>status re-check every <span className="font-mono">5 s</span></div>
          </div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            States arrive from HA over its WebSocket API (pushed into the backend cache; the "live push" chip above is
            the proof) and this panel re-reads them every 2 s. If the push link is down, the backend falls back to
            point-in-time REST reads and says so. Service calls are limited to the allowlisted domains above.
          </p>
          <div className="vf-warnbox">
            Switching a device is a real change in your home — the call goes out the moment you press it.
          </div>
        </div>
      </div>
    </div>
  )
}
