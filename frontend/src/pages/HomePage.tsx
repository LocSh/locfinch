import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { useSession } from '../lib/session'
import { NavLink } from 'react-router-dom'
import { type ProviderConfig, type SystemStatus } from '../lib/api'
import PageHero from '../components/PageHero'

// Home dashboard: cards of REAL facts, all visible by default ("keep default
// simple"); the only customization is hiding a card — remembered in this
// browser, never silently, and nothing here fakes a state.

// Every state below is read from a backend field; the words describe what that
// field said, never what we guess it means.
type Tone = 'ok' | 'warn' | 'err' | 'idle'

function chipClass(tone: Tone): string {
  return tone === 'ok' ? 'vf-chip-ok'
    : tone === 'warn' ? 'vf-chip-warn'
    : tone === 'err' ? 'vf-chip-err'
    : 'vf-chip-idle'
}

export default function HomePage() {
  const { status, micState, speaking, sessionId } = useSession()
  const [cfgs, setCfgs] = useState<Record<string, ProviderConfig[]>>({ stt: [], llm: [], tts: [] })
  const [sys, setSys] = useState<SystemStatus | null>(null)
  const [rec, setRec] = useState<{ recordings: { session_id: string; bytes: number; active: boolean }[]; total_bytes: number; retention: { max_sessions: number } } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [hidden, setHidden] = useState<string[]>((JSON.parse(localStorage.getItem('vf_dash_hidden') ?? '[]')) as string[])

  useEffect(() => {
    const load = async () => {
      try {
        const [l, s, r] = await Promise.all([
          api.providerCfg.list(),
          api.system.status(),
          api.webrtc.recordingsAll(),
        ])
        setCfgs(l)
        setSys(s)
        setRec(r)
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  // Locked deployments (auth: "token") need the admin bearer once per browser.
  // The load above failed with a 401 until this input below saved the token to
  // localStorage under 'vf_admin_token' — the shared key lib/api.ts reads;
  // nothing here guesses or hides that requirement. The card also stays visible
  // when a remembered token looks wrong (bad characters or a rejected 401), so
  // there is always a way to clear it from the page, not just from the console.
  const locked = err != null && (sys == null || /admin token|401|cannot be sent|remembered admin token/i.test(err))
  const [tokLen, setTokLen] = useState(() => (localStorage.getItem('vf_admin_token') ?? '').length)
  const saveToken = (t2: string) => {
    localStorage.setItem('vf_admin_token', t2)
    setTokLen(t2.length)
  }
  const clearToken = () => {
    localStorage.removeItem('vf_admin_token')
    setTokLen(0)
  }

  const hide = (id: string) => {
    const h = Array.from(new Set([...hidden, id]))
    localStorage.setItem('vf_dash_hidden', JSON.stringify(h))
    setHidden(h)
  }
  const showAll = () => {
    localStorage.removeItem('vf_dash_hidden')
    setHidden([])
  }

  const svcStatus = (kind: string): { chip: string; tone: Tone; rows: { k: string; v: string }[] } => {
    const c = cfgs[kind].find((x) => x.selected)
    if (!c) {
      // Honest middle state: an engine running from the deploy defaults answers
      // even with no named card (server status proves it).
      const eng = kind === 'stt' ? sys?.stt?.engine : kind === 'tts' ? sys?.tts?.engine : null
      if (eng) {
        return {
          chip: 'working — deploy default',
          tone: 'ok',
          rows: [
            { k: 'engine the server runs', v: eng },
            { k: 'named setup card', v: 'none yet' },
          ],
        }
      }
      return { chip: 'not set up', tone: 'idle', rows: [{ k: 'what to do', v: 'add a card on the AI-services page' }] }
    }
    if (c.last_test && c.last_test.ok) {
      const t = c.last_test
      return {
        chip: 'connected',
        tone: 'ok',
        rows: [
          { k: 'card in use', v: c.name },
          ...(t.latency_ms != null ? [{ k: 'last test answered in', v: `${t.latency_ms} ms` }] : []),
          { k: 'that test ran at', v: new Date(t.at).toLocaleString() },
        ],
      }
    }
    if (c.last_test) {
      return {
        chip: 'last test failed',
        tone: 'err',
        rows: [{ k: 'card in use', v: c.name }, { k: 'the server said', v: c.last_test.detail }],
      }
    }
    return {
      chip: 'added, not tested',
      tone: 'warn',
      rows: [{ k: 'card in use', v: c.name }, { k: 'to check it', v: 'run the test on the AI-services page' }],
    }
  }

  const card = (id: string, title: string, body: () => any) => (
    hidden.includes(id)
      ? null
      : (
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">{title}</div>
          {body()}
          <button onClick={() => hide(id)} className="vf-btn">Hide this card (this browser only)</button>
        </div>
      )
  )

  const svcCard = (kind: string, title: string) => {
    const s = svcStatus(kind)
    return (
      <div key={kind} className="vf-card space-y-1">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">{title}</div>
        <span className={chipClass(s.tone)}>{s.chip}</span>
        {s.rows.map((r) => (
          <div key={r.k} className="vf-field">{r.k} <span className="font-mono">{r.v}</span></div>
        ))}
      </div>
    )
  }

  return (
    <div className="vf-page space-y-4">
      <PageHero
        title="Where things stand"
        purpose="This page only repeats what the server and this browser report right now, so you can see what already works before doing anything."
        chips={[
          {
            label: status === 'connected' ? 'a conversation is open'
              : status === 'connecting' ? 'conversation starting…'
              : status === 'closed' ? 'last conversation ended'
              : 'no conversation open',
            tone: status === 'connected' ? 'ok' : status === 'connecting' ? 'warn' : status === 'closed' ? 'err' : 'idle',
          },
          {
            label: micState === 'live' ? 'microphone listening'
              : micState === 'requesting' || micState === 'connecting' ? 'microphone starting…'
              : micState === 'error' ? 'microphone not working'
              : 'microphone off',
            tone: micState === 'live' ? 'ok' : micState === 'requesting' || micState === 'connecting' ? 'warn' : micState === 'error' ? 'err' : 'idle',
          },
        ]}
        readWhen="States are read from the live server every 5 seconds and from the session open in this browser; nothing here is guessed."
      />

      <div className="vf-card space-y-2">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Do next</div>
        <NavLink to="/voice" className="vf-btn-hi" title="Talk to the assistant">Start a conversation</NavLink>
        <NavLink to="/setup" className="text-sm text-[var(--vf-ink-dim)] hover:text-[var(--vf-ink)]">
          Set it up from the beginning
        </NavLink>
        {err && (
          <div className="vf-warnbox">
            the live read failed: {err} — the words below are what was last read, and may be out of date.
          </div>
        )}
      </div>

      {locked && (
        <div className="vf-warnbox space-y-2">
          <div className="text-sm text-[var(--vf-ink)]">This deployment is locked — an admin token is required</div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            This server wants a bearer token on every admin call. If you set one, that is the value of
            LF_ADMIN_TOKEN (for the audio box, the line inside <code>.env.audio</code>). If you never set one, the
            server made one up on its first run and saved it in its data folder — read it with
            <code>python -m app.admin_token --show</code> (inside a container, run that same command in the
            container). Either way, paste it
            here: it is remembered in this browser only and sent as a Bearer header on API calls — never stored
            on the server.
            {tokLen > 0 && <span> A token ({tokLen} characters) is already remembered here — if it is wrong, clear it first, then paste the plain one.</span>}
          </p>
          <input value="" onChange={(e) => saveToken(e.target.value)}
            className="w-full p-1 rounded bg-[var(--vf-panel)] border border-[var(--vf-line)] text-sm"
            placeholder="paste the plain admin token here"
            aria-label="the admin token" />
          {tokLen > 0 && (
            <button onClick={clearToken} className="vf-btn-danger">
              Clear the remembered token ({tokLen} characters)
            </button>
          )}
        </div>
      )}

      {card('svc', 'The three services', () => (
        <div className="vf-grid">
          {svcCard('stt', 'Speech recognition')}
          {svcCard('llm', 'Language model')}
          {svcCard('tts', 'Spoken voice')}
        </div>
      ))}

      {card('live', 'This conversation right now', () => (
        <>
          <span className={chipClass(status === 'connected' && micState === 'live' ? 'ok'
            : status === 'connected' && micState === 'error' ? 'err'
            : status === 'connected' || status === 'connecting' ? 'warn' : 'idle')}>
            {status === 'connected' && micState === 'live' ? 'listening — talk now'
              : status === 'connected' && micState === 'off' ? 'connected — microphone off (typed turns still work)'
              : status === 'connected' && micState === 'error' ? 'microphone problem — see the Talk page'
              : status === 'connecting' ? 'connecting…'
              : 'no conversation open — the Talk page starts one'}
          </span>
          {speaking && <span className={chipClass('ok')}>the assistant is speaking</span>}
          {sessionId && <div className="vf-field">session id <span className="font-mono">{sessionId}</span></div>}
        </>
      ))}

      {card('rec', 'Recordings on disk', () => (
        rec == null
          ? <span className="text-xs text-[var(--vf-ink-dim)]">not read yet</span>
          : (
            <div className="vf-kv">
              <div>
                sessions with files: <span className="font-mono">{rec.recordings.length}{rec.recordings.length === 1 ? '' : 's'}</span>
              </div>
              <div>
                total on disk: <span className="font-mono">{(rec.total_bytes / 1024).toFixed(0)} KiB</span>
              </div>
              <div>
                retention: <span className="font-mono">{rec.retention.max_sessions > 0 ? `newest ${rec.retention.max_sessions} sessions` : 'off — nothing swept'}</span>
              </div>
              {rec.recordings.slice(0, 3).map((r) => (
                <div key={r.session_id} className="font-mono">
                  {r.session_id} · {(r.bytes / 1024).toFixed(0)} KiB{r.active ? ' · recording right now' : ''}
                </div>
              ))}
            </div>
          )
      ))}

      {card('facts', 'What this machine is doing', () => (
        sys == null
          ? <span className="text-xs text-[var(--vf-ink-dim)]">not read yet</span>
          : (
            <div className="vf-kv">
              <div>
                speech-to-text: <span className="font-mono">{sys.stt ? `${sys.stt.engine} (${sys.stt.mode})` : 'none — conversations stay text-only'}</span>
              </div>
              <div>
                spoken replies: <span className="font-mono">{sys.tts ? sys.tts.engine : 'off — replies stay on screen'}</span>
              </div>
              <div>
                model default: <span className="font-mono">{sys.llm_default_model || 'not set — provider list order decides (a guess, say so in Setup)'}</span>
              </div>
              <div>
                abandoned sessions: <span className="font-mono">{sys.session_reaper.on ? `close within ${sys.session_reaper.ttl_s}s` : 'stay open'}</span>
              </div>
            </div>
          )
      ))}

      <p className="text-xs text-[var(--vf-ink-dim)]">
        Everything above is read from the live server every 5 seconds — the simple default is all cards on.
        Hiding a card is remembered in this browser only;{' '}
        <button onClick={showAll} className="vf-btn">show every card again</button>
      </p>
    </div>
  )
}
