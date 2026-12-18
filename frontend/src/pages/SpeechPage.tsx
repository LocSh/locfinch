import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { SpeechStatus } from '../lib/api'

const PRESETS: Array<[key: string, label: string, blurb: string]> = [
  ['natural', 'Natural', 'spoken cadence; occasional fillers; rare one-off vocalizations'],
  ['expressive', 'Expressive', 'laughs, sighs, emotion and delivery direction where the moment fits'],
  ['professional', 'Professional', 'clean read — no fillers, no vocalizations, no direction markers'],
  ['custom', 'Custom', 'your own mix (JSON flags below)'],
]

function familyBadge(native: boolean, approx: boolean): [label: string, tone: string] {
  if (native) return ['Native support', 'text-[var(--vf-ok)]']
  if (approx) return ['Approximation available', 'text-[var(--vf-warn)]']
  return ['Not supported', 'text-[var(--vf-ink-dim)]']
}

function FamilyRows(rep: {
  expressive_capable: boolean
  expressive_tags: Record<string, string>
  vocalization: { native: string[]; approximation: string[]; none: string[]; note: string }
  fillers: { native: boolean; approximation: boolean; note: string }
  emotion: { native: boolean; approximation: boolean; note: string }
  delivery: { native: boolean; approximation: boolean; note: string }
  timing: { native: boolean; approximation: boolean; note: string }
}) {
  const fams: Array<[name: string, badge: [label: string, tone: string], desc: string]> = [
    ['vocalizations', familyBadge(rep.vocalization.native.length > 0, rep.vocalization.approximation.length > 0),
      `laughs, chuckles, sighs, gasps… — ${rep.vocalization.note}`],
    ['spoken fillers', familyBadge(rep.fillers.native, rep.fillers.approximation),
      '“hmm”, “well”, “you know” — ' + rep.fillers.note],
    ['emotion', familyBadge(rep.emotion.native, rep.emotion.approximation),
      'amused, concerned, reflective… — ' + rep.emotion.note],
    ['delivery', familyBadge(rep.delivery.native, rep.delivery.approximation),
      'whispered, soft, emphasized… — ' + rep.delivery.note],
    ['pauses & timing', familyBadge(rep.timing.native, rep.timing.approximation),
      'short / thoughtful / dramatic beats — ' + rep.timing.note],
  ]
  return (
    <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs">
      {fams.map(([name, [label, tone], desc]) => (
        <div key={name} className="flex items-center gap-2">
          <span className={tone}>{label}</span>
          <span className="text-[var(--vf-ink-dim)]">{name} — {desc}</span>
        </div>
      ))}
    </div>
  )
}

export default function SpeechPage() {
  const [sp, setSp] = useState<SpeechStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [patch, setPatch] = useState<{ style?: string; custom?: string } | null>(null)

  useEffect(() => {
    const load = async () => {
      try {
        setSp(await api.speech.get())
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  async function save() {
    if (!patch) return
    try {
      await api.speech.set(patch.style ?? 'natural', patch.custom ?? '')
      setPatch(null)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  const f = sp?.flags
  const current = sp ? PRESETS.find((p) => p[0] === sp.style) : null

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Speech &amp; Expressiveness</h1>
      <p className="text-sm text-zinc-400">
        How the assistant sounds: presets decide how much the language model steers the voice
        (laughing, sighing, pauses, wording-for-ear), and every engine below reports what it can
        actually do with that — nothing here is a button that does nothing.
      </p>
      {err && <p className="text-sm text-[var(--vf-err)]">{err}</p>}

      {sp && (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-3 space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Preset</div>
          <div className="text-sm text-zinc-300">
            Now in use: <span className="font-mono">{current ? current[1] : sp.style}</span>
            {current ? ` — ${current[2]}` : ''}
          </div>
          <select
            aria-label="the expressiveness preset"
            value={patch?.style ?? sp.style}
            onChange={(e) => setPatch((p) => ({ ...p ?? {}, style: e.target.value }))}
            className="bg-zinc-950 border border-zinc-700 rounded-md py-1"
          >
            {PRESETS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <label className="block flex items-center gap-2 text-xs">
            <span className="text-zinc-400">custom flags (JSON, only with Custom)</span>
            <input
              value={patch?.custom ?? sp.custom}
              onChange={(e) => setPatch((p) => ({ ...p ?? {}, custom: e.target.value }))}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 w-96 font-mono text-xs"
            />
          </label>
          <button onClick={save} disabled={!patch} className="px-3 py-1 rounded bg-zinc-700 hover:bg-zinc-600 disabled:opacity-40 text-xs">
            Save speech preset
          </button>
          {f && (
            <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs">
              <div>vocalizations: <span className="font-mono">{f.vocal}</span></div>
              <div>spoken fillers: <span className="font-mono">{f.fillers ? 'on' : 'off'}</span></div>
              <div>emotion direction: <span className="font-mono">{f.emotion ? 'on' : 'off'}</span></div>
              <div>delivery direction: <span className="font-mono">{f.delivery ? 'on' : 'off'}</span></div>
              <div>pauses: <span className="font-mono">{f.pause}</span></div>
            </div>
          )}
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Saving applies to turns that start after the save. The instruction block the model
            actually receives for the current preset:
          </div>
          {sp && (
            <pre className="bg-zinc-950 border border-zinc-800 rounded-md p-2 font-mono text-xs text-zinc-400 whitespace-pre-wrap">
              {sp.style_prompt_preview}
            </pre>
          )}
        </div>
      )}

      {sp && sp.engines.map((e) => (
        <div key={e.id} className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-3 space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
            Engine · {e.name} {e.selected ? '(default)' : ''}
          </div>
          {e.buildable === false ? (
            <div className="text-sm text-[var(--vf-err)]">{e.error ?? 'cannot build'}</div>
          ) : e.report && (
            <>
              <div className="text-xs text-zinc-400">
                {e.report.expressive_capable
                  ? 'Speaks expressive direction natively (its own tags).'
                  : 'No native expressive markup — the engine renders honest approximations instead.'}
                {' '}Capabilities it advertises: {e.capabilities?.join(', ') || 'none listed'}.
              </div>
              {FamilyRows(e.report)}
              {e.report.vocalization.native.length > 0 && (
                <div className="font-mono text-xs text-zinc-400">
                  native tags: {JSON.stringify(e.report.expressive_tags)}
                </div>
              )}
            </>
          )}
          {e.last_test && (
            <div className="text-xs text-[var(--vf-ink-dim)]">
              last test on this configuration: {e.last_test.ok ? 'ok' : 'failed'} · {e.last_test.detail}
            </div>
          )}
        </div>
      ))}

      <p className="text-xs text-[var(--vf-ink-dim)]">
        Approximation means exactly what it says: a laugh may become spoken words, a pause a beat
        of real silence, a whisper softer and slower — never a hidden pre-recorded clip, and never
        a label claiming acoustic emotion the engine cannot produce.
      </p>
    </div>
  )
}
