import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { LlmProviderMemory, SystemStatus, VadConfig } from '../lib/api'

// provider bytes, spoken the way a person reads them (GB, one meaning per number)
function gib(n: number): string {
  return `${(n / 1e9).toFixed(2)} GB`
}

// ADR-070: "admin token required" is not one fact. Whether the operator set the token or
// the box made one up on its first run decides where they have to go looking for it, so
// the chip names the source the server reported rather than implying a setting exists.
function accessText(sys: SystemStatus | null): string {
  if (!sys) return 'not read'
  if (sys.auth !== 'token') return 'open — LF_ALLOW_UNAUTHENTICATED'
  if (sys.auth_source === 'generated') return 'admin token required — this server generated one on its first run'
  if (sys.auth_source === 'file') return 'admin token required — read from the server data folder'
  if (sys.auth_source === 'env') return 'admin token required — from LF_ADMIN_TOKEN'
  return 'admin token required'
}

export default function GeneralSettingsPage() {
  const [sys, setSys] = useState<SystemStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [patch, setPatch] = useState<Record<string, string>>({})
  // what the last save attempt did, in words, next to the button that caused it
  const [saveMsg, setSaveMsg] = useState<string | null>(null)
  const [disk, setDisk] = useState<{ total_bytes: number; count: number; active: number; max_sessions: number } | null>(null)
  // what the model providers say they are holding in memory (ADR-067)
  const [mem, setMem] = useState<LlmProviderMemory[] | null>(null)
  const [memErr, setMemErr] = useState<string | null>(null)
  const [memMsg, setMemMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  useEffect(() => {
    const load = async () => {
      try {
        const s = await api.system.status()
        setSys(s)
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
      try {
        const r = await api.webrtc.recordingsAll()
        setDisk({
          total_bytes: r.total_bytes,
          count: r.recordings.length,
          active: r.recordings.filter((x) => x.active).length,
          max_sessions: r.retention.max_sessions,
        })
      } catch (e) {
        setDisk(null)
      }
      try {
        const m = await api.system.llmLoaded()
        setMem(m.providers)
        setMemErr(null)
      } catch (e) {
        // keep the last real answer on screen and say this read failed; never
        // replace a measurement with a blank that would read as "nothing loaded"
        setMemErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  async function saveVad() {
    // Send numbers, and say so out loud when a box holds something that is not one:
    // an empty box or a half-typed "0." must never reach the backend as 0.
    const body: Partial<VadConfig> = {}
    for (const [key, raw] of Object.entries(patch)) {
      const n = Number(raw)
      if (raw.trim() === '' || !Number.isFinite(n)) {
        setSaveMsg(`"${key}" holds "${raw}", which is not a number — nothing was saved`)
        return
      }
      ;(body as Record<string, number>)[key] = n
    }
    try {
      const fresh = await api.system.setVad(body)
      // show the server's own answer at once instead of waiting for the next poll
      setSys((s) => (s ? { ...s, vad: fresh } : s))
      setPatch({})
      setSaveMsg(`${Object.keys(body).length} value(s) saved. The rows above now show what the server is using.`)
      setErr(null)
    } catch (e) {
      setSaveMsg(`not saved — ${String(e)}`)
    }
  }

  // Free memory by asking the provider, then reporting what the provider says
  // afterwards — not what we hope happened. model omitted = everything it loaded.
  async function unload(model: string | undefined, configId: string | undefined) {
    setBusy(`${configId ?? ''}|${model ?? 'all'}`)
    setMemMsg(null)
    try {
      const r = await api.system.llmUnload({ model, config_id: configId })
      const freed = r.providers.reduce((n, p) => n + p.freed.length, 0)
      const still = r.providers.reduce((n, p) => n + (p.still_loaded?.length ?? 0), 0)
      const notes = r.providers.flatMap((p) => (p.note ? [p.note] : [])).join(' ')
      if (freed) {
        setMemMsg(`unloaded ${freed} model(s): the provider now reports ${gib(r.vram_after_bytes)} held, `
          + `down from ${gib(r.vram_before_bytes)}. ${r.note}`)
      } else if (still) {
        setMemMsg(`nothing came free — the provider still reports ${still} model(s) loaded. ${notes} ${r.note}`)
      } else {
        setMemMsg(`there was nothing loaded to free. ${notes} ${r.note}`)
      }
      const m = await api.system.llmLoaded()
      setMem(m.providers)
      setMemErr(null)
    } catch (e) {
      setMemMsg(`the providers were not asked, or refused: ${String(e)}`)
    } finally {
      setBusy(null)
    }
  }


  const vadRows: Array<[label: string, key: keyof VadConfig, value: number, limits: [number, number]]> = sys
    ? [
        ['speech starts at', 'start_threshold', sys.vad.start_threshold, sys.vad_limits.start_threshold],
        ['speech ends at', 'end_threshold', sys.vad.end_threshold, sys.vad_limits.end_threshold],
        ['silence that ends speech (ms)', 'min_silence_ms', sys.vad.min_silence_ms, sys.vad_limits.min_silence_ms],
        ['longest single utterance (s)', 'max_speech_s', sys.vad.max_speech_s, sys.vad_limits.max_speech_s],
        ['pad kept around speech (ms)', 'pad_ms', sys.vad.pad_ms, sys.vad_limits.pad_ms],
      ]
    : []

  const pending = Object.keys(patch).length
  // counted, not coloured: the chip says how many rows are outside their allowed range
  const outOfRange = vadRows.filter(([, key, , lim]) => {
    const typed = patch[key as string]
    if (typed === undefined) return false
    const n = Number(typed)
    return typed.trim() === '' || !Number.isFinite(n) || n < lim[0] || n > lim[1]
  }).length

  return (
    <div className="vf-page space-y-4">
      {/* hero: what this page is, and what the backend says it can do right now */}
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">General Settings</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Whole-server facts plus the one control you can change here: when an utterance starts and
            ends. Provider choices live on the AI Providers page; assistant-specific settings live on
            the Assistant Profiles page.{' '}
            {sys
              ? <>Right now the backend answers, so the values below are what it is using —{' '}
                  {disk
                    ? <>and the recording inventory has been read ({disk.count} session folder(s) on disk).</>
                    : <>the recording inventory could not be read.</>}
                </>
              : <>The backend read failed, so nothing here is claimed — see the words below.</>}
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">backend read failed</span>}
          <span className={sys ? (sys.auth === 'token' ? 'vf-chip-ok' : 'vf-chip-warn') : 'vf-chip-idle'}>
            access: {accessText(sys)}
          </span>
          <span className={sys?.tts ? 'vf-chip-ok' : 'vf-chip-idle'}>
            spoken replies: {sys?.tts ? sys.tts.engine : sys ? 'off' : 'not read'}
          </span>
          <span className={sys?.stt ? 'vf-chip-ok' : 'vf-chip-idle'}>
            speech-to-text: {sys?.stt ? `${sys.stt.engine} · ${sys.stt.mode}` : sys ? 'off' : 'not read'}
          </span>
          <span className={!sys ? 'vf-chip-idle' : outOfRange ? 'vf-chip-err' : pending ? 'vf-chip-warn' : 'vf-chip-ok'}>
            speech cutoffs:{' '}
            {!sys
              ? 'not read'
              : outOfRange
                ? `${outOfRange} row(s) out of range — not saved`
                : pending
                  ? `${pending} row(s) changed, not saved`
                  : 'as saved'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {sys && (
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Deployment — read-only facts</div>
            <div className="vf-kv">
              <div>version <span className="font-mono">{sys.version}</span></div>
              <div>event protocol <span className="font-mono">{sys.event_protocol}</span></div>
              <div>access <span className="font-mono">{accessText(sys)}</span></div>
              <div>assistant reply engine <span className="font-mono">{sys.tts ? sys.tts.engine : 'off (no replies configured)'}</span></div>
              <div>speech-to-text engine <span className="font-mono">{sys.stt ? `${sys.stt.engine} · ${sys.stt.mode}` : 'off'}</span></div>
              <div>idle-session cleanup <span className="font-mono">{sys.session_reaper.on ? `${sys.session_reaper.ttl_s}s idle, checked every ${sys.session_reaper.sweep_s}s` : 'off'}</span></div>
            </div>
            <div className="vf-warnbox">
              Values shown here are what the running backend uses. The ones with no control on this page are fixed at
              start-up and would need the environment to change — they are shown for truth, not as buttons you can
              press.
            </div>
          </div>
        )}

        {sys && (
          <div className="vf-card space-y-2">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">Change the speech cutoffs</div>
            <div className="text-xs text-[var(--vf-ink-dim)]">
              When an utterance ends. Changing these applies to conversations that start after the save.
              Type a value and the box keeps what you typed — this page re-reads the server every few
              seconds, and that never overwrites an edit you have not saved. Nothing is corrected or
              clamped behind your back: a value outside the allowed range is named and refused.
            </div>
            {vadRows.map(([label, key, value, lim]) => {
              const typed = patch[key as string]
              const shown = typed !== undefined ? typed : String(value)
              const n = Number(shown)
              const bad = typed !== undefined && (shown.trim() === '' || !Number.isFinite(n)
                || n < lim[0] || n > lim[1])
              return (
                <label key={key} className="vf-field flex items-center gap-2 text-xs">
                  <span className="text-[var(--vf-ink-dim)]">{label}</span>
                  <input
                    type="number"
                    value={shown}
                    min={lim[0]}
                    max={lim[1]}
                    step={String(key).endsWith('threshold') ? 0.01 : 1}
                    onChange={(e) => setPatch((p) => ({ ...p, [key as string]: e.target.value }))}
                    className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-40 font-mono"
                  />
                  <span className={bad ? 'text-[var(--vf-err)]' : 'text-[var(--vf-ink-dim)]'}>
                    {bad
                      ? `outside allowed ${lim[0]}–${lim[1]} — fix it before saving`
                      : typed !== undefined
                        ? `allowed ${lim[0]}–${lim[1]} · unsaved, currently ${value}`
                        : `allowed ${lim[0]}–${lim[1]}`}
                  </span>
                </label>
              )
            })}
            <div className="flex items-center gap-3">
              <button onClick={saveVad} disabled={!Object.keys(patch).length} className="vf-btn disabled:opacity-40">
                Save speech cutoffs
              </button>
              <button
                onClick={() => { setPatch({}); setSaveMsg(null) }}
                disabled={!Object.keys(patch).length}
                className="vf-btn disabled:opacity-40"
              >
                Discard my edits
              </button>
            </div>
            {saveMsg && <div className="text-xs text-[var(--vf-ink-dim)]">{saveMsg}</div>}
            <div className="vf-warnbox">
              These values apply to conversations that start after the save; the ones in flight keep what they
              were given. end_threshold must sit strictly below start_threshold — the backend says so when the
              two are saved the wrong way round, and names the values it was given. Moving them changes when
              speech starts and ends; it never widens what the assistant is allowed to do.
            </div>
          </div>
        )}

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">The language model in memory</div>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            A local model stays resident after the last reply so the next one starts fast. Freeing it hands
            that memory back to the rest of the machine; the next reply to that provider loads the model again
            and pays that load time once. Every number here is the provider's own — nothing is estimated from
            a model name.
          </div>
          {memErr && (
            <div className="text-xs text-[var(--vf-err)]">
              this read failed: {memErr}{mem ? ' — the rows below are the last answer that did come back' : ''}
            </div>
          )}
          {mem === null && !memErr && <div className="text-xs text-[var(--vf-ink-dim)]">not read yet</div>}
          {mem?.map((p) => (
            <div key={p.config_id} className="space-y-1 border-t border-zinc-800 pt-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs">
                  <span className="font-mono">{p.provider}</span>
                  <span className="text-[var(--vf-ink-dim)]"> · configuration {p.config_id} · </span>
                  {p.error ? (
                    <span className="text-[var(--vf-err)]">memory not measured: the provider did not answer</span>
                  ) : p.can_unload ? (
                    <>
                      <span className="font-mono">{gib(p.vram_bytes)}</span>
                      <span className="text-[var(--vf-ink-dim)]"> held</span>
                    </>
                  ) : (
                    <span className="text-[var(--vf-ink-dim)]">this provider reports no memory of its own</span>
                  )}
                </div>
                {p.can_unload ? (
                  <button
                    onClick={() => unload(undefined, p.config_id)}
                    disabled={busy !== null || !p.models.length}
                    className="vf-btn disabled:opacity-40"
                  >
                    Free this provider&apos;s memory
                  </button>
                ) : (
                  <span className="text-xs text-[var(--vf-ink-dim)]">nothing to free here</span>
                )}
              </div>
              {p.error && <div className="text-xs text-[var(--vf-err)]">{p.error}</div>}
              {p.note && <div className="text-xs text-[var(--vf-ink-dim)]">{p.note}</div>}
              {!p.models.length && !p.note && !p.error && (
                <div className="text-xs text-[var(--vf-ink-dim)]">
                  {p.provider} reports nothing loaded right now — an answer, not a gap
                </div>
              )}
              {p.models.map((m) => (
                <div key={m.name} className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-mono">{m.name}</span>
                  <span className="text-[var(--vf-ink-dim)]">
                    {gib(m.vram_bytes)} of memory{m.expires_at ? ` · provider says it would be released ${m.expires_at}` : ''}
                  </span>
                  <button
                    onClick={() => unload(m.name, p.config_id)}
                    disabled={busy !== null || !p.can_unload}
                    className="vf-btn disabled:opacity-40"
                  >
                    unload {m.name}
                  </button>
                </div>
              ))}
            </div>
          ))}
          {memMsg && <div className="text-xs text-[var(--vf-ink-dim)]">{memMsg}</div>}
          <div className="vf-warnbox">
            Freeing memory does not remove any provider or model — it only asks the running provider to let go
            of what it has loaded. A provider that hosts its model elsewhere reports that instead of a number,
            because there is nothing on this machine to give back.
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Recordings on disk</div>
          {disk ? (
            <>
              <div className="vf-kv">
                <div>session folders <span className="font-mono">{disk.count}</span></div>
                <div>total on disk <span className="font-mono">{(disk.total_bytes / 1e6).toFixed(1)} MB</span></div>
                <div>still being written <span className="font-mono">{disk.active}</span></div>
                <div>retention cap <span className="font-mono">{disk.max_sessions > 0 ? `${disk.max_sessions} sessions keep their audio` : 'off — no cap'}</span></div>
              </div>
              <div className="vf-warnbox text-xs">
                Retention (ADR-059, shipped 2026-12-13) counts sessions, not bytes and not calendar age: the
                newest sessions inside the cap keep their two WAVs and older finished sessions are swept at
                start-up and whenever a recording stops. Only the audio is swept — the session itself stays in
                the history list, which is what this product can show, since it never stored the spoken words.
                A size quota and a by-date purge are not implemented and are not claimed; LF_RECORDING_MAX_SESSIONS=0
                turns the cap off, which returns the manual delete as the only way out.
              </div>
            </>
          ) : (
            <div className="text-sm text-[var(--vf-err)]">recording inventory unavailable</div>
          )}
        </div>
      </div>
    </div>
  )
}
