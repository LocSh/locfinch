import { useEffect, useState } from 'react'
import { api, type FailureLog, type SystemStatus, type TurnMetric, type VadConfig } from '../lib/api'
import PageHero from '../components/PageHero'

const VAD_LABELS: Record<keyof VadConfig, string> = {
  start_threshold: 'Speech-start threshold',
  end_threshold: 'Speech-end threshold',
  min_silence_ms: 'End-of-speech silence (ms)',
  max_speech_s: 'Max speech length (s)',
  pad_ms: 'Segment padding (ms)',
}

// Words for the `stage` field of provider.error (ADR-081/085). `turn` is not a guess
// at a provider: it is the net under a reply, where the server genuinely does not
// know which stage was involved, and the page says so rather than picking one.
const STAGE_LABELS: Record<string, string> = {
  llm: 'the language model',
  stt: 'speech recognition',
  tts: 'the voice engine',
  turn: 'a reply (stage unknown)',
}

export default function DiagnosticsPage() {
  const [info, setInfo] = useState<SystemStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [vad, setVad] = useState<VadConfig | null>(null)
  const [vadMsg, setVadMsg] = useState<string | null>(null)
  const [turns, setTurns] = useState<TurnMetric[] | null>(null)
  const [fails, setFails] = useState<FailureLog | null>(null)

  const loadTurns = () =>
    api.system.turnMetrics(25).then(setTurns).catch(() => setTurns(null))

  const loadFails = () =>
    api.system.failures(25).then(setFails).catch(() => setFails(null))

  useEffect(() => {
    api.system
      .status()
      .then((s) => {
        setInfo(s)
        setVad(s.vad)
      })
      .catch((e) => setErr(String(e)))
    loadTurns()
    loadFails()
  }, [])

  async function save() {
    if (!vad) return
    setVadMsg(null)
    try {
      const merged = await api.system.setVad(vad)
      setVad(merged)
      setInfo((i) => (i ? { ...i, vad: merged } : i))
      setVadMsg('Saved. Applies to new sessions (live sessions keep their current settings).')
    } catch (e) {
      setVadMsg(`Rejected: ${String(e)}`)
    }
  }

  return (
    <div className="vf-page space-y-4">
      <PageHero
        title="Is everything working?"
        purpose="Reads the server's own answers once when you open this page, so you can compare what is configured with what the machine will actually do."
        chips={info
          ? [
            { label: 'backend: up', tone: 'ok' },
            { label: `auth: ${info.auth}`, tone: info.auth === 'dev' ? 'warn' : 'ok' },
            { label: `turn server: ${info.turn_configured ? 'configured' : 'not configured'}`, tone: info.turn_configured ? 'ok' : 'err' },
          ]
          : [{ label: 'backend: not reachable', tone: 'err' }]
        }
      />
      {err && <div className="vf-warnbox">Backend unreachable: {err}</div>}

      {info && (
        <div className="vf-card space-y-1">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">What the server reports</div>
          <div className="vf-kv">
            <div>
              backend: <span className="font-mono">up</span> · app version <span className="font-mono">{info.version}</span> · event protocol <span className="font-mono">v{info.event_protocol}</span>
            </div>
            <div>
              auth mode: <span className="font-mono">{info.auth}</span> · TURN server: <span className="font-mono">{info.turn_configured ? 'configured' : 'not configured'}</span>
            </div>
            <div>
              Ollama address: <span className="font-mono">{info.ollama_base_url}</span> · default model: <span className="font-mono">{info.llm_default_model || 'not set — profiles that name no model take the provider list order'}</span>
            </div>
            <div>
              session reaper: <span className="font-mono">{info.session_reaper.on ? `on · an abandoned session closes within ${info.session_reaper.ttl_s}s (swept every ${info.session_reaper.sweep_s}s)` : 'off · abandoned sessions stay open'}</span> · <span className="text-xs text-[var(--vf-ink-dim)]">counted from a lost control socket, never from silence</span>
            </div>
            <div>
              recording retention: <span className="font-mono">{info.recording_retention.on ? `on · the newest ${info.recording_retention.max_sessions} sessions keep their audio (older finished ones are swept)` : "off · every session's WAVs stay until you delete them"}</span> · <span className="text-xs text-[var(--vf-ink-dim)]">counted in sessions (ADR-059), never in bytes or calendar age; a live recording is never swept</span>
            </div>
            <div>
              speech-activity model: <span className="font-mono">{info.vad_model}</span>
            </div>
          </div>
        </div>
      )}

      {info && vad && (
        <div className="vf-card space-y-2">
          <div className="text-sm font-semibold text-[var(--vf-ink)]">Voice activity detection</div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            These tune the “looks like speech” detector used for turn-taking and being interrupted — they
            do not change transcription (transcripts arrive from the speech-recognition service). A lower
            start-threshold catches quieter speech but also starts more false turns.
          </p>
          <div className="vf-grid gap-3">
            {(Object.keys(VAD_LABELS) as (keyof VadConfig)[]).map((k) => {
              const [min, max] = info.vad_limits[k] ?? [0, 1e9]
              return (
                <label key={k} className="flex flex-col gap-1">
                  <span className="text-xs text-[var(--vf-ink-dim)]">{VAD_LABELS[k]}</span>
                  <input
                    type="number"
                    className="w-full bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 font-mono"
                    min={min}
                    max={max}
                    step={k.includes('threshold') ? 0.05 : 10}
                    value={vad[k]}
                    onChange={(e) => setVad({ ...vad, [k]: Number(e.target.value) })}
                  />
                  <span className="text-xs font-mono text-[var(--vf-ink-dim)]">
                    allowed {min} – {max} · server default {info.vad_defaults[k]}
                  </span>
                </label>
              )
            })}
          </div>
          <div className="flex flex-wrap gap-2">
            <button onClick={save} className="vf-btn">Save these numbers</button>
            <button onClick={() => setVad(info.vad_defaults)} className="vf-btn">Reset to server defaults</button>
          </div>
          {vadMsg && <div className="vf-warnbox">{vadMsg}</div>}
        </div>
      )}

      <div className="vf-card space-y-2">
        <div className="flex items-center justify-between gap-3">
          <div className="text-sm font-semibold text-[var(--vf-ink)]">
            Provider failures this server still remembers
          </div>
          <button onClick={loadFails} className="vf-btn">Read them again</button>
        </div>
        <p className="text-xs text-[var(--vf-ink-dim)]">
          When speech recognition, the voice engine or the language model fails, the call in front of you
          is told at the time. This is that same sentence kept afterwards, so &ldquo;something stopped
          working an hour ago&rdquo; has an answer instead of a shrug.
        </p>
        {!fails ? (
          <p className="text-xs text-[var(--vf-ink-dim)]">The server did not answer this question.</p>
        ) : fails.failures.length === 0 ? (
          <p className="text-xs text-[var(--vf-ink-dim)]">
            Nothing has failed since this server started. That is a real answer, not a missing one.
          </p>
        ) : (
          <>
            <div className="vf-warnbox">
              In memory only: the newest {fails.capacity} failures since the server started,
              {' '}{fails.remembered} kept here
              {fails.dropped > 0 ? `, ${fails.dropped} older ones already dropped` : ''}. A restart
              clears this list; the matching server log line for each one is on the Logs page.
            </div>
            <table className="text-xs w-full max-w-4xl">
              <thead className="text-left text-[var(--vf-ink-dim)]">
                <tr>
                  <th className="py-1 pr-2 font-normal">When</th>
                  <th className="py-1 pr-2 font-normal">Which part</th>
                  <th className="py-1 pr-2 font-normal">What that call was told</th>
                  <th className="py-1 font-normal">Session</th>
                </tr>
              </thead>
              <tbody>
                {fails.failures.map((f, i) => (
                  <tr key={`${f.ts}-${i}`} className="border-t border-[var(--vf-line)]">
                    <td className="py-1 pr-2 font-mono whitespace-nowrap">{new Date(f.ts).toLocaleString()}</td>
                    <td className="py-1 pr-2">{STAGE_LABELS[f.stage] ?? f.stage}</td>
                    <td className="py-1 pr-2">{f.message}</td>
                    <td className="py-1 font-mono">{f.session_id ? f.session_id.slice(0, 8) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>

      <div className="vf-card space-y-2">
        <div className="flex items-center justify-between gap-3">
          <div className="text-sm font-semibold text-[var(--vf-ink)]">Recent turn latency</div>
          <button onClick={loadTurns} className="vf-btn">Read the numbers again</button>
        </div>
        <p className="text-xs text-[var(--vf-ink-dim)]">
          Straight from the backend metrics table: time to first spoken token and total length per
          assistant turn (completed or interrupted), in milliseconds, as measured on this machine.
        </p>
        {!turns || turns.length === 0 ? (
          <p className="text-xs text-[var(--vf-ink-dim)]">No turns recorded yet — hold a conversation on the Talk page.</p>
        ) : (
          <>
            <div className="vf-warnbox">
              Only the {turns.length} most recent turns are kept in that table, and the bar compares
              each duration with the slowest turn shown here — it is not an absolute measure.
            </div>
            <table className="text-xs w-full max-w-3xl">
              <thead className="text-left text-[var(--vf-ink-dim)]">
                <tr>
                  <th className="py-1 pr-2 font-normal">When</th>
                  <th className="py-1 pr-2 font-normal">Session</th>
                  <th className="py-1 pr-2 font-normal">First token (ms)</th>
                  <th className="py-1 pr-2 font-normal">Duration (ms)</th>
                  <th className="py-1 font-normal">Duration, relative</th>
                </tr>
              </thead>
              <tbody>
                {turns.map((t) => {
                  const max = Math.max(...turns.map((x) => x.duration_ms ?? 0), 1)
                  return (
                    <tr key={t.turn_id} className="border-t border-[var(--vf-line)]">
                      <td className="py-1 pr-2 font-mono">{new Date(t.ts).toLocaleTimeString()}</td>
                      <td className="py-1 pr-2 font-mono">{t.session_id.slice(0, 8)}</td>
                      <td className="py-1 pr-2 font-mono">{t.ttft_ms ?? '—'}</td>
                      <td className="py-1 pr-2 font-mono">{t.duration_ms ?? '—'}</td>
                      <td className="py-1 w-40">
                        <div className="h-2 bg-[var(--vf-panel-hi)] rounded">
                          <div className="h-2 bg-[var(--vf-accent)] rounded"
                            style={{ width: `${Math.min(100, ((t.duration_ms ?? 0) / max) * 100)}%` }} />
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </>
        )}
      </div>
    </div>
  )
}
