import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { LabResult, SpeechStatus } from '../lib/api'
import { useSession } from '../lib/session'
import { describeMicError } from '../lib/webrtc'

const STANDARD_TEST =
  'Oh, nice one {laugh} that is really funny, {laugh} right? {e:amused} I like it. ' +
  '{p:thoughtful} Hmm, but {sigh} well, {e:reflective} maybe not every time.{p:short} ' +
  'Anyway {d:soft} the point is small.'

export default function LabPage() {
  const [sp, setSp] = useState<SpeechStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [text, setText] = useState(STANDARD_TEST)
  const [engineId, setEngineId] = useState<string>('')
  const [voice, setVoice] = useState<string>('')
  const [speed, setSpeed] = useState('1')
  const [voices, setVoices] = useState<{ list: { id: string; language: string | null }[]; note: string } | null>(null)
  const [result, setResult] = useState<LabResult | null>(null)
  const [audioUrl, setAudioUrl] = useState<string>('')
  const [busy, setBusy] = useState(false)

  // Voice comparison: one sentence, three voices, measured per slot.
  const [cmpSentence, setCmpSentence] = useState(
    'The voice lab asked three different voices to say this very sentence.',
  )
  const [cmpEngines, setCmpEngines] = useState(Array(3).fill(''))
  const [cmpVoices, setCmpVoices] = useState(Array(3).fill(''))
  const [cmpResults, setCmpResults] = useState<Array<LabResult | null>>([])
  const [cmpErrs, setCmpErrs] = useState(Array(3).fill(''))
  const [cmpUrls, setCmpUrls] = useState(Array(3).fill(''))
  const [cmpBusy, setCmpBusy] = useState(false)

  async function compareVoices() {
    setCmpBusy(true)
    try {
      const errs = Array(3).fill('')
      const rs: Array<LabResult | null> = await Promise.all(
        [0, 1, 2].map(async (i) => {
          try {
            return await api.speech.lab(
              cmpSentence, cmpEngines[i] || undefined, cmpVoices[i] || undefined,
            )
          } catch (e) {
            errs[i] = String(e)
            return null
          }
        }),
      )
      cmpUrls.forEach((u) => { if (u) URL.revokeObjectURL(u) })
      const urls = rs.map((r) => {
        if (!r) return ''
        const bytes = Uint8Array.from(atob(r.audio_b64), (ch) => ch.charCodeAt(0))
        return URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }))
      })
      setCmpResults(rs)
      setCmpErrs(errs)
      setCmpUrls(urls)
      setErr(null)
    } finally {
      setCmpBusy(false)
    }
  }

  // Microphone side: independent getUserMedia check — does not touch the live session.
  const [micRun, setMicRun] = useState(false)
  const [micStatus, setMicStatus] = useState('not started')
  const [micLevel, setMicLevel] = useState(0)
  const [micDb, setMicDb] = useState(-90)
  const [sens, setSens] = useState('normal')
  const [speechMs, setSpeechMs] = useState(0)

  useEffect(() => {
    if (!micRun) return
    let teardown: () => void = () => {}
    const go = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
        const ctx = new AudioContext()
        const src = ctx.createMediaStreamSource(stream)
        const an = ctx.createAnalyser()
        an.fftSize = 1024
        src.connect(an)
        const data = new Uint8Array(an.frequencyBinCount)
        const th = { quiet: -38, normal: -28, loud: -18 }[sens] ?? -28
        setMicStatus('listening — speak, tap the desk, watch the bar and dB number')
        let heldFrom = 0
        const tick = () => {
          an.getByteFrequencyData(data)
          let sum = 0
          for (const x of data) sum += x * x
          const rms = Math.sqrt(sum / data.length) / 255
          const db = 20 * Math.log10(rms + 1e-9)
          setMicLevel(Math.max(0, Math.min(1, (db + 50) / 50)))
          setMicDb(db)
          if (db > th) {
            if (!heldFrom) heldFrom = Date.now()
            setSpeechMs(Date.now() - heldFrom)
          } else {
            heldFrom = 0
            setSpeechMs(0)
          }
        }
        tick()
        const iv = setInterval(tick, 150)
        teardown = () => {
          clearInterval(iv)
          stream.getTracks().forEach((track) => track.stop())
          ctx.close()
        }
      } catch (e) {
        setMicStatus(`microphone blocked: ${describeMicError(e)}`)
      }
    }
    go()
    return () => teardown()
  }, [micRun, sens])

  // Live STT readout: same live conversation the Voice Studio is running.
  const live = useSession()
  const finals = live.events.filter((e) => e.type === 'user.transcript.final')
  const lastFinal = finals.length ? finals[finals.length - 1] : null
  const partials = live.events.filter((e) => e.type === 'user.transcript.partial')
  const lastPartial = partials.length ? partials[partials.length - 1] : null

  useEffect(() => {    const load = async () => {
      try {
        const s = await api.speech.get()
        setSp(s)
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 10000)
    return () => clearInterval(t)
  }, [])

  async function run() {
    setBusy(true)
    try {
      const r = await api.speech.lab(
        text,
        engineId || undefined,
        voice || undefined,
        Number(speed) || undefined,
      )
      setResult(r)
      const bytes = Uint8Array.from(atob(r.audio_b64), (ch) => ch.charCodeAt(0))
      const url = URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }))
      if (audioUrl) URL.revokeObjectURL(audioUrl)
      setAudioUrl(url)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(false)
    }
  }

  const engines = (sp?.engines ?? []).filter((e) => e.buildable !== false)
  useEffect(() => {
    if (!engineId) {
      setVoices(null)
      return
    }
    const load = async () => {
      try {
        const v = await api.speech.voices(engineId)
        setVoices({ list: v.voices, note: v.note })
      } catch (e) {
        setVoices({ list: [], note: String(e) })
      }
    }
    load()
  }, [engineId])

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Speech Laboratory</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Type anything, press speak: the text goes through the exact path your live conversations
            use — sentence splitting, expressive markers, and each engine's honest rendering of them.
            Timings are measured at this call, never estimates. The lab covers both sides of a
            conversation now: your microphone in (check below), and the engines' speech out.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">last call rejected</span>}
          <span className={sp ? 'vf-chip-ok' : 'vf-chip-err'}>
            engines read: {sp ? engines.length : 0}
          </span>
          <span className="vf-chip-ok">
            default engine: {engines.length ? (engines.find((e) => e.selected)?.name ?? 'the live one, unnamed here') : 'none listed'}
          </span>
          <span className={live.status === 'connected' && live.events.length > 0 ? 'vf-chip-ok' : 'vf-chip-idle'}>
            live conversation: {live.status === 'connected' ? `${live.events.length} event(s) read` : 'not connected'}
          </span>
          <span className={micRun ? 'vf-chip-ok' : 'vf-chip-idle'}>
            microphone test: {micRun ? 'running' : 'not started'}
          </span>
        </div>
      </div>

      <div className="vf-warnbox">
        Speed is offered where the synthesis path has it; pitch is not part of the current path, so
        the lab does not pretend to offer it.
      </div>

      <div className="vf-stack">
        {err && <div className="text-sm text-[var(--vf-err)]">{err}</div>}

        {/* one primary action: speak the text */}
        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Say it</div>
        <textarea
          aria-label="the text to speak"
          value={text}
          onChange={(e) => setText(e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md p-2 w-full h-24 font-mono text-xs"
          rows={4}
        />
        <div className="text-xs text-[var(--vf-ink-dim)]">
          Markers you can use: {`{laugh} {chuckle} {giggle} {sigh} {gasp} {breath} {yawn}`} for
          vocalizations, {`{p:short} {p:thoughtful} {p:dramatic}`} for pauses, {`{e:amused} {e:concerned} …`}
          for emotion, {`{d:whisper} {d:soft} {d:fast} …`} for delivery — but check the engine card below:
          markers the engine cannot honor become the approximation it advertises, never silence and never a fake clip.
        </div>

        <select
          aria-label="which speech engine speaks it"
          value={engineId || '(live default engine)'}
          onChange={(e) => setEngineId(e.target.value === '(live default engine)' ? '' : e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md py-1"
        >
          <option value="(live default engine)">(live default engine)</option>
          {engines.map((e) => <option key={e.id} value={e.id}>{e.name} — {e.id}</option>)}
        </select>

        {voices && (
          <select
            aria-label="which voice speaks it"
            value={voice || '(as configured)'}
            onChange={(e) => setVoice(e.target.value === '(as configured)' ? '' : e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md py-1"
          >
            <option value="(as configured)">(as configured)</option>
            {voices.list.map((v) => <option key={v.id} value={v.id}>{v.id}{v.language ? ` · ${v.language}` : ''}</option>)}
          </select>
        )}
        {voices?.note && <div className="text-xs text-[var(--vf-ink-dim)]">voice listing: {voices.note}</div>}

        <label className="flex items-center gap-2 text-xs">
          <span className="text-[var(--vf-ink-dim)]">speed (0.5–2)</span>
          <input
            value={speed}
            onChange={(e) => setSpeed(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 w-16 font-mono text-xs"
          />
        </label>

        <button onClick={run} className="vf-btn">Say it out loud</button>
        {busy && <div className="text-xs text-[var(--vf-ink-dim)]">speaking… one request, timings measured now</div>}
        {result && (
          <>
            <div className="vf-rule" />
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Result — measured at this call</div>
            <audio controls src={audioUrl} className="w-full" />
            <div className="vf-kv">
              <div>first audio <span className="font-mono">{result.metrics.ttfa_ms} ms</span></div>
              <div>total synth <span className="font-mono">{result.metrics.wall_ms} ms</span></div>
              <div>audio length <span className="font-mono">{result.metrics.audio_s} s</span></div>
              <div>real-time factor <span className="font-mono">{result.metrics.rtf} {result.metrics.rtf !== null && result.metrics.rtf < 1 ? '(faster than speech)' : ''}</span></div>
              <div>chunks <span className="font-mono">{result.metrics.chunks}</span></div>
              <div>completeness <span className="font-mono">{result.metrics.truncated ? 'truncated at 30 s' : 'complete'}</span></div>
              <div>engine <span className="font-mono">{result.provider.label} ({result.provider.name}) · expressive: {result.provider.report.expressive_capable ? 'native tags' : 'approximation path'}</span></div>
            </div>
            <div className="text-xs text-[var(--vf-ink-dim)] space-y-1">
              {result.segments.map((s, i) => (
                <div key={i} className="font-mono">
                  “{s.text ?? '(pause only)'}”{s.pause_after_ms ? ` + ${s.pause_after_ms} ms silence` : ''}
                </div>
              ))}
            </div>
            <div className="vf-warnbox">
              Segments above are what the engine was actually asked to say — native tags stay in
              the text; approximated markers show as the words or beats they became.
            </div>
          </>
        )}
        </div>

        {/* microphone in: one action — start or stop the browser-side test */}
        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Check your microphone</div>
          <button
            onClick={() => setMicRun(!micRun)}
            className="vf-btn"
          >
            {micRun ? 'Stop the microphone test' : 'Start the microphone test'}
          </button>
          <select
            aria-label="how sensitive the microphone test is"
          value={sens}
          onChange={(e) => setSens(e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md py-1"
        >
          <option value="quiet">quiet room — detect softly</option>
          <option value="normal">normal</option>
          <option value="loud">loud — only clear speech counts</option>
        </select>
        <p className="text-xs text-[var(--vf-ink-dim)]">{micStatus}</p>
        {micRun && (
          <>
            <div className="h-2 bg-[var(--vf-line)] rounded" style={{ width: `${Math.round(micLevel * 100)}%` }}>
              <div className="h-2 bg-[var(--vf-accent)] rounded w-full" />
            </div>
            <div className="text-xs font-mono text-[var(--vf-ink-dim)]">
              level {micDb.toFixed(0)} dB · speech held: {speechMs > 0 ? `${Math.round(speechMs)} ms` : 'no sustained sound above the pick-up level yet'}
            </div>
            <div className="vf-warnbox">
              This detection is browser-side and complements the server's VAD settings — those stay on
              the Assistants page; the inspector shows which side heard what during a real conversation.
            </div>
          </>
        )}
      </div>

        {/* voice comparison: one sentence through three voices, measured per slot */}
        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Compare three voices</div>
        <label className="flex items-center gap-2 text-xs">
          <span className="text-[var(--vf-ink-dim)]">sentence</span>
          <input
            value={cmpSentence}
            onChange={(e) => setCmpSentence(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 w-full text-xs"
          />
        </label>
        {[0, 1, 2].map((i) => (
          <div key={i} className="grid grid-cols-2 gap-x-2 text-xs">
            <select
              aria-label={`engine for comparison row ${i + 1}`}
              value={cmpEngines[i] || '(default engine)'}
              onChange={(e) => {
                const arr = [...cmpEngines]
                arr[i] = e.target.value === '(default engine)' ? '' : e.target.value
                setCmpEngines(arr)
              }}
            >
              <option value="(default engine)">(default engine)</option>
              {engines.map((en) => (
                <option key={en.id} value={en.id}>{en.id} — {en.name}</option>
              ))}
            </select>
            <input
              aria-label={`voice for comparison row ${i + 1}`}
              value={cmpVoices[i]}
              onChange={(e) => {
                const arr = [...cmpVoices]
                arr[i] = e.target.value
                setCmpVoices(arr)
              }}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 w-40"
              placeholder="(as configured — or paste a voice name)"
            />
          </div>
        ))}
        <button onClick={compareVoices} className="vf-btn">Compare the three</button>
        {cmpBusy && <div className="text-xs text-[var(--vf-ink-dim)]">comparing… three syntheses, each measured</div>}
        {cmpResults.map((r, i) => (
          r ? (
            <div key={i} className="space-y-1">
              <audio controls src={cmpUrls[i]} className="w-full" />
              <div className="text-xs font-mono text-[var(--vf-ink-dim)]">
                slot {i + 1}: {cmpEngines[i] || 'default engine'} · voice {cmpVoices[i] || '(as configured)'} ·
                first audio {r.metrics.ttfa_ms} ms · total {r.metrics.wall_ms} ms · rtf {r.metrics.rtf}
              </div>
            </div>
          ) : (
            <div key={i} className="text-xs text-[var(--vf-err)]">slot {i + 1} failed: {cmpErrs[i]}</div>
          )
        ))}
        <div className="vf-warnbox">
          The three timings above were taken in one batch on this machine, at the same moment — compare
          them with each other, not against a call made later.
        </div>
      </div>

        {/* what the live conversation heard — same session, same server */}
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Live speech-to-text check</div>
          {lastFinal ? (
            <div className="space-y-1">
              <div className="text-xs text-[var(--vf-ink)]">last thing heard, in full:</div>
              <div className="vf-quote">{lastFinal.payload.text ?? ''}</div>
              <div className="text-xs font-mono text-[var(--vf-ink-dim)]">{new Date(lastFinal.ts).toLocaleTimeString()}</div>
            </div>
          ) : lastPartial ? (
            <div className="text-xs text-[var(--vf-ink-dim)]">partial so far: {lastPartial.payload.text ?? ''}</div>
          ) : (
            <p className="text-xs text-[var(--vf-ink-dim)]">
              No transcript yet — open the Voice Studio, switch the microphone on and speak:
              this panel reads the same live session and shows exactly what the server heard.
            </p>
          )}
          {live.micError && <div className="text-xs text-[var(--vf-err)]">session mic: {live.micError}</div>}
        </div>
      </div>
    </div>
  )
}
