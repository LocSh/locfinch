import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { sameVoiceName, voiceChoice } from '../lib/voices'
import { type InstallFile, type InstallJob, type InstallPlan, confirmCard, jobCard, MODE_LINE } from '../components/InstallPanels'


type Cfg = {
  id: string
  kind: 'stt' | 'llm' | 'tts'
  name: string
  provider_type: string
  label: string
  local: boolean
  fields: Record<string, string | number>
  has_credentials: boolean
  selected: boolean
  last_test?: { ok: boolean; detail: string; latency_ms: number | null; at: string } | null
}
type Spec = Record<string, Record<string, { label: string; local: boolean; required: string[]; optional: string[] }>>

const CATS = [
  { key: 'stt', title: 'Speech-to-Text' },
  { key: 'llm', title: 'Language Models' },
  { key: 'tts', title: 'Text-to-Speech' },
]
const FIELD_LABEL: Record<string, string> = {
  endpoint: 'Endpoint',
  model: 'Model',
  voice: 'Voice',
  voice_dir: 'Voice folder',
  language: 'Language',
  speed: 'Speed',
  compute_type: 'Compute type',
  tools: 'Tool calling',
  // faster-whisper guard dials (ADR-038); blank keeps the shipped default.
  // The ranges are the validator bounds, so the card never stores a value
  // that silently turns the hallucination guard off.
  vad_filter: 'Voice-activity filter (true / false)',
  no_speech_threshold: 'Drop non-speech above this (0 to 1, default 0.6)',
  log_prob_threshold: 'Drop unsure decodes below this (-1 to 0, default -0.6)',
  beam_size: 'Decoding beams (1 to 10, default 2)',
  min_segment_duration_s: 'Ignore clips shorter than this many seconds (0.05 to 5, default 0.3)',
  cpu_threads: 'Decode CPU threads (1 to 32; blank uses all cores)',
  // goldfinch render dials (ADR-042): the wording is what flockspeech's own
  // docstrings say, and the ranges are the validator bounds, so the card never
  // stores a value the engine cannot act on. Blank keeps the engine default.
  steps: 'Generation steps (engine default 8; 4 is faster, a little rougher)',
  seed: 'Sample seed (same number replays the same voice variation)',
  pause: 'Silence after each sentence, seconds (0 to 1, engine default 0.25)',
}

function Badge({ text, tone }: { text: string; tone?: 'ok' | 'warn' | 'bad' }) {
  const cls = tone === 'ok' ? 'vf-chip-ok'
    : tone === 'warn' ? 'vf-chip-warn'
    : tone === 'bad' ? 'vf-chip-err'
    : 'vf-chip-idle'
  return <span className={cls}>{text}</span>
}

// --- Network scan contract (GET /providers/discover) — statuses come from the server ---
type ToolPanel = {
  pip: string | null
  docker: string | null
  compose: string | null
  upstream: { label: string; url: string }[]
  note: string | null
}
type Row = {
  id: string
  kind: string
  detected: boolean
  detail: string
  how: string
  latency_ms: number | null
  port: number | null
  ports: number[] | null
  base_url: string | null
  label: string | null
  models: string[] | null
  voices: string[] | null
  default_voice: string | null
  get_tool: ToolPanel | null
}
type ScanInfo = { scanned_at: string; timeout_s: number; detected: number; total: number }
type VoicePreset = { id: string; speaker: string; language: string; quality?: string; expressive: boolean; desc: string }

// A voice name and where it came from, for the dropdowns beside a voice field
// (ADR-064): what the setup answers when asked, then what its project documents.
type VoiceName = { id: string; note: string }

// An empty voice list is a real answer, and it keeps its reason on screen: the
// engine named nothing of its own, so every name still showing comes from its
// documentation and is labelled as that, never as an engine that has it (ADR-064).
const NO_VOICE_NAMES =
  'the engine answered with no voice names of its own — what the list shows is its documentation, not its answer'

// What the verified preset tables document as voices for one provider type —
// weights already on this machine, weights the tool can go and get, and the ids
// its own documentation names. The page writes none of them itself.
const documentedVoices = (ptype: string, tts: {
  kokoro: VoicePreset[]
  piper: { present: { id: string }[]; upstream: VoicePreset[]; voice_dir?: string }
  goldfinch: VoicePreset[]
} | undefined): VoiceName[] => {
  const group = tts ? (tts as unknown as Record<string, unknown>)[ptype] : undefined
  if (!group) return []
  if (Array.isArray(group)) {
    return (group as VoicePreset[]).map((v) => ({
      id: v.id,
      note: [v.language, v.desc].filter(Boolean).join(' — ') || 'this tool documents it',
    }))
  }
  const g = group as { present?: { id: string }[]; upstream?: VoicePreset[]; voice_dir?: string }
  return [
    ...(g.present ?? []).map((v) => ({ id: v.id, note: 'a weight already on this machine' })),
    ...(g.upstream ?? []).map((v) => ({ id: v.id, note: v.language ? `a weight this tool can download — ${v.language}` : 'a weight this tool can download' })),
  ]
}

// The dropdown for one field of a TTS form: the engine's own answer first, the
// documented names after it, each id once. An empty first option is the honest
// "no name set", which is what the engine was built with.
const voiceField = (live: VoiceName[], ptype: string, tts: Parameters<typeof documentedVoices>[1]): VoiceName[] => {
  const merged: VoiceName[] = []
  for (const o of [...live, ...documentedVoices(ptype, tts)]) {
    if (!merged.some((m) => m.id === o.id)) merged.push(o)
  }
  return merged
}

// Piper is the one tool here that fetches a weight itself, so a name it does not
// have yet is not a broken setup — it is a first-run wait. The folder Piper reads
// comes from the server's own payload, never from a path written into this bundle,
// and a form that typed its own folder means that folder instead (ADR-065).
const weightHint = (
  ptype: string,
  typed: string,
  tts: Parameters<typeof documentedVoices>[1],
  typedDir: string,
): string => {
  if (ptype !== 'piper' || !tts?.piper) return ''
  const name = (typed ?? '').trim()
  if (!name) return ''
  const g = tts.piper
  if (g.present.some((v) => sameVoiceName(v.id, name))) return ''
  if (!g.upstream.some((v) => sameVoiceName(v.id, name))) return ''
  const dir = (typedDir ?? '').trim() || g.voice_dir
  return `"${name}" is a weight this machine does not have yet: Piper goes and gets it itself the first time it has `
    + `something to say, and that first reply waits for it`
    + (dir ? `, into ${dir}` : ' — the folder it reads is the one this box was started with')
}

// One-click install panels (the plan types, the confirm card and the job card) live
// in components/InstallPanels.tsx - the same card the set-up wizard shows.


const ROW_LABEL: Record<string, string> = {
  ollama: 'Ollama language server',
  'kokoro-fastapi': 'Kokoro-FastAPI voice server',
  'whisper-asr-webservice': 'Whisper speech server',
  'piper-server': 'Piper voice server',
  'openai-compat-chat': 'OpenAI-compatible chat server',
  faster_whisper: 'faster-whisper runtime',
  piper_tts: 'piper-tts engine',
  flockspeech: 'flockspeech (Goldfinch / Junco)',
}

// A not-detected row ships its get-tool panel from the server; the UI only lays it out.
const toolPanel = (row: Row) => row.get_tool && (
  <div className="vf-card space-y-2">
    <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Get this tool</div>
    {row.get_tool.pip && <div className="font-mono text-xs text-[var(--vf-ok)] break-wrap">{row.get_tool.pip}</div>}
    {row.get_tool.docker && <div className="font-mono text-xs text-[var(--vf-ok)] break-wrap">{row.get_tool.docker}</div>}
    {row.get_tool.compose && <pre className="font-mono text-xs bg-zinc-950 rounded-md p-2 break-wrap">{row.get_tool.compose}</pre>}
    {row.get_tool.upstream.map((u) => (
      <a key={u.url} href={u.url} target="_blank" rel="noreferrer" className="block text-xs text-[var(--vf-accent)] underline hover:text-[var(--vf-ink)]">{u.label}</a>
    ))}
    {row.get_tool.note && <div className="text-xs text-zinc-400">{row.get_tool.note}</div>}
  </div>
)

const rowCard = (row: Row) => (
  <div key={row.id} className="vf-card space-y-1">
    <Badge text={ROW_LABEL[row.id] ?? row.id} />
    {row.detected ? (
      <>
        <Badge text="detected on this network" tone="ok" />
        <div className="text-xs text-zinc-300">
          {row.detail} — {row.how}
          {row.latency_ms != null ? ` · answered in ${row.latency_ms} ms` : ''}
          {row.port != null ? ` · port ${row.port}` : ''}
        </div>
        {row.models?.length ? <div className="text-xs text-zinc-400">models it answers with: {row.models.join(', ')}</div> : null}
        {row.voices?.length ? <div className="text-xs text-zinc-400">voices on offer: {row.voices.join(', ')}</div> : null}
      </>
    ) : (
      <>
        <Badge text={row.detail} tone="warn" />
        {toolPanel(row)}
      </>
    )}
  </div>
)

function testTone(t: Cfg['last_test']): 'ok' | 'warn' | undefined {
  if (!t) return undefined
  return t.ok ? 'ok' : 'warn'
}

export default function ProvidersPage() {
  const [spec, setSpec] = useState<Spec>({})
  const [cfgs, setCfgs] = useState<Record<string, Cfg[]>>({ stt: [], llm: [], tts: [] })
  const [err, setErr] = useState<string | null>(null)
  const [opened, setOpened] = useState<string | null>(null) // config id whose fields are being edited
  const [patch, setPatch] = useState<Record<string, string | number>>({})
  const [keyInput, setKeyInput] = useState('')
  const [revealed, setRevealed] = useState<string | null>(null)
  const [adding, setAdding] = useState<string | null>(null) // category being added to
  const [newType, setNewType] = useState('')
  const [newName, setNewName] = useState('')
  const [newFields, setNewFields] = useState<Record<string, string>>({})
  const [newKey, setNewKey] = useState('')
  const [testing, setTesting] = useState<Record<string, boolean>>({})
  const [pullName, setPullName] = useState('')
  const [pullConfirm, setPullConfirm] = useState(false)
  const [pulls, setPulls] = useState<Record<string, { status: string; completed: number; total: number; detail: string }>>({})
  const [models, setModels] = useState<{ id: string; size_bytes: number | null }[] | null>(null)
  const [modelsErr, setModelsErr] = useState<string | null>(null)

  // One-click install state (ADR-043): the plan list, the chosen option per
  // category, the confirm checkbox, and the running jobs the server reports.
  const [inst, setInst] = useState<InstallFile | null>(null)
  const [pick, setPick] = useState<Record<string, string>>({})
  const [confirmed, setConfirmed] = useState<Record<string, boolean>>({})
  const [jobs, setJobs] = useState<Record<string, InstallJob>>({})

  // Live network scan (GET /providers/discover) and verified voice presets
  // (GET /providers/presets): honest data from the server, never a UI-side table.
  const [net, setNet] = useState<{ scan: ScanInfo; rows: Row[] } | null>(null)
  const [netNote, setNetNote] = useState<string | null>(null)
  const [presets, setPresets] = useState<{
    tts: {
      kokoro: VoicePreset[]
      piper: { present: { id: string; path: string; present: boolean }[]; upstream: VoicePreset[]; voice_dir?: string }
      goldfinch: VoicePreset[]
    }
    sources: { label: string; url: string }[]
  } | null>(null)

  useEffect(() => {
    const load = async () => {
      try {
        const tok = localStorage.getItem('vf_admin_token')
        const hdrs: Record<string, string> = tok ? { Authorization: `Bearer ${tok}` } : {}
        const [s, l, disc, pres, inst0] = await Promise.all([
          api.providerCfg.spec(),
          api.providerCfg.list(),
          fetch('/api/v1/providers/discover', { headers: hdrs }).catch(() => null),
          fetch('/api/v1/providers/presets', { headers: hdrs }).catch(() => null),
          api.installs.plans().catch(() => null),
        ])
        setSpec(s)
        setCfgs(l)
        setNet(disc && disc.ok ? await disc.json() as { scan: ScanInfo; rows: Row[] } : null)
        setNetNote(disc && disc.ok ? null : 'network scan unavailable — nothing can be claimed as detected; saved setups below still work')
        setPresets(pres && pres.ok ? await pres.json() as typeof presets : null)
        setInst(inst0)
        setErr(null)
      } catch (e) {
        setErr(String(e))
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  const fieldsOf = (ptype: string, kind: string): string[] => {
    const s = spec[kind]?.[ptype]
    return s ? [...s.required, ...s.optional] : []
  }

  // The voices the opened TTS setup can name, asked of the engine it points at —
  // its own list, not a table this page keeps (ADR-064). A note is the engine's
  // words for "I do not enumerate voices" or for a listing that failed, and they
  // are shown as written.
  const [cardVoices, setCardVoices] = useState<VoiceName[]>([])
  const [voiceNote, setVoiceNote] = useState<string | null>(null)
  const [voiceBusy, setVoiceBusy] = useState(false)

  async function loadCardVoices(configId: string) {
    setVoiceBusy(true)
    try {
      const r = await api.speech.voices(configId)
      const rows = r.voices ?? []
      setCardVoices(rows.map((v) => ({ id: v.id, note: 'this setup answers it now' })))
      // An empty list is a real answer, so it keeps its reason on screen: the setup
      // named nothing of its own, and every name still showing is documentation.
      setVoiceNote(r.note || (rows.length ? null : NO_VOICE_NAMES))
    } catch (e) {
      setCardVoices([])
      setVoiceNote(`asking this setup which voices it has failed: ${String(e)}`)
    } finally {
      setVoiceBusy(false)
    }
  }

  // A setup that is not saved yet has no id to ask by, so the fields as typed go to
  // the server, which builds a throwaway adapter from them, asks it once and shuts
  // it down. Nothing is stored by the asking, and the key goes once to the address
  // it belongs to (POST /speech/voices, ADR-064).
  const [addVoices, setAddVoices] = useState<VoiceName[]>([])
  const [addNote, setAddNote] = useState<string | null>(null)
  const [addBusy, setAddBusy] = useState(false)

  async function askNewVoices() {
    if (!newType) return
    setAddBusy(true)
    try {
      const r = await api.speech.voicesProbe({
        provider_type: newType,
        endpoint: newFields.endpoint ?? '',
        model: newFields.model ?? '',
        voice_dir: newFields.voice_dir ?? '',
        api_key: newKey,
      })
      const rows = r.voices ?? []
      setAddVoices(rows.map((v) => ({ id: v.id, note: 'this service answers it now' })))
      setAddNote(r.note || (rows.length ? null : NO_VOICE_NAMES))
    } catch (e) {
      setAddVoices([])
      setAddNote(`asking this service which voices it has failed: ${String(e)}`)
    } finally {
      setAddBusy(false)
    }
  }

  // One ask when the new-voice form opens and when its tool changes. Typing an
  // address one character at a time must not fire a request per keystroke, so the
  // address field's blur handler and the button by the voice field do that instead.
  const askedNew = useRef<string>('')
  useEffect(() => {
    if (adding !== 'tts' || !newType) return
    const s = spec.tts?.[newType]
    if (!s || !s.required.concat(s.optional).includes('voice')) return
    if (askedNew.current === newType) return
    askedNew.current = newType
    askNewVoices()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [adding, newType, spec])

  const open = useCallback((cfg: Cfg) => {
    setOpened(cfg.id)
    setPatch({})
    setKeyInput('')
    setRevealed(null)
    setCardVoices([])
    setVoiceNote(null)
    if (cfg.kind === 'llm') loadModels(cfg.id)
    // A TTS card is asked on the spot, whatever its fields hold: an engine that
    // will not enumerate voices answers with words, and those words go on screen.
    if (cfg.kind === 'tts') loadCardVoices(cfg.id)
  }, [])

  async function saveFields() {
    if (!opened) return
    const kind = openedKind()
    try {
      await api.providerCfg.edit(kind, opened, patch)
      setPatch({})
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  function openedKind(): string {
    if (!opened) return 'stt'
    for (const k of ['stt', 'llm', 'tts']) if (cfgs[k].some((x) => x.id === opened)) return k
    return 'stt'
  }

  async function saveKey() {
    if (!opened || !keyInput) return
    const kind = openedKind()
    try {
      await api.providerCfg.setCredential(kind, opened, keyInput)
      setKeyInput('')
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function dropKey() {
    if (!opened) return
    try {
      await api.providerCfg.clearCredential(openedKind(), opened)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function reveal() {
    if (!opened) return
    try {
      const d = await api.providerCfg.revealCredential(openedKind(), opened)
      setRevealed(d.value)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function testOne(cfg: Cfg) {
    setTesting((t) => ({ ...t, [cfg.id]: true }))
    try {
      await api.providerCfg.test(cfg.kind, cfg.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setTesting((t) => {
        const n = { ...t }
        delete n[cfg.id]
        return n
      })
    }
  }

  async function select(cfg: Cfg) {
    try {
      await api.providerCfg.select(cfg.kind, cfg.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function duplicate(cfg: Cfg) {
    try {
      await api.providerCfg.duplicate(cfg.kind, cfg.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function remove(cfg: Cfg) {
    try {
      await api.providerCfg.remove(cfg.kind, cfg.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  useEffect(() => {
    const tick = setInterval(() => api.providers.pulls().then((d) => setPulls(d.pulls)).catch(() => {}), 2000)
    return () => clearInterval(tick)
  }, [])

  // Progress of a running install comes from the backend's job record only.
  useEffect(() => {
    const tick = setInterval(() => api.installs.jobs().then((d) => setJobs(d.jobs)).catch(() => {}), 2000)
    return () => clearInterval(tick)
  }, [])

  function pickedPlan(catKey: string): InstallPlan | null {
    const id = pick[catKey]
    if (!id || !inst) return null
    return inst.plans[catKey].find((p) => p.id === id) ?? null
  }

  async function startInstall(catKey: string) {
    const p = pickedPlan(catKey)
    if (!p || !confirmed[catKey]) return
    try {
      await api.installs.run(p.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  async function loadModels(id: string) {
    setModels(null)
    setModelsErr(null)
    try {
      const d = await api.providers.models(id)
      setModels(d.models.map((m) => ({ id: m.id, size_bytes: m.size_bytes })))
    } catch (e) {
      setModelsErr(String(e))
    }
  }

  async function pull() {
    if (!pullName || !pullConfirm || !opened) return
    setModelsErr(null)
    try {
      await api.providers.pull(pullName)
    } catch (e) {
      setModelsErr(String(e))
    }
  }

  async function addConfig() {
    if (!adding || !newType || !newName) return
    const body: Record<string, unknown> = { provider_type: newType, name: newName }
    for (const [k, v] of Object.entries(newFields)) if (v !== '') body[k] = v
    if (newKey) body.api_key = newKey
    try {
      await api.providerCfg.add(adding, body)
      setErr(null)
      setAdding(null)
      setNewType('')
      setNewName('')
      setNewFields({})
      setNewKey('')
    } catch (e) {
      setErr(String(e))
    }
  }

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero space-y-2">
        <h1 className="text-2xl font-semibold text-zinc-100">AI Providers</h1>
        <p className="text-sm text-zinc-400">
          Speech-to-text, language models and text-to-speech are configured here — not in the environment.
          Each category can hold several saved setups; one of them is the default the assistant uses. A
          credential stays on the server (encrypted at rest) and is never sent back to the browser except
          when you deliberately reveal it once.
        </p>
        {net ? <Badge text={`${net.scan.detected} of ${net.scan.total} services answered on this network`} tone="ok" />
          : <Badge text="network scan unavailable" tone="warn" />}
        {inst && <Badge text={inst.docker.ok ? 'docker daemon answered here — one-click installs are offered' : 'no docker daemon answered — only the in-box options can be installed'} tone={inst.docker.ok ? 'ok' : 'warn'} />}
      </div>
      {err && <p className="text-sm text-[var(--vf-err)]">{err}</p>}
      {netNote && <div className="vf-warnbox">{netNote}</div>}

      {net && (
        <div className="space-y-3">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
            Detected on this network — scanned {net.scan.scanned_at} ({net.scan.timeout_s}s per probe; read-only, nothing was changed)
          </div>
          <div className="vf-grid">
            {net.rows.map(rowCard)}
          </div>
        </div>
      )}

      {CATS.map((cat) => {
        const list = cfgs[cat.key]
        const def = list.find((c) => c.selected)
        const oneClick = inst ? inst.plans[cat.key] ?? [] : []
        const picked = pickedPlan(cat.key)
        return (
          // The per-category class is the left rule and wash that tells listening,
          // thinking and speaking apart at a glance; the heading above each one
          // names it in words, so the colour is a second signal, not the only one.
          <div key={cat.key} className={`vf-card vf-card-cat-${cat.key} space-y-3`}>
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">{cat.title}</div>
            <div className="text-sm text-zinc-300">
              Default: {def ? `${def.name} (${def.label})` : 'none configured in the app — whatever the environment set is used, if anything'}
            </div>

            {cat.key === 'tts' && presets && (
              <div className="vf-card space-y-2">
                <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Voice presets you can name (verified lists)</div>
                {presets.tts.kokoro.map((v) => (
                  <div key={v.id} className="vf-field">
                    <span className="font-mono">{v.id}</span>
                    <span className="text-zinc-400">{v.desc} · {v.language} · upstream grade {v.quality}</span>
                  </div>
                ))}
                {presets.tts.piper.present.map((p) => (
                  <div key={p.id} className="vf-field">
                    <span className="font-mono">{p.id}</span>
                    <span className="text-zinc-400">Piper weights found on disk in this box</span>
                  </div>
                ))}
                {presets.tts.piper.upstream.map((p) => (
                  <div key={p.id} className="vf-field">
                    <span className="font-mono">{p.id}</span>
                    <span className="text-zinc-400">{p.desc} · {p.language} — downloadable, not on disk yet</span>
                  </div>
                ))}
                {presets.tts.goldfinch.map((g) => (
                  <div key={g.id} className="vf-field">
                    <span className="font-mono">{g.id}</span>
                    <span className="text-zinc-400">{g.desc} · runs inside this box (no server)</span>
                    {g.expressive && <Badge text="expressive — native sound tags" tone="ok" />}
                  </div>
                ))}
                <div className="vf-kv flex-col gap-1">
                  {presets.sources.map((s) => (
                    <a key={s.url} href={s.url} target="_blank" rel="noreferrer" className="text-zinc-400 underline hover:text-zinc-200">{s.label}</a>
                  ))}
                </div>
              </div>
            )}

            {list.map((cfg) => {
              const isOpened = opened === cfg.id
              const t = cfg.last_test
              return (
                <div key={cfg.id} className="space-y-2">
                  <div className="flex items-center gap-3 flex-wrap">
                    <button onClick={() => open(cfg)} className="text-sm text-zinc-200 hover:text-white">
                      {cfg.name}
                    </button>
                    <Badge text={cfg.label} />
                    <Badge text={cfg.local ? 'local' : 'hosted'} tone={cfg.local ? 'ok' : undefined} />
                    {cfg.fields.model != null && <Badge text={`model: ${cfg.fields.model}`} />}
                    {cfg.fields.voice != null && <Badge text={`voice: ${cfg.fields.voice}`} />}
                    {cfg.has_credentials ? <Badge text="key configured" tone="ok" /> : <Badge text={cfg.local ? 'no key needed' : 'no key yet'} tone={cfg.local ? undefined : 'warn'} />}
                    {t && <Badge text={t.ok ? `tested ok${t.latency_ms != null ? ` ${t.latency_ms} ms` : ''}` : 'test failed'} tone={testTone(t)} />}
                    {t && <span className="text-xs text-[var(--vf-ink-dim)]">{t.detail}{t.at ? ` · tested ${new Date(t.at).toLocaleString()}` : ''}</span>}
                    {!t && <span className="text-xs text-[var(--vf-ink-dim)]">not tested yet</span>}
                    {cfg.selected && <Badge text="default" tone="ok" />}
                    {testing[cfg.id] && <Badge text="testing…" tone="warn" />}
                    <button onClick={() => testOne(cfg)} className="vf-btn text-xs">Test</button>
                    {!cfg.selected && <button onClick={() => select(cfg)} className="vf-btn text-xs">Make default</button>}
                    <button onClick={() => duplicate(cfg)} className="vf-btn text-xs">Duplicate</button>
                    <button onClick={() => remove(cfg)} className="vf-btn-danger text-xs">Disconnect (remove)</button>
                  </div>

                  {isOpened && (
                    <div className="vf-card space-y-3">
                      <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Edit {cfg.name}</div>
                      {fieldsOf(cfg.provider_type, cfg.kind).map((f) => {
                        const rows = f === 'voice' && cfg.kind === 'tts'
                          ? voiceField(cardVoices, cfg.provider_type, presets?.tts)
                          : []
                        // what the box shows: an edit that has not been saved yet wins
                        // over the stored value, so typing is visible and the dropdown,
                        // the spelling row and the wait sentence all track the box
                        const typed = patch[f] !== undefined
                          ? String(patch[f])
                          : String(cfg.fields[f] ?? (f === 'speed' ? 1 : ''))
                        // the row this field's text refers to, however the engine spells it
                        const spell = rows.length ? voiceChoice(rows, typed) : null
                        return (
                        <div key={f} className="space-y-1">
                          <label className="block flex items-center gap-2 text-xs">
                            <span className="text-zinc-400">{FIELD_LABEL[f] ?? f}
                              {f === 'speed' ? (
                                <span className="block text-[var(--vf-ink-dim)] text-xs">
                                  how fast it speaks; 1 is its normal pace — a setup without it runs at 1, so the box says so
                                </span>
                              ) : null}
                            </span>
                            {rows.length ? (
                              <select
                                value={spell ?? ''}
                                onChange={(e) => setPatch((p) => ({ ...p, [f]: e.target.value }))}
                                className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                              >
                                <option value="">(what this setup was built with)</option>
                                {rows.map((o) => (
                                  <option key={o.id} value={o.id}>{`${o.id} — ${o.note}`}</option>
                                ))}
                              </select>
                            ) : null}
                            <input
                              type={f === 'speed' ? 'number' : 'text'}
                              {...(f === 'speed' ? { min: 0.25, max: 4, step: 0.05 } : {})}
                              value={typed}
                              onChange={(e) => setPatch((p) => ({ ...p, [f]: e.target.value }))}
                              onBlur={f === 'voice' && cfg.kind === 'tts' ? () => loadCardVoices(cfg.id) : undefined}
                              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                            />
                          </label>
                          {f === 'voice' && cfg.kind === 'tts' ? (
                            <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                              <span>{voiceBusy ? 'asking this setup which voices it has…' : voiceNote ?? ''}</span>
                              {voiceBusy ? null : (
                                <button type="button" className="vf-btn text-xs" onClick={() => loadCardVoices(cfg.id)}>ask again</button>
                              )}
                            </div>
                          ) : null}
                          {spell && spell !== typed ? (
                            <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                              <span>{`this field says "${typed}"; this setup lists the same voice as "${spell}" — press use to take the spelling it answers to, then Save changes stores it`}</span>
                              <button type="button" className="vf-btn text-xs" onClick={() => setPatch((p) => ({ ...p, [f]: spell }))}>{`use "${spell}"`}</button>
                            </div>
                          ) : null}
                          {f === 'voice' && cfg.kind === 'tts' ? (
                            <div className="text-xs text-[var(--vf-ink-dim)]">
                              {weightHint(cfg.provider_type, typed, presets?.tts,
                                patch.voice_dir !== undefined
                                  ? String(patch.voice_dir)
                                  : String(cfg.fields.voice_dir ?? ''))}
                            </div>
                          ) : null}
                        </div>
                        )
                      })}
                      <button onClick={saveFields} disabled={!Object.keys(patch).length} className="vf-btn disabled:opacity-40 text-xs">Save changes</button>

                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-xs text-zinc-400">Credential (stored encrypted; blank is not accepted)</span>
                        <input
                          aria-label="the replacement credential for this provider"
                          value={keyInput}
                          onChange={(e) => setKeyInput(e.target.value)}
                          className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                        />
                        <button onClick={saveKey} disabled={!keyInput} className="px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 disabled:opacity-40 text-xs">Replace key</button>
                        <button onClick={dropKey} className="vf-btn-danger text-xs">Remove credential</button>
                        <button onClick={reveal} className="vf-btn text-xs">Show key once</button>
                        {revealed && <span className="font-mono text-xs text-[var(--vf-warn)]">{revealed}</span>}
                      </div>

                      {cfg.kind === 'llm' && (
                        <div className="space-y-3">
                          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Models for {cfg.name}</div>
                          {modelsErr && <div className="text-sm text-[var(--vf-err)]">{modelsErr}</div>}
                          {models?.length === 0 && <div className="text-sm text-[var(--vf-ink-dim)]">No models installed here. Pull one below.</div>}
                          {models?.map((m) => (
                            <div key={m.id} className="flex items-center gap-3 flex-wrap text-sm">
                              <span className="font-mono">{m.id}</span>
                              <span className="text-[var(--vf-ink-dim)] text-xs">{m.size_bytes ? `${(m.size_bytes / 1e9).toFixed(1)} GB` : ''}</span>
                            </div>
                          ))}
                          <div className="pt-2 border-t border-zinc-800 flex items-center gap-2 flex-wrap">
                            <input
                              aria-label="the model name to pull"
                              value={pullName}
                              onChange={(e) => setPullName(e.target.value)}
                              placeholder="model name to pull (e.g. gemma3:1b)"
                              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                            />
                            <label className="text-xs text-zinc-400 flex items-center gap-1">
                              <input type="checkbox" checked={pullConfirm} onChange={(e) => setPullConfirm(e.target.checked)} />
                              I confirm this downloads a model
                            </label>
                            <button onClick={pull} disabled={!pullName || !pullConfirm} className="vf-btn disabled:opacity-40 text-sm">
                              Pull model
                            </button>
                          </div>
                          {Object.entries(pulls).map(([name, st]) => (
                            <div key={name} className="text-xs text-zinc-400">
                              <span className="font-mono">{name}</span>: {st.status}
                              {st.total ? ` ${Math.round((st.completed / st.total) * 100)}%` : ''}
                              {st.detail ? ` — ${st.detail}` : ''}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )
            })}

            {oneClick.length ? (
              <div className="vf-card space-y-3">
                <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
                  One-click set-up for {cat.title} — pick one, read the card, then press Install
                </div>
                <select
                  aria-label="which provider to install"
                  value={pick[cat.key] ?? ''}
                  onChange={(e) => setPick((p) => ({ ...p, [cat.key]: e.target.value }))}
                  className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                >
                  {oneClick.map((p) => (
                    <option key={p.id} value={p.id}>{`${p.label} — ${MODE_LINE[p.mode] ?? p.mode}`}</option>
                  ))}
                </select>
                {picked && confirmCard(picked)}
                <div className="flex items-center gap-2 flex-wrap">
                  <label className="text-xs text-zinc-400 flex items-center gap-1">
                    <input type="checkbox" checked={confirmed[cat.key] ?? false}
                      onChange={(e) => setConfirmed((c) => ({ ...c, [cat.key]: e.target.checked }))} />
                    I confirmed the command on the card above
                  </label>
                  <button onClick={() => startInstall(cat.key)}
                    disabled={!picked || !confirmed[cat.key]}
                    className="vf-btn disabled:opacity-40 text-sm">
                    Install
                  </button>
                </div>
                {Object.entries(jobs).filter(([, j]) => j.kind === cat.key).map(([id, job]) => jobCard(id, job))}
              </div>
            ) : (
              <div className="vf-warnbox">
                one-click options unavailable here — the install plans could not be read; the saved setups
                above and the Get-this-tool panels still work.
              </div>
            )}

            <div className="flex items-center gap-2 flex-wrap">
              <button onClick={() => {
                setAdding(cat.key)
                setNewType('')
                setNewName('')
                setNewFields({})
                setNewKey('')
                setAddVoices([])
                setAddNote(null)
                askedNew.current = ''
              }} className="vf-btn text-xs">Add provider</button>
              {adding === cat.key && (
                <div className="vf-card space-y-3">
                  <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">New {cat.title.toLowerCase()} setup</div>
                  <select
                    aria-label="which kind of provider to add"
                    value={newType}
                    onChange={(e) => {
                      const next = e.target.value
                      setNewType(next)
                      setAddVoices([])
                      setAddNote(null)
                      // A blank speed box is not "no speed": the server refuses an
                      // empty value and a missing one quietly means 1.0, so the box
                      // starts at 1 for any tool that offers the field (ADR-064).
                      const s = spec[cat.key]?.[next]
                      setNewFields((p) => ({
                        ...p,
                        ...(s && s.required.concat(s.optional).includes('speed') ? { speed: '1' } : {}),
                      }))
                    }}
                    className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                  >
                    {Object.keys(spec[cat.key] ?? {}).map((k) => (
                      <option key={k} value={k}>{spec[cat.key][k].label}</option>
                    ))}
                  </select>
                  <label className="block flex items-center gap-2 text-xs">
                    <span className="text-zinc-400">Display name</span>
                    <input
                      value={newName}
                      onChange={(e) => setNewName(e.target.value)}
                      className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                    />
                  </label>
                  {fieldsOf(newType, cat.key).map((f) => {
                    const rows = f === 'voice' && cat.key === 'tts'
                      ? voiceField(addVoices, newType, presets?.tts)
                      : []
                    const typed = newFields[f] ?? ''
                    const spell = rows.length ? voiceChoice(rows, typed) : null
                    return (
                    <div key={f} className="space-y-1">
                      <label className="block flex items-center gap-2 text-xs">
                        <span className="text-zinc-400">{FIELD_LABEL[f] ?? f}
                          {rows.length ? (
                            <span className="block text-[var(--vf-ink-dim)] text-xs">
                              what this service answers it has, and what its documentation names — pick one, or type your own below
                            </span>
                          ) : null}
                          {f === 'speed' ? (
                            <span className="block text-[var(--vf-ink-dim)] text-xs">
                              how fast it speaks; 1 is its normal pace — the box starts there so a blank value is never a guess
                            </span>
                          ) : null}
                        </span>
                        {rows.length ? (
                          <select
                            value={spell ?? ''}
                            onChange={(e) => setNewFields((s) => ({ ...s, [f]: e.target.value }))}
                            className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                          >
                            <option value="">(what this setup was built with)</option>
                            {rows.map((o) => (
                              <option key={o.id} value={o.id}>{`${o.id} — ${o.note}`}</option>
                            ))}
                          </select>
                        ) : null}
                        <input
                          type={f === 'speed' ? 'number' : 'text'}
                          {...(f === 'speed' ? { min: 0.25, max: 4, step: 0.05 } : {})}
                          value={typed}
                          onChange={(e) => setNewFields((s) => ({ ...s, [f]: e.target.value }))}
                          onBlur={f === 'endpoint' && cat.key === 'tts' ? () => {
                            askedNew.current = ''
                            askNewVoices()
                          } : undefined}
                          className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                        />
                      </label>
                      {f === 'voice' && cat.key === 'tts' ? (
                        <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                          <span>{addBusy ? 'asking this service which voices it has…' : addNote ?? ''}</span>
                          {addBusy ? null : (
                            <button type="button" className="vf-btn text-xs" onClick={() => { askedNew.current = ''; askNewVoices() }}>ask this service directly</button>
                          )}
                        </div>
                      ) : null}
                      {spell && spell !== typed ? (
                        <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                          <span>{`you typed "${typed}"; this service lists the same voice as "${spell}" — press use to take the spelling it answers to`}</span>
                          <button type="button" className="vf-btn text-xs" onClick={() => setNewFields((s) => ({ ...s, [f]: spell }))}>{`use "${spell}"`}</button>
                        </div>
                      ) : null}
                      {f === 'voice' && cat.key === 'tts' ? (
                        <div className="text-xs text-[var(--vf-ink-dim)]">
                          {weightHint(newType, typed, presets?.tts, newFields.voice_dir ?? '')}
                        </div>
                      ) : null}
                    </div>
                    )
                  })}
                  {spec[cat.key]?.[newType] && !spec[cat.key][newType].local && (
                    <label className="block flex items-center gap-2 text-xs">
                      <span className="text-zinc-400">API key (optional here; some servers need none)</span>
                      <input
                        value={newKey}
                        onChange={(e) => setNewKey(e.target.value)}
                        className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                      />
                    </label>
                  )}
                  <button onClick={addConfig} disabled={!newType || !newName} className="vf-btn disabled:opacity-40 text-sm">
                    Add setup
                  </button>
                  <div className="text-xs text-[var(--vf-ink-dim)]">
                    Only the fields this provider type actually uses are offered; the server checks them when you save.
                  </div>
                </div>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
