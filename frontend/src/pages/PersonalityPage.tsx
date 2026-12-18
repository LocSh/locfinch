import { useCallback, useEffect, useState } from 'react'
import { NavLink } from 'react-router-dom'
import { api } from '../lib/api'

// The personality builder: friendly controls compile into a plain-English
// system prompt (shown in full before you save), and the advanced textarea
// edits exactly what gets stored. Nothing is magic: the saved text is what
// the assistant reads on every new turn.

type ProfileRow = { id: string; name: string; is_active: boolean }

const PERSONALITIES: Record<string, string> = {
  helpful: 'Helpful and friendly — get the point quickly, stay conversational',
  technical: 'Technical and precise — prefer exact terms, short definitions, no fluff',
  companion: 'Conversational companion — chat like a person, ask follow-ups when useful',
  controller: 'Home controller — issue clear commands for home devices when asked',
  informer: 'Information assistant — state facts plainly, admit when unsure',
}
const LENGTHS: Record<string, string> = {
  short: 'Keep answers short: one or two sentences unless asked for more.',
  medium: 'Keep answers medium: a short paragraph is usually right.',
  long: 'Give thorough answers when the question deserves detail.',
}
const FORMALITY: Record<string, string> = {
  casual: 'Speak casually, contractions fine.',
  neutral: 'Keep a neutral, natural register.',
  formal: 'Speak formally and professionally.',
}

function compile(name: string, personal: string, length: string, form: string, humor: boolean, proactive: boolean, extra: string): string {
  const parts = [
    `You are ${name || 'an assistant'} in a live voice conversation.`,
    PERSONALITIES[personal],
    LENGTHS[length],
    FORMALITY[form],
    humor ? 'A light touch of humor is welcome; never force it.' : 'Do not joke.',
    proactive
      ? 'When acting on the answer would clearly help, briefly offer to do it — never act without confirmation.'
      : 'Do not offer to take actions on your own; answer the question asked.',
  ]
  if (extra.trim()) parts.push(extra.trim())
  return parts.filter(Boolean).join(' ')
}

export default function PersonalityPage() {
  const [rows, setRows] = useState<ProfileRow[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [target, setTarget] = useState('')
  const [doc, setDoc] = useState<Record<string, any> | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const [name, setName] = useState('')
  const [personal, setPersonal] = useState('helpful')
  const [length, setLength] = useState('medium')
  const [form, setForm] = useState('neutral')
  const [humor, setHumor] = useState(false)
  const [proactive, setProactive] = useState(true)
  const [extra, setExtra] = useState('')
  const [raw, setRaw] = useState('')
  const [mode, setMode] = useState(localStorage.getItem('vf_personality_mode') ?? 'simple')

  useEffect(() => {
    const load = async () => {
      try {
        setRows(await api.profiles.list())
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  const loadTarget = useCallback(async (id: string) => {
    setTarget(id)
    try {
      setDoc(await api.profiles.get(id))
      setErr(null)
    } catch (e) {
      setErr(String(e))
      setDoc(null)
    }
  }, [])

  async function saveSimple() {
    if (!target) return
    setBusy('saving personality…')
    try {
      const base = doc ?? {}
      const d: Record<string, any> = { ...base }
      if (name) d.name = name
      d.system_prompt = compile(name || d.name || 'an assistant', personal, length, form, humor, proactive, extra)
      await api.profiles.update(target, d)
      localStorage.setItem('vf_personality_mode', 'simple')
      setMode('simple')
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function saveAdvanced() {
    if (!target || !raw.trim()) return
    setBusy('saving prompt…')
    try {
      const d: Record<string, any> = { ...(doc ?? {}) }
      d.system_prompt = raw
      await api.profiles.update(target, d)
      localStorage.setItem('vf_personality_mode', 'advanced')
      setMode('advanced')
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  const preview = compile(name || (doc?.name ?? 'an assistant'), personal, length, form, humor, proactive, extra)
  const activeName = rows.find((r) => r.is_active)?.name

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Assistant personality</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Friendly controls write the assistant's instructions for you — the full text is shown before
            you save, so nothing is hidden. Or write it yourself in the advanced box, which holds exactly
            what gets stored. Speaking style lives on the Speech &amp; Expressiveness page; provider and
            model choices live on the Assistants page.{' '}
            {rows.length
              ? <>Right now {rows.length} assistant(s) exist and the one speaking is{' '}
                  <span className="font-mono">{activeName ?? 'none marked active'}</span>, so you can rewrite
                  {doc ? <span className="font-mono">{doc.name}</span> : 'any of them'} now.</>
              : <>The backend listed no assistants yet — there is nothing here to change until one exists.</>}
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">last save or read failed</span>}
          {busy && <span className="vf-chip-idle">working: {busy}</span>}
          <span className={rows.length ? 'vf-chip-ok' : 'vf-chip-err'}>
            assistants read: {rows.length}
          </span>
          <span className={doc ? 'vf-chip-ok' : 'vf-chip-idle'}>
            assistant open: {doc?.name ?? 'none chosen'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {err && (
          <div className="vf-card">
            <div className="text-sm text-[var(--vf-err)]">{err}</div>
          </div>
        )}

        {/* choose the assistant — one action: pick it */}
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Which assistant</div>
          <select
            aria-label="which assistant"
            value={target}
            onChange={(e) => loadTarget(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
          >
            {rows.map((r) => (
              <option key={r.id} value={r.id}>{r.name}{r.is_active ? ' — active' : ''}</option>
            ))}
          </select>
          <div className="flex gap-2 flex-wrap">
            {doc && <span className={doc.is_active ? 'vf-chip-ok' : 'vf-chip-idle'}>{doc.is_active ? 'this one speaks now' : 'saved, not active'}</span>}
            <span className="vf-chip-idle">last saved from {mode === 'advanced' ? 'the advanced box' : 'the friendly controls'}</span>
          </div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            Want several assistants with different voices and behaviors? The Assistants page creates and
            duplicates them; this page gives each one its personality.
          </p>
          <NavLink to="/assistants" className="text-xs text-[var(--vf-ink-dim)] hover:text-[var(--vf-ink)]">Open Assistants →</NavLink>
        </div>

        {/* friendly controls — one action: save this personality */}
        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Write it with friendly controls</div>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--vf-ink-dim)]">Assistant name</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-48"
            />
          </label>
          {/* The three dropdowns size themselves to their longest option, and the
              personality one is a whole sentence: at a phone width that pushed the
              document to 557 px inside a 390 px window. min-w-0 lets a flex item
              shrink below its content, and max-sm:w-full makes it the row on a
              narrow screen. Nothing changes at desktop widths. */}
          <label className="flex flex-wrap items-center gap-1 text-sm">
            <span className="text-[var(--vf-ink-dim)]">Personality</span>
            <select
              value={personal}
              onChange={(e) => setPersonal(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs min-w-0 max-sm:w-full"
            >
              {Object.entries(PERSONALITIES).map(([k, v]) => (
                <option key={k} value={k}>{v}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-wrap items-center gap-1 text-sm">
            <span className="text-[var(--vf-ink-dim)]">Response length</span>
            <select
              value={length}
              onChange={(e) => setLength(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs min-w-0 max-sm:w-full"
            >
              {Object.keys(LENGTHS).map((k) => (
                <option key={k} value={k}>{k}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-wrap items-center gap-1 text-sm">
            <span className="text-[var(--vf-ink-dim)]">Formality</span>
            <select
              value={form}
              onChange={(e) => setForm(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs min-w-0 max-sm:w-full"
            >
              {Object.keys(FORMALITY).map((k) => (
                <option key={k} value={k}>{k}</option>
              ))}
            </select>
          </label>
          <div className="grid grid-cols-2 gap-x-4 text-sm">
            <label className="flex items-center gap-1">
              <input type="checkbox" checked={humor} onChange={(e) => setHumor(e.target.checked)} />
              Humor
            </label>
            <label className="flex items-center gap-1">
              <input type="checkbox" checked={proactive} onChange={(e) => setProactive(e.target.checked)} />
              Offer to act on suggestions
            </label>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--vf-ink-dim)]">Custom instructions (plain words)</span>
            <textarea
              rows={2}
              value={extra}
              onChange={(e) => setExtra(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
            />
          </label>
          <pre className="bg-zinc-950 border border-zinc-800 rounded-md p-2 text-xs text-[var(--vf-ink)] whitespace-pre-wrap">
            {preview}
          </pre>
          <button onClick={saveSimple} disabled={!target} className="vf-btn disabled:opacity-40">
            Save this personality
          </button>
        </div>

        {/* advanced: the exact stored text — one action: save as written */}
        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Write it yourself</div>
          <textarea
            aria-label="the prompt, exactly as it will be saved"
            rows={4}
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-full font-mono"
          />
          <button onClick={saveAdvanced} disabled={!target || !raw.trim()} className="vf-btn disabled:opacity-40">
            Save the prompt exactly as written
          </button>
          <div className="vf-warnbox">
            Whichever box you save last is what the assistant reads — both edit the same stored prompt.
          </div>
        </div>
      </div>
    </div>
  )
}
