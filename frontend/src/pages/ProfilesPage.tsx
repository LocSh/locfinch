import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import PageHero from '../components/PageHero'

type Profile = { id: string; name: string; version: number; is_active: boolean; doc: any }

function Editor({ p, onSaved, onCancel }: { p: Profile; onSaved: () => void; onCancel: () => void }) {
  const [doc, setDoc] = useState<any>(() => JSON.parse(JSON.stringify(p.doc)))
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const setSetting = (key: string, v: unknown) => {
    const s = { ...(doc.llm.settings ?? {}) }
    if (v === null || v === '') delete s[key]; else s[key] = v
    setDoc({ ...doc, llm: { ...doc.llm, settings: s } })
  }
  const numSetting = (label: string, key: string, min: number, max: number, step: number, title: string) => (
    <label key={key} className="flex flex-col gap-1 text-xs text-[var(--vf-ink-dim)]" title={title}>
      <span>{label}</span>
      <input type="number" min={min} max={max} step={step}
        defaultValue={doc.llm.settings?.[key] ?? ''} placeholder="(model default)"
        onBlur={(e) => {
          const t = e.target.value.trim()
          if (Number(doc.llm.settings?.[key]) !== (t === '' ? NaN : Math.min(max, Math.max(min, Number(t)))))
            setSetting(key, t === '' ? null : Math.min(max, Math.max(min, Number(t))))
        }}
        className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-28" />
    </label>
  )
  const think = doc.llm.settings?.think === true ? 'on' : doc.llm.settings?.think === false ? 'off' : 'default'

  const setVadO = (key: string, v: number | null) => {
    const s = { ...(doc.vad ?? {}) }
    if (v === null) delete s[key]; else s[key] = v
    setDoc({ ...doc, vad: s })
  }
  const vadO = (label: string, key: string, min: number, max: number, step: number, title: string) => (
    <label key={key} className="flex flex-col gap-1 text-xs text-[var(--vf-ink-dim)]" title={title}>
      <span>{label}</span>
      <input type="number" min={min} max={max} step={step}
        defaultValue={doc.vad?.[key] ?? ''} placeholder="(global)"
        onBlur={(e) => {
          const t = e.target.value.trim()
          setVadO(key, t === '' ? null : Math.min(max, Math.max(min, Number(t))))
        }}
        className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-24" />
    </label>
  )

  return (
    <div className="mt-3 pt-3 border-t border-[var(--vf-line)] vf-grid">
      <label className="flex flex-col gap-1 text-xs text-[var(--vf-ink-dim)]">
        <span>System prompt (sent on every new turn)</span>
        <textarea rows={4} value={doc.system_prompt ?? ''}
          onChange={(e) => setDoc({ ...doc, system_prompt: e.target.value })}
          className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1.5 text-xs font-mono resize-y" />
      </label>
      <div className="flex flex-wrap items-end gap-3">
        {numSetting('temperature', 'temperature', 0, 2, 0.05, 'Lower = more deterministic. Applies to new turns.')}
        {numSetting('top_p', 'top_p', 0, 1, 0.05, 'Nucleus sampling. Applies to new turns.')}
        {numSetting('top_k', 'top_k', 0, 500, 1, 'Token pool size. Applies to new turns.')}
        {numSetting('repeat_penalty', 'repeat_penalty', 0, 3, 0.05, 'Repetition penalty. Applies to new turns.')}
        {numSetting('num_predict', 'num_predict', -1, 32768, 1, 'Max tokens per reply (-1 = unlimited). Applies to new turns.')}
        {numSetting('seed', 'seed', -1, 2147483647, 1, '-1 = random each turn. Applies to new turns.')}
        <label className="flex flex-col gap-1 text-xs text-[var(--vf-ink-dim)]" title="Only models that support thinking honor this; 'model default' leaves the flag unset.">
          <span>thinking</span>
          <select value={think}
            onChange={(e) => setSetting('think', e.target.value === 'default' ? null : e.target.value === 'on')}
            className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs">
            <option value="default">model default</option>
            <option value="on">force on</option>
            <option value="off">force off</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-[var(--vf-ink-dim)]" title="Conversation memory depth per turn (1–200 exchanges).">
          <span>history turns</span>
          <input type="number" min={1} max={200} step={1}
            defaultValue={doc.history?.max_turns ?? 20}
            onBlur={(e) => {
              const v = Math.min(200, Math.max(1, Number(e.target.value) || 20))
              if (v !== (doc.history?.max_turns ?? 20)) setDoc({ ...doc, history: { ...(doc.history ?? {}), max_turns: v } })
            }}
            className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-20" />
        </label>
      </div>
      <div className="flex flex-wrap items-end gap-3" title="Blank = use the global VAD setting (Diagnostics page). Overrides snapshot when a session starts; never applied to running sessions.">
        <span className="text-xs text-[var(--vf-ink-dim)] self-center">voice-activity overrides<br />(blank = the shared setting)</span>
        {vadO('start thr', 'start_threshold', 0.05, 0.95, 0.05, 'Speech-start probability (global default 0.5).')}
        {vadO('end thr', 'end_threshold', 0.05, 0.95, 0.05, 'Speech-end probability; must stay below start thr (global default 0.35).')}
        {vadO('silence ms', 'min_silence_ms', 100, 3000, 50, 'Silence that closes an utterance, in ms (global default 500).')}
        {vadO('max speech s', 'max_speech_s', 5, 120, 1, 'Force-close an utterance after this many seconds (global default 30).')}
        {vadO('pad ms', 'pad_ms', 0, 500, 10, 'Extra audio kept around each utterance for STT, in ms (global default 100).')}
      </div>
      <div className="flex flex-wrap items-center gap-3" title="Per-profile Home Assistant action allowlist. Blank = the assistant may act on any entity in the globally allowlisted domains. Entries: exact entity_id (light.desk), a domain (light), or a domain.* glob (switch.*). Narrows — never widens — the global domain allowlist, and snapshots when a session starts. Reading states stays unrestricted; only actions are limited.">
        <span className="text-xs text-[var(--vf-ink-dim)]">Home Assistant entities it may act on<br />(comma-separated, blank = all)</span>
        <input type="text" className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-72 font-mono"
          aria-label="the Home Assistant entities this assistant may act on"
          placeholder="light.desk, switch.*"
          defaultValue={(doc.home_assistant?.allowed_entities ?? []).join(', ')}
          onBlur={(e) => {
            const list = e.target.value.split(',').map((s) => s.trim()).filter(Boolean)
            const cur = doc.home_assistant?.allowed_entities ?? []
            if (list.join(',') !== cur.join(',')) {
              setDoc({ ...doc, home_assistant: { ...(doc.home_assistant ?? {}), allowed_entities: list } })
            }
          }} />
      </div>
      <div className="flex flex-wrap items-center gap-3" title="Per-profile Home Assistant confirm list. The assistant may still act on these entities, but ONLY after you approve the specific action on the Voice page — the call is parked, never run silently. Same syntax as the allowlist (entity_id, domain, or domain.* glob). Snapshots when a session starts. Approval still respects the full allowlist.">
        <span className="text-xs text-[var(--vf-ink-dim)]">Home Assistant actions needing your approval<br />(comma-separated, blank = none)</span>
        <input type="text" className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-72 font-mono"
          aria-label="the Home Assistant actions that need your approval"
          placeholder="lock.front, climate.*"
          defaultValue={(doc.home_assistant?.confirm_entities ?? []).join(', ')}
          onBlur={(e) => {
            const list = e.target.value.split(',').map((s) => s.trim()).filter(Boolean)
            const cur = doc.home_assistant?.confirm_entities ?? []
            if (list.join(',') !== cur.join(',')) {
              setDoc({ ...doc, home_assistant: { ...(doc.home_assistant ?? {}), confirm_entities: list } })
            }
          }} />
      </div>
      {err && <div className="vf-warnbox">{err}</div>}
      <div className="flex flex-wrap items-center gap-2">
        <button disabled={busy}
          onClick={async () => {
            setErr(null); setBusy(true)
            try { await api.profiles.update(p.id, doc); onSaved() }
            catch (e) { setErr(String(e)) } finally { setBusy(false) }
          }}
          className="vf-btn-hi disabled:opacity-40">
          {busy ? 'Saving…' : 'Save these changes'}
        </button>
        <button onClick={onCancel} className="vf-btn">Give up on this edit</button>
        <div className="vf-warnbox text-xs">
          Generation settings apply to turns that start after saving; blank = the model's own default.
          Knobs a provider does not know about are not settable here.
        </div>
      </div>
    </div>
  )
}

export default function ProfilesPage() {
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [providers, setProviders] = useState<string[]>([])
  const [models, setModels] = useState<Record<string, string[]>>({})
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = () => api.profiles.list().then(setProfiles).catch((e) => setError(String(e)))
  useEffect(() => {
    refresh()
    api.providers.list().then(async (d) => {
      const ids = d.llm.map((p) => p.id)
      setProviders(ids)
      const m: Record<string, string[]> = {}
      for (const id of ids) {
        try { m[id] = (await api.providers.models(id)).models.map((x) => x.id) } catch { m[id] = [] }
      }
      setModels(m)
    }).catch(() => {})
  }, [])

  async function act(fn: () => Promise<unknown>) {
    setError(null)
    try { await fn(); await refresh() } catch (e) { setError(String(e)) }
  }

  // Two-step delete: never wipe session history without an explicit second confirm.
  async function removeProfile(p: Profile) {
    setError(null)
    if (!window.confirm(`Delete profile “${p.doc?.name ?? p.id}”?`)) return
    try {
      await api.profiles.remove(p.id)
    } catch (e) {
      const msg = String(e)
      const m = msg.match(/409.*?(\d+) session\(s\) in history/)
      if (!m) { setError(msg); return }
      if (!window.confirm(
        `This profile has ${m[1]} session(s) in history.\nThe backend refuses to delete a profile silently because that would also destroy its conversation history.\n\nDelete the profile AND its ${m[1]} session(s)? This cannot be undone.`,
      )) return
      try { await api.profiles.remove(p.id, true) } catch (e2) { setError(String(e2)); return }
    }
    await refresh()
  }

  const setLlm = (p: Profile, provider: string, model: string) =>
    act(() => api.profiles.update(p.id, { ...p.doc, llm: { ...p.doc.llm, provider, model: model || null } }))

  const setInterruption = (p: Profile, mode: string, smartMs: number) =>
    act(() => api.profiles.update(p.id, {
      ...p.doc,
      interruption: { mode, smart_speech_ms: smartMs },
    }))

  const active = profiles.find((p) => p.is_active)

  return (
    <div className="vf-page space-y-4">
      <PageHero
        title="Choose an assistant"
        purpose="Each card is one assistant you can talk to. Pick which one is in use, give it its own words and behaviour, or start a new one."
        chips={error
          ? [{ label: 'the list could not be read', tone: 'err' }]
          : [
            { label: `assistants: ${profiles.length}`, tone: 'idle' },
            ...(active ? [{ label: `in use: ${active.name}`, tone: 'ok' }] : [{ label: 'none in use', tone: 'warn' }]),
          ]
        }
        readWhen="The list is read from the server when you open this page; it refreshes after every change you make here."
      />
      {error && <div className="vf-warnbox">{error}</div>}

      <div className="flex items-center justify-between gap-3">
        <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">what you can do</span>
        <button onClick={() => act(() => api.profiles.create({ name: `Custom ${new Date().toLocaleTimeString()}` }))}
          className="vf-btn-hi">
          Start a new assistant
        </button>
      </div>

      <div className="vf-stack">
        {profiles.map((p) => (
          <div key={p.id} className="vf-card space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex-1 space-y-1">
                <div className="text-sm font-semibold text-[var(--vf-ink)]">
                  {p.name}
                  {p.is_active && (
                    <span className="ml-2 vf-chip-ok">in use</span>
                  )}
                </div>
                <div className="text-xs font-mono text-[var(--vf-ink-dim)]">
                  {p.id} · v{p.version} · language model {p.doc.llm.provider}{p.doc.llm.model ? `:${p.doc.llm.model}` : ''} ·
                  speech-to-text {p.doc.stt.provider} · spoken voice {p.doc.tts.provider}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button onClick={() => setEditing(editing === p.id ? null : p.id)} className="vf-btn">
                  {editing === p.id ? 'Close the editor' : 'Change its settings'}
                </button>
                <button onClick={() => act(() => api.profiles.activate(p.id))} disabled={p.is_active}
                  className="vf-btn disabled:opacity-40">
                  Put it in use
                </button>
                <button onClick={() => act(() => api.profiles.duplicate(p.id))} className="vf-btn">
                  Copy it
                </button>
                <button onClick={() => removeProfile(p)} className="vf-btn-danger">Delete it</button>
              </div>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <span className="text-xs text-[var(--vf-ink-dim)]">language model:</span>
              <select
                aria-label="which language model provider this assistant uses"
                value={p.doc.llm.provider}
                onChange={(e) => setLlm(p, e.target.value, '')}
                className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs"
              >
                {providers.length && !providers.includes(p.doc.llm.provider) && (
                  <option value={p.doc.llm.provider}>{p.doc.llm.provider}</option>
                )}
                {providers.map((id) => <option key={id} value={id}>{id}</option>)}
              </select>
              <input
                aria-label="the model name"
                list={`models-${p.id}`}
                defaultValue={p.doc.llm.model ?? ''}
                placeholder="(provider default model)"
                key={`${p.id}-${p.version}`}
                onBlur={(e) => e.target.value !== (p.doc.llm.model ?? '') && setLlm(p, p.doc.llm.provider, e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
                className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-56"
              />
              <datalist id={`models-${p.id}`}>
                {(models[p.doc.llm.provider] ?? []).map((m) => <option key={m} value={m} />)}
              </datalist>
              <span className="text-xs text-[var(--vf-ink-dim)] ml-2">Interrupting the assistant:</span>
              <select
                aria-label="when your speech may interrupt the assistant"
                key={`int-${p.id}-${p.version}`}
                value={p.doc.interruption?.mode ?? 'smart'}
                onChange={(e) => setInterruption(p, e.target.value, p.doc.interruption?.smart_speech_ms ?? 400)}
                className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs"
                title="When your speech interrupts the assistant mid-reply (applies to new sessions)"
              >
                <option value="disabled">never interrupt</option>
                <option value="smart">sustained speech only</option>
                <option value="aggressive">as soon as you speak</option>
              </select>
              {(p.doc.interruption?.mode ?? 'smart') === 'smart' && (
                <input
                  aria-label="how long you must speak before it interrupts"
                  key={`intms-${p.id}-${p.version}`}
                  type="number" min={0} max={3000} step={50}
                  defaultValue={p.doc.interruption?.smart_speech_ms ?? 400}
                  title="Sustained speech (ms) required before interrupting"
                  onBlur={(e) => {
                    const v = Math.min(3000, Math.max(0, Number(e.target.value) || 0))
                    if (v !== (p.doc.interruption?.smart_speech_ms ?? 400)) setInterruption(p, 'smart', v)
                  }}
                  onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
                  className="bg-[var(--vf-panel)] border border-[var(--vf-line)] rounded px-2 py-1 text-xs w-20"
                />
              )}
            </div>
            {editing === p.id && (
              <Editor p={p} onSaved={() => { setEditing(null); refresh() }} onCancel={() => setEditing(null)} />
            )}
          </div>
        ))}
      </div>

      <div className="vf-warnbox">
        <p className="text-xs text-[var(--vf-ink-dim)]">
          What works live on this page: creating, copying, putting in use and deleting an assistant
          (a delete that would also drop conversation history asks you twice, because the backend refuses
          the silent version). Per-assistant interrupting behaviour, per-assistant voice-activity numbers
          (blank means the shared numbers on the “Is everything working?” page) and the per-assistant
          Home Assistant lists — what it may act on and which actions need your approval — are all read
          once when a session starts, so they affect conversations that begin after you change them, never
          one already open. The settings panel applies to turns that begin after you save.
        </p>
      </div>
    </div>
  )
}
