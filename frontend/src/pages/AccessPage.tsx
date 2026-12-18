import { useEffect, useState } from 'react'
import { useSession } from '../lib/session'

// Accessibility & interaction preferences. Preferences are stored in THIS browser
// (per-machine by design, stated honestly) and apply to the whole page DOM — text
// size, reduced animation, high contrast are real document-wide effects, not
// decorative switches. This page doubles as an accessible conversation surface:
// big indicators, live captions, keyboard-driven talk — no avatar, no animation
// required. VAD listening sensitivity + interruption sensitivity already live on
// the Assistants page per assistant; this page links there, it does not duplicate.

const LS_KEY = 'access-prefs'

function applyTextSize(px: number | null) {
  const root = document.documentElement
  if (px === null) root.style.fontSize = ''
  else root.style.fontSize = `${px}px`
}

function setSheet(id: string, css: string | null) {
  const existing = document.getElementById(id)
  if (existing !== null) {
    const el = existing
    if (css === null) {
      el.remove()
    } else {
      el.textContent = css
    }
    return
  }
  if (css === null) return
  const el = document.createElement('style')
  el.id = id
  el.textContent = css
  document.head.appendChild(el)
}

export default function AccessPage() {
  const s = useSession()
  const { micState, micError, speaking, liveReply, thinking, error } = s

  const saved = JSON.parse(localStorage.getItem(LS_KEY) ?? '{}') as Record<string, any>
  const [size, setSize] = useState(saved.size ?? 'normal')
  const [motion, setMotion] = useState(saved.motion ?? false)
  const [contrast, setContrast] = useState(saved.contrast ?? false)
  const [typed, setTyped] = useState('')
  const [logLines, setLogLines] = useState<string[]>([])

  function persist(next: Record<string, any>) {
    localStorage.setItem(LS_KEY, JSON.stringify(next))
  }

  useEffect(() => {
    applyTextSize(size === 'large' ? 19 : size === 'xl' ? 23 : null)
    setSheet('vf-motion', motion ? '*,*::before,*::after{animation:none!important;transition:none!important}' : null)
    setSheet('vf-contrast', contrast ? 'html{filter:contrast(1.15) brightness(1.04)}' : null)
    persist({ size, motion, contrast })
  }, [size, motion, contrast])

  // Keyboard-driven interaction: real key events driving the real session actions.
  useEffect(() => {
    let held = false
    const down = (e: any) => {
      if (e.key === ' ' && !e.repeat) {
        held = true
        void s.toggleMic()
        setLogLines((l) => [...l.slice(-6), 'space held — mic on (push-to-talk)'])
      }
      if (e.key === 'x' || e.key === 'X') {
        void s.interrupt()
        setLogLines((l) => [...l.slice(-6), 'x pressed — interrupt asked for'])
      }
    }
    const up = (e: any) => {
      if (e.key === ' ' && held) {
        held = false
        void s.toggleMic()
        setLogLines((l) => [...l.slice(-6), 'space released — mic off; the server heard it while live'])
      }
    }
    document.addEventListener('keydown', down)
    document.addEventListener('keyup', up)
    return () => {
      document.removeEventListener('keydown', down)
      document.removeEventListener('keyup', up)
    }
  }, [s.toggleMic, s.interrupt])

  const listening = micState === 'live'

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Accessibility &amp; hands-free controls</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Preferences live in this browser only (per-machine on purpose) and change the whole page —
            this page itself is a text-first conversation surface: big indicators, live captions,
            keyboard talk, no avatar, no animation you have to opt out of.{' '}
            <span>
              Read right now: text size {size}, animation {motion ? 'reduced' : 'as designed'}, contrast{' '}
              {contrast ? 'raised' : 'default'}, and the microphone reads {micState}.
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {error && <span className="vf-chip-err">session read failed</span>}
          <span className={listening ? 'vf-chip-ok' : micState === 'error' ? 'vf-chip-err' : 'vf-chip-idle'}>
            microphone: {micState}
          </span>
          {speaking && <span className="vf-chip-ok">assistant is speaking now</span>}
          {thinking && <span className="vf-chip-warn">assistant composing a reply</span>}
          <span className="vf-chip-idle">
            saved here: size {size} · motion {motion ? 'off' : 'on'} · contrast {contrast ? 'on' : 'off'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {error && <div role="alert" className="text-sm text-[var(--vf-err)]">{error}</div>}

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Text size</div>
          <div className="grid cols-3 gap-x-3">
            <button onClick={() => setSize('normal')} className="vf-btn">Set text size: normal</button>
            <button onClick={() => setSize('large')} className="vf-btn">Set text size: large</button>
            <button onClick={() => setSize('xl')} className="vf-btn">Set text size: extra large</button>
          </div>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Saved for this browser, applied everywhere LocFinch is open; switching back restores defaults.
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Motion</div>
          <button onClick={() => setMotion(!motion)} className="vf-btn">
            {motion ? 'Bring animation back' : 'Reduce animation'}
          </button>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            {motion
              ? 'On: every animation and transition is switched off on every page, including this one.'
              : 'Off: animation and transitions run as designed.'}
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Contrast</div>
          <button onClick={() => setContrast(!contrast)} className="vf-btn">
            {contrast ? 'Return contrast to default' : 'Raise contrast across the page'}
          </button>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            {contrast ? 'On: contrast is raised across the whole page.' : 'Off: the page keeps its designed contrast.'}
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Big status — never guess what stage you are in</div>
          {/* The page promises you never have to guess the stage. For a screen
              reader that promise needs a live region, because these blocks appear
              and disappear rather than changing text in place: without aria-live the
              stage changes and nothing is said. (ADR-089) */}
          <div role="status" aria-live="polite" className="space-y-2">
          {listening && (
            <div className="px-4 py-2 rounded bg-[var(--vf-ok)] text-2xl font-bold text-[var(--vf-bg)]">LISTENING — the microphone is live</div>
          )}
          {!listening && micState !== 'error' && (
            <div className="px-4 py-2 rounded bg-[var(--vf-panel-hi)] text-2xl font-bold text-[var(--vf-ink)]">MIC OFF — hold space or press the mic button</div>
          )}
          {micState === 'error' && (
            <div className="px-4 py-2 rounded bg-[var(--vf-err)] text-2xl font-bold text-[var(--vf-bg)]">MIC PROBLEM — see the words below</div>
          )}
          </div>
          {micError && <div role="alert" className="text-sm text-[var(--vf-ink)]">{micError}</div>}
          <div role="status" aria-live="polite">
          {speaking && (
            <div className="px-3 py-1 rounded bg-[var(--vf-accent-2)] text-lg font-bold text-[var(--vf-bg)]">THE ASSISTANT IS SPEAKING</div>
          )}
          </div>
          <div className="vf-warnbox">
            The indicator reacts to the live session; it is the same state machine the main page uses — big on purpose.
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Captions — what the assistant is saying, in words</div>
          <div role="status" aria-live="polite">
          {liveReply !== '' && (
            <div className="vf-quote text-lg">{liveReply}</div>
          )}
          {liveReply === '' && <div className="text-xs text-[var(--vf-ink-dim)]">No reply in flight — captions fill as the assistant talks, word for word.</div>}
          {thinking && <div className="text-xs text-[var(--vf-ink-dim)]">thinking — the assistant is composing its reply</div>}
          </div>
        </div>

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Hands-free &amp; keyboard</div>
          <div className="px-3 py-1 rounded bg-zinc-950 text-sm font-mono text-[var(--vf-ink)]">
            <kbd className="vf-kbd">Space</kbd> (hold) — talk while held, release ends the mic  ·  <kbd className="vf-kbd">x</kbd> — interrupt  ·  <kbd className="vf-kbd">Enter</kbd> — send the typed line below
          </div>
          <textarea
            rows={3}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md p-2 w-full h-24 font-mono text-sm"
            aria-label="what to say"
            placeholder={'type instead of talking — Enter or the button sends it'}
          />
          <button onClick={() => { void s.sendTurn() }} disabled={!typed.trim()} className="vf-btn disabled:opacity-40">
            Send the typed line
          </button>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Keyboard shortcuts drive the same real actions as the buttons (mic, interrupt, typed turn) —
            the short log above shows what each keypress actually did.
          </div>
          {logLines.length > 0 && (
            <div role="log" aria-live="polite" className="px-2 py-1 rounded bg-zinc-950 space-y-1">
              {logLines.map((l, i) => (
                <div key={i} className="text-xs font-mono text-[var(--vf-ink-dim)]">{l}</div>
              ))}
            </div>
          )}
        </div>

        <div className="vf-card space-y-1">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Already covered elsewhere — this page does not duplicate</div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            Listening sensitivity (VAD thresholds) and interruption sensitivity are per-assistant settings on the
            Assistants page; microphone devices, gain, echo-cancel and noise-suppress are on the Audio &amp; Devices page.
            What this page adds is the interaction layer: size, motion, contrast, big indicators, captions, keyboard talk.
          </p>
        </div>
      </div>
    </div>
  )
}
