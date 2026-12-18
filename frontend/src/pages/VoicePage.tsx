import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { LabResult } from '../lib/api'
import { useSession } from '../lib/session'
import { voiceChoice } from '../lib/voices'
import type { Msg } from '../lib/session'
import ExpressionChips from '../components/ExpressionChips'
import ExpressiveNote from '../components/ExpressiveNote'

// An empty payload or empty tool args render as nothing, not as "{}" — the
// strip is meant to read as words about what happened.
const shown = (o: any) => (o && Object.keys(o).length ? JSON.stringify(o) : '')

// Internal placeholder form (the server normalizes {laugh} to these in the
// speech-carrying deltas); used only to report what the provider actually did.
const MARKER_G = /[\u27e6]((?:[edp]:)?[a-z]+)[\u27e7]/g

type ExprEntry = { kind: string; substitute: string; send: string }
type ExprMap = Record<string, ExprEntry> | null

export default function VoicePage() {
  const s = useSession()
  const {
    status, error, events, history, liveReply, thinking, input, setInput,
    micState, micError, speaking, ttsEngine, voiceReplies, setVoiceReplies,
    voice, setVoice,
    sess, start, stop, toggleMic, sendTurn, interrupt, sessionId,
    pendingConfirms, resolveConfirm, audioElRef,
  } = s

  const [caret, setCaret] = useState(0)
  const [expr, setExpr] = useState<ExprMap>(null)
  const [providerName, setProviderName] = useState<string | null>(null)
  const [exprNote, setExprNote] = useState<string | null>(null)

  // The voices this conversation can answer in. The list is asked from the engine
  // that is actually running — the id the speech route prints for it is `env` — so
  // it is the engine's own answer, never a table copied into this page. An engine
  // that will not enumerate voices says so in `note`, and those words go on screen;
  // the field still takes a name, because the engine may know one it cannot list.
  const [voices, setVoices] = useState<{ id: string; language: string | null }[]>([])
  const [voicesNote, setVoicesNote] = useState<string | null>(null)
  const [voicesBusy, setVoicesBusy] = useState(false)
  // The engine's own spelling for the name this conversation holds. A voice kept in
  // this browser can be spelled differently from how the engine writes it — "Goldfinch"
  // and "goldfinch" are the same voice, and the engine is the authority on its own
  // names — so the dropdown points at the row it means and offers one press to take
  // the engine's spelling (ADR-065). The name is never rewritten on its own.
  const spell = voiceChoice(voices, voice)

  const loadVoices = () => {
    setVoicesBusy(true)
    api.speech.voices('env')
      .then((r) => {
        setVoices(r.voices ?? [])
        setVoicesNote(r.note ?? null)
      })
      .catch((e) => {
        setVoices([])
        setVoicesNote(`asking the running engine which voices it has failed: ${String(e)}`)
      })
      .finally(() => setVoicesBusy(false))
  }

  useEffect(() => {
    if (!ttsEngine) {
      setVoices([])
      setVoicesNote(null)
      return
    }
    loadVoices()
  }, [ttsEngine])

  // Expression support comes from the server per active provider — never a
  // table copied into the UI. Contract (GET /api/v1/speech/expressions):
  // per key {kind: native|approximated|unavailable, substitute, send}.
  useEffect(() => {
    const load = async () => {
      try {
        const tok = localStorage.getItem('vf_admin_token')
        const res = await fetch('/api/v1/speech/expressions', {
          headers: tok ? { Authorization: `Bearer ${tok}` } : {},
        })
        if (!res.ok) {
          // a server-side reason (400/401/503 detail) is shown to the user as
          // written by the provider; only a missing body falls back to the code
          const body = await res.json().catch(() => null)
          const why = body && typeof body.detail === 'string' ? body.detail
            : `no support list (${res.status})`
          throw new Error(why)
        }
        const raw: any = await res.json()
        const map: any = raw.keys ?? raw.expressions ?? raw.markers ?? {}
        const norm: Record<string, ExprEntry> = {}
        for (const k of Object.keys(map)) {
          const e: any = map[k] ?? {}
          norm[k] = {
            kind: String(e.kind ?? e.state ?? e.status ?? '').toLowerCase(),
            substitute: String(e.substitute ?? e.sub ?? e.instead ?? ''),
            send: String(e.send ?? e.marker_style ?? e.marker ?? ''),
          }
        }
        setExpr(norm)
        const pname = typeof raw.provider === 'string' ? raw.provider
          : String(raw.provider?.name ?? raw.provider?.label ?? '')
        setProviderName(pname || null)
        setExprNote(null)
      } catch (e) {
        setExpr(null)
        setProviderName(null)
        setExprNote(`provider support unknown (${e instanceof Error ? e.message : String(e)}) — the server gave no expression-support list, so no chip is claimed to work; dim chips insert nothing`)
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  // "Hear it": preview the composer text through the SAME speech path the live
  // pipeline uses (POST /speech/lab), then play the audio the provider really
  // returned — never a simulated one.
  const [preview, setPreview] = useState<LabResult | null>(null)
  const [previewUrl, setPreviewUrl] = useState('')
  const [previewErr, setPreviewErr] = useState<string | null>(null)
  const [hearing, setHearing] = useState(false)

  const hearIt = async () => {
    if (!input.trim()) return
    setHearing(true)
    try {
      const r = await api.speech.lab(input.trim())
      const bytes = Uint8Array.from(atob(r.audio_b64), (ch) => ch.charCodeAt(0))
      const url = URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }))
      if (previewUrl) URL.revokeObjectURL(previewUrl)
      setPreview(r)
      setPreviewUrl(url)
      setPreviewErr(null)
    } catch (e) {
      if (previewUrl) URL.revokeObjectURL(previewUrl)
      setPreview(null)
      setPreviewUrl('')
      setPreviewErr(String(e))
    } finally {
      setHearing(false)
    }
  }

  // Clicking a lit chip inserts its marker at the marker cursor in the
  // composer. Only keys the server calls native or approximated may be
  // inserted; the marker style sent is whatever the server asked for.
  const pick = (key: string) => {
    const en = expr?.[key]
    if (!en) return
    if (en.kind !== 'native' && en.kind !== 'approximated') return
    const marker = en.send || `{${key}}`
    let t = input
    let here = Math.max(0, Math.min(caret, t.length))
    if (key.startsWith('e:')) {
      // one emotion per answer: a new pick replaces the previous one
      const m = /\{e:[a-z]+\}/.exec(t)
      if (m) {
        t = t.slice(0, m.index) + t.slice(m.index + m[0].length)
        if (m.index < here) here -= m[0].length
      }
    }
    const head = t.slice(0, here)
    const tail = t.slice(here)
    const pre = head && !head.endsWith(' ') ? ' ' : ''
    const post = tail && !tail.startsWith(' ') ? ' ' : ''
    const add = pre + marker + post
    setInput(head + add + tail)
    setCaret(head.length + add.length)
  }

  const busy = thinking || liveReply.length > 0
  const audio = audioElRef.current
  const audioState =
    audio ? (audio.paused ? (audio.currentTime > 0 ? 'reply finished' : 'idle') : 'reply playing')
      : 'no audio element'

  // Which markers each assistant turn used, from the speech-carrying deltas,
  // and which finished-turn events exist, in order (they pair with history's
  // assistant entries in the same order the session appended them).
  const markersByTurn: Record<string, string[]> = {}
  const finishedTurns: string[] = []
  for (const e of events) {
    if (e.type === 'assistant.text.delta' && e.turn_id) {
      const arr = markersByTurn[e.turn_id] ?? (markersByTurn[e.turn_id] = [])
      for (const m of String(e.payload.speech ?? '').matchAll(MARKER_G)) {
        if (!arr.includes(m[1])) arr.push(m[1])
      }
    } else if (e.type === 'assistant.response.completed' || e.type === 'assistant.interrupted') {
      if (e.turn_id) finishedTurns.push(e.turn_id)
    }
  }
  let liveTurn: string | null = null
  for (const e of events) {
    if (e.type === 'assistant.text.delta' && e.turn_id && finishedTurns.indexOf(e.turn_id) === -1) liveTurn = e.turn_id
  }
  const rows: Array<{ m: Msg; tid: string | null }> = []
  {
    let ai = 0
    for (const m of history) {
      if (m.role === 'assistant') {
        rows.push({ m, tid: finishedTurns[ai] ?? null })
        ai += 1
      } else {
        rows.push({ m, tid: null })
      }
    }
  }
  const recent = rows.slice(-14).reverse() // newest first; oldest at the bottom

  const caretHere = Math.max(0, Math.min(caret, input.length))

  const markerNote = (keys: string[]) => (
    keys.length > 0
      ? <ExpressiveNote keys={keys} expr={expr} provider={providerName} />
      : <div className="text-xs text-[var(--vf-ink-dim)]">spoken plain — no expressive markers used</div>
  )

  return (
    <div className="vf-page space-y-4">
      {/* 1 · hero: what this page is and what it can do right now */}
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Voice Studio</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            The LocFinch page for talking to the assistant hands-free: type or say a line, steer
            how it sounds with expression markers, and hear real provider speech. Every state
            below is what the backend reports right now.
          </p>
        </div>
        {/* The chips below change on their own -- a session opens, a mic goes live,
            a voice comes up -- and a reader who cannot see the colour shift gets no
            other signal, so the row is a polite live region. (ADR-089) */}
        <div role="status" aria-live="polite" className="flex flex-wrap gap-2 justify-end">
          <span className={status === 'connected' ? 'vf-chip-ok' : status === 'closed' ? 'vf-chip-err' : 'vf-chip-idle'}>
            session: {status}
          </span>
          <span className={micState === 'live' ? 'vf-chip-ok' : micState === 'off' ? 'vf-chip-idle' : 'vf-chip-warn'}>
            mic: {micState}
          </span>
          <span className={ttsEngine ? 'vf-chip-ok' : 'vf-chip-idle'}>
            voice replies: {ttsEngine ?? 'off'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {/* session on/off + mic; primary action Start/Stop */}
        <div className="vf-card space-y-2">
          <div className="flex gap-2 flex-wrap">
            {status !== 'connected'
              ? <button onClick={start} className="vf-btn">Start session</button>
              : <button onClick={stop} className="vf-btn-danger">Stop session</button>}
            {status === 'connected' && (
              <button onClick={toggleMic} className="vf-btn">
                {micState === 'requesting' ? 'Waiting for permission…'
                  : micState === 'connecting' ? 'Connecting…'
                  : micState === 'live' ? 'Mute the mic'
                  : micState === 'error' ? 'Retry the mic'
                  : 'Enable the mic'}
              </button>
            )}
          </div>
          <div role="status" aria-live="polite" className="text-xs text-[var(--vf-ink-dim)]">
            mic: {micState}
            {micState === 'live' && (speaking ? ' · you appear to be speaking' : ' · listening for your speech')}
            {status === 'connected' && sess && <> · policy this session started with: profile {sess.profile_id}, interruption {sess.interruption_mode}</>}
          </div>
          {micError && <div role="alert" className="text-sm text-[var(--vf-warn)]">mic problem: {micError}</div>}
          {error && <div role="alert" className="text-sm text-[var(--vf-err)]">session problem: {error}</div>}
        </div>

        {/* (a) say it — the composer; its primary action is "Send" */}
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Say it</div>
          <input
            value={input}
            onChange={(e) => {
              const nv = e.target.value
              const old = input
              let p = 0
              while (p < old.length && p < nv.length && old.charCodeAt(p) === nv.charCodeAt(p)) p += 1
              setInput(nv)
              setCaret(Math.min(p, nv.length))
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && input.trim()) sendTurn()
              if (e.key === 'ArrowLeft') setCaret(Math.max(0, caretHere - 1))
              if (e.key === 'ArrowRight') setCaret(Math.min(input.length, caretHere + 1))
            }}
            aria-label="what to say"
            placeholder="Type what you want to say, then send it…"
            className="w-full bg-zinc-950 border border-zinc-700 rounded-md px-3 py-2 text-sm"
          />
          <div className="font-mono text-xs text-[var(--vf-ink-dim)]">
            marker cursor: {input.slice(0, caretHere)}▏{input.slice(caretHere)}
          </div>
          <div className="flex gap-2">
            <button onClick={sendTurn} className="vf-btn">Send</button>
            <button onClick={interrupt} disabled={!busy} className="vf-btn disabled:opacity-40" title="Interrupt the live reply">Interrupt</button>
          </div>
        </div>

        {/* (b) expression controls — the lit set is decided by the server */}
        <ExpressionChips expr={expr} provider={providerName} unknown={exprNote ?? 'provider support unknown'} pick={pick} />

        {/* (c) voice + provider state; primary action "Hear it" */}
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Voice and provider — live</div>
          <div className="vf-kv">
            <div>voice engine <span className="font-mono">{ttsEngine ?? 'no text-to-speech engine selected'}</span></div>
            <div>expression support <span className="font-mono">{expr ? `${providerName ?? 'unnamed provider'} · ${Object.keys(expr).length} markers mapped` : 'unknown — the server gave no support list (reason shown above)'}</span></div>
            <div>session reply <span className="font-mono">{audioState}</span></div>
            <div>session <span className="font-mono">{sessionId ?? 'not started'}</span></div>
          </div>
          {ttsEngine && (
            <>
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={voiceReplies} onChange={(e) => setVoiceReplies(e.target.checked)} />
                Voice replies
                <span className="text-xs text-[var(--vf-ink-dim)]">
                  (engine: {ttsEngine}
                  {ttsEngine === 'mock_tts' ? ' — the mock engine answers with tones, not a real voice' : ''})
                </span>
              </label>
              {/* The voice this conversation answers in. Choosing it is not a
                  setting for the engine — it is this session's, kept per browser,
                  and the engine reads it sentence by sentence (ADR-064). */}
              <div className="flex items-center gap-2 flex-wrap text-sm">
                <span className="text-[var(--vf-ink-dim)]">this conversation answers in</span>
                <select
                  aria-label="the voice this conversation answers in"
                  value={spell ?? voice}
                  onChange={(e) => setVoice(e.target.value)}
                  className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                >
                  <option value="">what the engine was built with</option>
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>{v.id}{v.language ? ` — ${v.language}` : ''}</option>
                  ))}
                </select>
                <button type="button" className="vf-btn text-xs" onClick={loadVoices} disabled={voicesBusy}>
                  {voicesBusy ? 'asking the engine…' : 'ask the engine again'}
                </button>
              </div>
              <div className="text-xs text-[var(--vf-ink-dim)]">
                {voicesNote
                  ? `${voicesNote} — the box still takes a name you know, and the engine decides whether it has it`
                  : `${voices.length} voice name(s) the engine itself listed`}
                {/* The page says which state the name is in: a chosen voice only
                    answers a conversation that exists, and with none open it is a
                    name held in this browser for the next one (ADR-064). */}
                {voice
                  ? s.sessionId
                    ? ` · this conversation answers in ${voice} — the change lands on what is spoken next; a sentence already speaking finishes first.`
                    : ` · no conversation is open here, so ${voice} is kept in this browser and the next conversation starts in it.`
                  : ''}
              </div>
              {spell && spell !== voice ? (
                <div className="flex items-center gap-2 flex-wrap text-xs text-[var(--vf-ink-dim)]">
                  <span>{`this conversation holds "${voice}"; this engine writes the same voice as "${spell}" — the change is only in how the name is spelled`}</span>
                  <button type="button" className="vf-btn text-xs" onClick={() => setVoice(spell)}>{`use "${spell}"`}</button>
                </div>
              ) : null}
              <button onClick={hearIt} disabled={!input.trim()} className="vf-btn disabled:opacity-40">Hear it</button>
              {hearing && <div className="text-xs text-[var(--vf-ink-dim)]">one preview call through the live speech path — timings measured here…</div>}
              {preview && (
                <>
                  <audio controls src={previewUrl} className="w-full" />
                  <div className="text-xs font-mono text-[var(--vf-ink-dim)]">
                    measured on this call: first audio {preview.metrics.ttfa_ms} ms · synthesis {preview.metrics.wall_ms} ms
                    · audio {Math.round(preview.metrics.audio_s * 100) / 100} s · {preview.metrics.chunks} chunk(s)
                    {preview.metrics.truncated ? ' · truncated at 30 s' : ''}
                  </div>
                  <div className="text-xs text-[var(--vf-ink-dim)]">
                    provider used: {preview.provider.label} ({preview.provider.name})
                    · {preview.provider.report.expressive_capable ? 'renders expressive tags natively' : 'expressive markers go through its approximation path'}
                  </div>
                </>
              )}
              {previewErr && <div className="text-sm text-[var(--vf-err)]">hearing it failed: {previewErr}</div>}
            </>
          )}
          {!ttsEngine && (
            <div className="text-xs text-[var(--vf-ink-dim)]">
              No voice engine is on, so there is nothing to hear and voice replies are off.
            </div>
          )}
        </div>

        {/* (d) transcript — newest turn at the TOP, oldest at the bottom */}
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Conversation — newest first</div>
          {rows.length === 0 && !liveReply && <div className="text-xs text-[var(--vf-ink-dim)]">Nothing said in this session yet.</div>}
          {liveReply && (
            <div className="space-y-1">
              <div className="vf-quote">assistant, mid-reply right now: {liveReply} <span className="animate-pulse">▍</span></div>
              {liveTurn ? markerNote(markersByTurn[liveTurn] ?? []) : (
                <div className="text-xs text-[var(--vf-ink-dim)]">marker use not visible yet for this reply</div>
              )}
            </div>
          )}
          {thinking && <div className="text-xs text-[var(--vf-ink-dim)]">assistant is thinking…</div>}
          {recent.map((r, i) => (
            <div key={i} className="space-y-1">
              <div className="vf-quote">
                {r.m.role === 'user' ? 'you' : 'assistant'}: {r.m.text}
                {r.m.interrupted && ' (stopped mid-reply)'}
                {r.m.stt && <span className="text-xs"> (heard by speech-to-text: {r.m.stt}, segment mode)</span>}
              </div>
              {r.m.role === 'assistant' && (
                r.tid ? markerNote(markersByTurn[r.tid] ?? [])
                  : <div className="text-xs text-[var(--vf-ink-dim)]">marker use not visible for this turn (older than the live event log)</div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* approvals — only while something waits for one */}
      {pendingConfirms.length > 0 && (
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">
            Waiting for your approval — nothing has been executed
          </div>
          {pendingConfirms.map((p) => (
            <div key={p.confirm_id} className="space-y-2">
              <div className="text-xs text-[var(--vf-ink-dim)]">
                {p.expires_in_s} s left before it is dropped; requested with{' '}
                <span className="font-mono">{shown(p.args)}</span>.
              </div>
              <div className="flex gap-2">
                <button onClick={() => resolveConfirm(p.confirm_id, true)} className="vf-btn">
                  Approve {p.name}
                </button>
                <button onClick={() => resolveConfirm(p.confirm_id, false)} className="vf-btn-danger">
                  Deny {p.name}
                </button>
              </div>
            </div>
          ))}
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Approving re-checks the full allowlist (global domains + this profile's entities) before the call runs.
          </div>
        </div>
      )}

      {/* the same event log the session runs on — words, not raw payloads */}
      <div className="space-y-1">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Live events</div>
        <pre className="font-mono text-xs leading-5 max-h-96 overflow-auto whitespace-pre-wrap">
          {events.map((e, i) => (
            <div key={i}>{new Date(e.ts).toLocaleTimeString()} {e.type} {shown(e.payload)}</div>
          ))}
          {events.length === 0 && <span className="text-[var(--vf-ink-dim)]">No events yet.</span>}
        </pre>
      </div>
    </div>
  )
}
