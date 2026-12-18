import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import { useSession } from '../lib/session'
import PageHero from '../components/PageHero'

type Sess = {
  session_id: string
  profile_id: string
  status: string
  live: boolean
  created_at: string
  updated_at: string
  recordings: string[]
}

type Ev = { v: number; type: string; turn_id?: string; ts: string; payload: Record<string, any> }

const RECORDING_LABEL: Record<string, string> = {
  'mic.wav': 'your microphone',
  'assistant.wav': 'the assistant',
}

function fmt(ts: string): string {
  try {
    const d = new Date(ts)
    return `${d.toLocaleDateString()} ${d.toLocaleTimeString()}`
  } catch {
    return ts
  }
}

function download(name: string, obj: unknown) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export default function ConversationsPage() {
  const sess = useSession()
  const { events } = sess
  const [sessions, setSessions] = useState<Sess[]>([])
  const [profiles, setProfiles] = useState<{ id: string; name: string }[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [opened, setOpened] = useState<string | null>(null)
  const [urls, setUrls] = useState<Record<string, string>>({}) // "<sid>/<name>" -> object URL
  const [query, setQuery] = useState('')
  const [profSel, setProfSel] = useState('all')

  useEffect(() => {
    const load = async () => {
      try {
        const d = await api.sessions.list()
        setSessions(d.sessions)
        const ps = await api.profiles.list()
        setProfiles(ps.map((p) => ({ id: p.id, name: p.name })))
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  // Transcript of the conversation open in THIS browser, rebuilt from live events.
  // The backend keeps audio + timing, never the words themselves (retention of words
  // is the maintainer's call), so word-search honestly covers this session only.
  const ev: Ev[] = events as Ev[]
  const turns: { role: string; ts: string; text: string }[] = []
  for (const e of ev) {
    if (e.type === 'user.transcript.final' || e.type === 'assistant.response.completed') {
      const txt = String(e.payload.text ?? '')
      if (txt) turns.push({ role: e.type.startsWith('user') ? 'you' : 'assistant', ts: e.ts, text: txt })
    }
  }
  const q = query.trim().toLowerCase()
  const matches = q ? turns.filter((t) => t.text.toLowerCase().includes(q)) : []
  const visible = sessions.filter((x) => {
    if (profSel !== 'all' && x.profile_id !== profSel) return false
    if (!q) return true
    return `${x.session_id} ${x.profile_id} ${fmt(x.updated_at)}`.toLowerCase().includes(q)
  })

  const open = useCallback((s: Sess) => {
    setOpened(s.session_id)
    setUrls({})
    for (const name of s.recordings) {
      api.recordingUrl(s.session_id, name)
        .then((u) => setUrls((m) => ({ ...m, [`${s.session_id}/${name}`]: u })))
        .catch(() => {})
    }
  }, [])

  return (
    <div className="vf-page space-y-4">
      <PageHero
        title="Conversations & recordings"
        purpose="Open a past conversation to hear its audio, read and search the words of the conversation open in this browser, and export them."
        chips={[
          { label: `sessions on file: ${sessions.length}`, tone: 'idle' },
          ...(opened ? [{ label: 'one conversation open', tone: 'ok' }] : []),
          ...(err ? [{ label: 'the list could not be read', tone: 'err' }] : []),
        ]}
        readWhen="The session list is re-read from the server every 5 seconds; audio and words are loaded only for the conversation you open."
      />
      {err && <div className="vf-warnbox">Backend answer failed: {err}</div>}

      <div className="vf-card space-y-2">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Find a conversation</div>
        <select
          aria-label="which assistant"
          value={profSel}
          onChange={(e) => setProfSel(e.target.value)}
          className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded-md p-1 w-full text-xs"
        >
          <option value="all">every assistant</option>
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>{p.name} ({p.id})</option>
          ))}
        </select>
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded-md p-1 w-full text-xs"
          aria-label="words to search for"
          placeholder={'search words in the open conversation + session dates/ids'}
        />
        {q && (
          <div className="text-xs text-[var(--vf-ink-dim)]">
            word matches in the conversation open in this browser: {matches.length}
            {matches.length === 0 && ' — none in the open conversation; older sessions keep audio and timing only'}
          </div>
        )}
      </div>

      {visible.length === 0 && <div className="text-xs text-[var(--vf-ink-dim)]">No sessions match what you are browsing for.</div>}

      {visible.map((s) => {
        const isActive = opened === s.session_id
        return (
          <div key={s.session_id} className="vf-card space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <button onClick={() => open(s)} className="vf-btn">
                {fmt(s.updated_at)} · {s.session_id}
              </button>
              <span className="text-xs font-mono text-[var(--vf-ink-dim)]">{s.profile_id}</span>
              {s.live
                ? <span className="vf-chip-ok">in a call right now</span>
                : <span className="vf-chip-idle">{s.status}</span>}
              {s.recordings.length > 0
                ? <span className="text-xs text-[var(--vf-ink-dim)]">{s.recordings.length} recording file{s.recordings.length === 1 ? '' : 's'}</span>
                : <span className="text-xs text-[var(--vf-ink-dim)]">no recording was kept</span>}
            </div>

            {isActive && s.recordings.length > 0 && (
              <div className="vf-stack">
                {s.recordings.map((name) => {
                  const u = urls[`${s.session_id}/${name}`]
                  return (
                    <div key={name} className="space-y-1">
                      <div className="text-xs text-[var(--vf-ink-dim)]">{RECORDING_LABEL[name] ?? name}</div>
                      {u
                        ? <audio controls src={u} className="w-full" />
                        : <div className="vf-warnbox text-xs">the file could not be loaded</div>}
                    </div>
                  )
                })}
                <div className="vf-warnbox text-xs">
                  Two separate tracks: your microphone and the assistant are never mixed together.
                </div>
              </div>
            )}

            {isActive && s.recordings.length === 0 && (
              <div className="vf-warnbox text-xs">
                Nothing was recorded for this session, so there is nothing to play.
              </div>
            )}
          </div>
        )
      })}

      <div className="vf-card space-y-2">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">The conversation open in this browser</div>
        {turns.length === 0 && (
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Nothing said in this conversation yet — the words appear as you speak and the assistant answers.
          </div>
        )}
        {/* newest turn first; the oldest of those shown sits at the bottom */}
        {turns.slice(-8).reverse().map((t, i) => (
          <div key={i} className="vf-quote text-xs">
            {fmt(t.ts)} · {t.role}: {t.text}
          </div>
        ))}
        {q && matches.length > 0 && (
          <div className="vf-stack space-y-1">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Matches for “{query}” — newest first</div>
            {matches.slice(-12).reverse().map((t, i) => (
              <div key={i} className="vf-quote text-xs">{fmt(t.ts)} · {t.role}: {t.text}</div>
            ))}
          </div>
        )}
        <button onClick={() => download(
          `locfinch-conversation-${new Date().toISOString().slice(0, 10)}.json`,
          { app: 'locfinch-conversation', turns, note: 'words open in this browser; audio lives in the session recording files' },
        )} disabled={turns.length === 0} className="vf-btn disabled:opacity-40">
          Save this conversation's words
        </button>
        <div className="vf-warnbox text-xs">
          The export covers the conversation currently open in this browser — the backend never stored
          the words of older conversations, only their audio (if you chose to record it) and timing.
        </div>
      </div>

      <div className="vf-card space-y-2">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Delete a session's recordings</div>
        {opened && (
          <button onClick={async () => {
            try {
              await api.webrtc.recordingDelete(opened)
              setErr(null)
            } catch (e) {
              setErr(String(e))
            }
          }} className="vf-btn-danger">
            Remove the files of {opened}
          </button>
        )}
        <div className="vf-warnbox text-xs">
          Removal is deliberate and only touches the audio files and the session record.
        </div>
      </div>
    </div>
  )
}
