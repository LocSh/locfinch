// The set-up page, three categories deep and no deeper (ADR-062, which supersedes
// ADR-056's row of hover icons). The maintainer's complaint about the previous version was
// concrete: eight numbered cards, a menu of bare two-letter icons whose words only
// appeared on hover, and no way to see — let alone set — which setup each category was
// actually using. So the page now says three things and stops:
//
//   Listening (speech recognition) · Thinking (the language model) · Speaking (the voice)
//
// Each card names the default that category is using right now, lets the reader switch
// that default (POST /providers/configs/{kind}/{id}/select, the same call the AI
// Providers page makes), and carries one labelled button per tool. Pressing a tool
// button opens that tool's panel IN FLOW under the row — what it is, where it runs,
// whether this machine can host it, what the network scan heard, what this app can do
// to get it running here (the same install panels the Providers page renders), and the
// form that saves a card for it and makes it the default. Nothing on this page depends
// on hovering to be read.
//
// The reference material the walk-through used to carry — the admin-token manual, the
// hardware report, the full network scan, the documented voice/model names — is still
// here, in folds below the three cards. Nothing was deleted; it stopped competing.
//
// Everything the page prints about a service still comes from the backend
// (GET /providers/spec, /providers/discover, /providers/presets,
// /providers/install/plans + /providers/install/jobs, /system/hardware, /system).
// The page lays those records out; it invents no status, command, image or name.
import { useCallback, useEffect, useRef, useState } from 'react'
import { NavLink } from 'react-router-dom'
import { api } from '../lib/api'
import { sameVoiceName, voiceChoice } from '../lib/voices'
// The one-click panels the AI Providers page also renders (ADR-043): one card,
// two pages, so the wizard cannot describe an install differently from there.
import { type InstallFile, type InstallJob, type InstallPlan, confirmCard, jobCard, MODE_LINE } from '../components/InstallPanels'

type Cfg = {
  id: string
  kind: 'stt' | 'llm' | 'tts'
  provider_type: string // the spec key this card was saved from, as GET /providers/configs sends it
  name: string
  label: string
  local: boolean
  fields: Record<string, string | number>
  has_credentials: boolean
  selected: boolean
  last_test?: { ok: boolean; detail: string; latency_ms: number | null; at: string } | null
}
// One entry of GET /api/v1/providers/spec. Everything the tool panels below print
// about a service — what it is, its own project/API page, the two-letter mark, the
// address its docs state, the operating systems its docs say it runs on, and whether
// this machine's own report says it can host it — comes from that route. The page
// invents no service facts of its own; a field a type has none of is simply absent,
// and the panel says so.
type SpecEntry = {
  label: string
  local: boolean
  required: string[]
  optional: string[]
  desc?: string
  docs?: { label: string; url: string }[]
  mark?: string
  default_endpoint?: string
  os_support?: string[]
  hostable_here?: boolean | null
  hostable_why?: string
  credential_note?: string
  adapter?: string
  adapter_why?: string
  // a server you address yourself, so it can sit on this machine or a hosted
  // box: the address decides, so the Local/Hosted choice never hides it
  portable?: boolean
  // the platforms that product's own installation page names, and the server's
  // verdict for this machine (GET /providers/spec computes it, ADR-053)
  os_docs?: { label: string; url: string }
}
type Spec = Record<string, Record<string, SpecEntry>>

const FIELD_LABEL: Record<string, string> = {
  endpoint: 'Endpoint',
  model: 'Model',
  voice: 'Voice',
  voice_dir: 'Voice folder',
  language: 'Language',
  speed: 'Speed',
  compute_type: 'Compute type',
  tools: 'Tool calling',
}

// The transcript-guard dials (ADR-038) are first-class configuration fields but
// decoding thresholds and the render dials stay out of the wizard: a first-time
// user should not have to understand them. They live on the AI Providers page,
// and the shipped defaults already carry the tightened guard / clean render.
const STT_TUNING = new Set([
  'vad_filter', 'no_speech_threshold', 'log_prob_threshold',
  'beam_size', 'min_segment_duration_s', 'cpu_threads',
])
// goldfinch render dials (ADR-042): the engine's own defaults are sane, so the
// wizard just points at the card where the maintainer can tune pacing later.
const TTS_RENDER = new Set(['steps', 'seed', 'pause'])

// The three categories, in the order a conversation runs through them. The words are
// the reader's, not the API's: stt/llm/tts are route names, and the old page filed
// them under eight numbered headings, which is how "where do I set the default" became
// an unanswerable question.
const CAT: Record<string, { title: string; what: string; noun: string; mark: string; setup: string }> = {
  stt: {
    title: 'Listening — speech recognition',
    what: 'Turns what you say into words the assistant can act on.',
    noun: 'speech recognition',
    mark: 'STT',
    setup: 'Set up speech recognition',
  },
  llm: {
    title: 'Thinking — the language model',
    what: 'Decides the answer from those words.',
    noun: 'language model',
    mark: 'LLM',
    setup: 'Set up the language model',
  },
  tts: {
    title: 'Speaking — the voice',
    what: 'Reads that answer back out loud. Without it the assistant still answers — in writing, on the screen.',
    noun: 'voice',
    mark: 'TTS',
    setup: 'Set up the voice',
  },
}

function Badge({ text, tone }: { text: string; tone?: 'ok' | 'warn' | 'bad' }) {
  const cls = tone === 'ok' ? 'vf-chip-ok'
    : tone === 'warn' ? 'vf-chip-warn'
    : tone === 'bad' ? 'vf-chip-err'
    : 'vf-chip-idle'
  return <span className={cls}>{text}</span>
}

// --- Network scan contract (GET /providers/discover + GET /providers/presets) ---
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
// GET /api/v1/system/hardware — every field is optional because a probe that
// could not answer leaves its key out (see core/hardware.py in ADR-045). Nothing
// here is shown as zero for a gap: the card says unknown instead.
type Hardware = {
  hardware?: { detected_at?: string; platform?: string; logical_cpus?: number
    unknown?: string[]; cpu_label?: string; cpu_label_source?: string
    memory_gb?: number; memory_total_gb?: number; memory_source?: string
    gpu_names?: string[]; gpu_dedicated_gb?: number; gpu_source?: string
    gpu_query_note?: string; wheels?: Record<string, boolean> }
  sizing?: { bytes_per_param?: Record<string, number>; overhead_gb?: number
    estimate?: boolean; why_estimate?: string }
  fits?: { id?: string; label?: string; weights_gb_q4_k_m?: number
    headroom_gb?: number | null; verdict?: string; why?: string }[]
  advice?: string[]
  not_measured?: string[]
}
type VoicePreset = { id: string; speaker: string; language: string; quality?: string; expressive: boolean; desc: string }
// GET /api/v1/providers/presets also carries the documented model/voice names
// per provider type (ADR-052): a first-time user should never have to guess an
// id. `note` says where the name came from and `is_default` marks the name that
// project's own docs call the default — the page only lays these out.
type NamedOption = { id: string; note?: string; is_default?: boolean; deprecated?: boolean }
type Presets = {
  tts: {
    kokoro: VoicePreset[]
    piper: { present: { id: string; path: string; present: boolean }[]; upstream: VoicePreset[]; voice_dir?: string }
    goldfinch: VoicePreset[]
  }
  models?: Record<string, NamedOption[]>
  stt_models?: Record<string, NamedOption[]> // its own table: provider types
  // collide across categories (both LLM and STT name an "openai" option)
  voices?: Record<string, NamedOption[]>
  sources: { label: string; url: string }[]
}

const ROW_LABEL: Record<string, string> = {
  ollama: 'Ollama language server',
  'llama-cpp-server': 'llama.cpp server (llama-server)',
  'lm-studio': 'LM Studio local server',
  'gpt4all-server': 'GPT4All local API server',
  koboldcpp: 'KoboldCpp',
  localai: 'LocalAI',
  'vllm-server': 'vLLM server',
  'kokoro-fastapi': 'Kokoro-FastAPI voice server',
  'whisper-asr-webservice': 'Whisper speech server',
  'piper-server': 'Piper voice server',
  'openai-compat-chat': 'OpenAI-compatible chat server',
  faster_whisper: 'faster-whisper runtime',
  piper_tts: 'piper-tts engine',
  flockspeech: 'flockspeech (Goldfinch / Junco)',
}

// Which provider type each scan row proves, so the tool panels below can say
// "this machine already answers it" from the server's own scan instead of
// guessing. Keys are the provider types the SPEC route ships; a pair here that
// the app does not actually have is caught by tests/test_setup_wizard.py.
const SCAN_ROW: Record<string, Record<string, string>> = {
  stt: { faster_whisper: 'faster_whisper', openai_compat: 'whisper-asr-webservice' },
  llm: { ollama: 'ollama', openai_compat: 'openai-compat-chat',
         llama_cpp: 'llama-cpp-server', lm_studio: 'lm-studio', gpt4all: 'gpt4all-server',
         koboldcpp: 'koboldcpp', vllm: 'vllm-server', local_ai: 'localai' },
  tts: { piper: 'piper_tts', kokoro: 'kokoro-fastapi', goldfinch: 'flockspeech', openai_compat: 'piper-server' },
}
// provider type -> the wheel that already runs inside this box (backend/app/core/
// installs.py WHEEL_OF; the guard diffs both directions, so a chip here cannot
// claim an engine the app has no engine module for).
const IN_BOX_WHEEL: Record<string, Record<string, string>> = {
  stt: { faster_whisper: 'faster_whisper' },
  llm: {},
  tts: { piper: 'piper_tts', goldfinch: 'flockspeech' },
}
// provider type -> the one-click install the app offers for it (installs.py
// SERVICES with mode=docker; ADR-043). Anything absent here has no auto-install:
// the page says so instead of inventing a command. This is also the table that
// decides which install card a tool button opens, so a tool and its install can
// never disagree with each other (ADR-044's rule, read through one source).
const ONE_CLICK: Record<string, Record<string, string>> = {
  stt: { openai_compat: 'whisper-asr-webservice' },
  llm: { ollama: 'ollama' },
  tts: { kokoro: 'kokoro-fastapi' },
}

// A tool's label is display text, and some of them hold punctuation the server's
// own name rule (backend/app/core/providercfg.py, _NAME_RE) refuses — the comma in
// "Faster Whisper (this machine, batch segments)". Saving that label as the card
// name answers 422, so the page keeps every WORD of the label and swaps only the
// characters the server refuses. The name the card gets is printed in the form
// above the button, so the swap is never a surprise. A guard in the
// maintainer's backend test suite pins this class to the server's own class.
const NAME_BAD = /[^A-Za-z0-9 ()._-]+/g
const cardName = (label: string): string => {
  const clean = label.replace(NAME_BAD, ' ').replace(/\s+/g, ' ').trim().slice(0, 63)
  return clean || label.slice(0, 63)
}

// A blank speed box is not "no speed": the server refuses an empty value and a
// missing one quietly means 1.0, so the box starts at 1 for any tool that offers
// the field — what the form shows is then what the engine will do (ADR-064). The
// tool's documented address is filled the same way, as it always was.
const seedFields = (s?: SpecEntry): Record<string, string> => ({
  ...(s?.default_endpoint ? { endpoint: s.default_endpoint } : {}),
  ...(s && [...s.required, ...s.optional].includes('speed') ? { speed: '1' } : {}),
})

// An empty voice list is a real answer, and it keeps its reason on screen: the
// tool named nothing of its own, so every name still showing comes from its
// documentation and is labelled as that, never as an engine that has it (ADR-064).
const NO_VOICE_NAMES =
  'this tool answered with no voice names of its own — what the list shows is its documentation, not its answer'

// Piper is the one tool the wizard offers that goes and fetches a weight itself, so
// a name it does not have yet is a first-run wait rather than a broken setup. The
// folder it reads is the server's own answer (voice_dir in the presets payload), and
// a wizard that typed its own folder means that folder instead. A name no list
// mentions gets no promise at all (ADR-065).
const weightHint = (ptype: string, typed: string, tts: Presets['tts'], typedDir: string): string => {
  if (ptype !== 'piper') return ''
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

// A not-detected row always ships its get-tool panel from the server — the UI
// only lays it out; it never writes install commands of its own.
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
        <Badge text="detected" tone="ok" />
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

const MODE_LABEL: Record<string, string> = {
  local: 'Local AI — nothing leaves this machine',
  hosted: 'Hosted AI — services over the internet',
  mixed: 'A mixture — some local, some hosted',
}

function statusOf(cfgs: Record<string, Cfg[]>, kind: string, sys: null | { stt: { engine: string } | null; tts: { engine: string } | null }): { text: string; tone?: 'ok' | 'warn' } {
  const c = cfgs[kind].find((x) => x.selected)
  if (!c) {
    // Honest middle state: the deploy runs an engine from its defaults (server
    // status proves the engine answers) without a named card — say so instead
    // of claiming the service is not set up.
    const eng = kind === 'stt' ? sys?.stt?.engine : kind === 'tts' ? sys?.tts?.engine : null
    if (eng) return { text: `working — deploy default (${eng}); no named card yet`, tone: 'ok' }
    return { text: 'not set up yet' }
  }
  if (c.last_test && c.last_test.ok) {
    const ms = c.last_test.latency_ms != null ? ` · answered in ${c.last_test.latency_ms} ms` : ''
    return { text: `connected — ${c.name}${ms}`, tone: 'ok' }
  }
  if (c.last_test) return { text: `set up, but the last test failed — ${c.name}`, tone: 'warn' }
  return { text: `added, not tested yet — ${c.name}`, tone: 'warn' }
}

// What the default card is actually configured with, in the server's own fields.
// Printed so "this is the default" is a claim the reader can check, not a label.
const cardFields = (c: Cfg): string => {
  const shown = Object.entries(c.fields ?? {})
    .filter(([k, v]) => v !== '' && !STT_TUNING.has(k) && !TTS_RENDER.has(k))
    .map(([k, v]) => `${FIELD_LABEL[k] ?? k}: ${v}`)
  return shown.length
    ? shown.join(' · ')
    : 'no address or name on this card — the engine runs inside this app'
}

export default function SetupPage() {
  const [spec, setSpec] = useState<Spec>({})
  const [cfgs, setCfgs] = useState<Record<string, Cfg[]>>({ stt: [], llm: [], tts: [] })
  const [sys, setSys] = useState<{ auth: string | null; auth_source?: string | null; stt: { engine: string } | null; tts: { engine: string } | null } | null>(null)
  const [sessionsCount, setSessionsCount] = useState(0)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [testAll, setTestAll] = useState<Record<string, string>>({})

  // Live network scan (GET /providers/discover) and the verified preset tables
  // (GET /providers/presets) — statuses come from the server, never from the UI.
  const [net, setNet] = useState<{ scan: ScanInfo; rows: Row[] } | null>(null)
  const [presets, setPresets] = useState<Presets | null>(null)
  const [netNote, setNetNote] = useState<string | null>(null)
  // What this machine can run (GET /api/v1/system/hardware) — read from the
  // server's own probes, never guessed here. A probe that could not answer
  // leaves the field out, so every read below is optional.
  const [hw, setHw] = useState<Hardware | null>(null)
  const [hwNote, setHwNote] = useState<string | null>(null)

  const [mode, setMode] = useState(localStorage.getItem('vf_setup_mode') ?? '')
  const [openStep, setOpenStep] = useState<string | null>(null)
  const [ptype, setPtype] = useState('')
  const [newFields, setNewFields] = useState<Record<string, string>>({})
  const [newKey, setNewKey] = useState('')
  const [styleChoice, setStyleChoice] = useState('natural')

  // Which tool's panel is open in each category (ADR-062). One at a time per
  // category, in flow, so the page never has a fact that only exists on hover —
  // and a closed panel costs nothing, which is what keeps three cards on screen.
  const [openTool, setOpenTool] = useState<Record<string, string>>({})
  // The reader's other choice in a category card: which saved setup to make the
  // default. Empty means "no switch asked for yet".
  const [defaultPick, setDefaultPick] = useState<Record<string, string>>({})

  // Wizard LLM card polish: offer the models the SELECTED service actually lists.
  const [llmModels, setLlmModels] = useState<{ id: string; size_bytes: number | null; supports_tools: boolean | null }[]>([])
  const [modelsNote, setModelsNote] = useState<string | null>(null)
  // The voices the voice tool in the wizard's form answers it has — asked of the
  // server for a card that does not exist yet, so nobody types a voice id from
  // memory (ADR-064). Keyed by provider_type; the note is the engine's own words
  // when it has no list to give, shown verbatim rather than swallowed.
  const [probeVoices, setProbeVoices] = useState<Record<string, NamedOption[]>>({})
  const [probeNote, setProbeNote] = useState<string>('')
  const [probeBusy, setProbeBusy] = useState<string | null>(null)

  // One-click set-up (GET /providers/install/plans + /providers/install/jobs; ADR-043).
  // Each category card carries the same Install card the AI Providers page shows, so a
  // first-time user installs from the page they are already on. The option, its
  // command, its image, its port and every status come from the server's records only.
  const [inst, setInst] = useState<InstallFile | null>(null)
  const [instNote, setInstNote] = useState<string | null>(null)
  const [jobs, setJobs] = useState<Record<string, InstallJob>>({})
  // Gated per plan, not per category: the panel that prints a command is the panel
  // whose checkbox arms its own Install button (ADR-043 unchanged).
  const [confirmed, setConfirmed] = useState<Record<string, boolean>>({})

  async function listModels() {
    setBusy('asking the selected service for its models…')
    try {
      const l = await api.providerCfg.list()
      const c = l.llm.find((x) => x.selected)
      if (!c) {
        setLlmModels([])
        setModelsNote('No language model service selected yet — set one up first; then its own model list appears here.')
        return
      }
      const r = await api.providers.models(c.id) // config id: the instance THAT service runs, not the environment default
      setLlmModels(r.models)
      setModelsNote(r.models.length ? null : `the selected service (${c.name}) lists no models`)
      setErr(null)
    } catch (e) {
      setLlmModels([])
      setModelsNote(null)
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function pickModel(name: string) {
    try {
      const l = await api.providerCfg.list() // re-read so we edit what the server really has selected
      const c = l.llm.find((x) => x.selected)
      if (!c) {
        setModelsNote('Nothing to set — no language model service is selected.')
        return
      }
      await api.providerCfg.edit('llm', c.id, { model: name })
      setModelsNote(`model "${name}" saved on ${c.name} — the line above now shows it`)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  useEffect(() => {
    // The network scan can take longer than the tick between refreshes, so two
    // things here are deliberate: a second scan is not started while one is still
    // running, and the spec and the saved setups are read FIRST, on their own. A
    // slow scan must never leave the page without its three categories' tool
    // buttons — those two routes are what the cards are built from.
    let inFlight = false
    const load = async () => {
      if (inFlight) return
      inFlight = true
      try {
        const tok = localStorage.getItem('vf_admin_token')
        const hdrs: Record<string, string> = tok ? { Authorization: `Bearer ${tok}` } : {}
        const [s, l] = await Promise.all([api.providerCfg.spec(), api.providerCfg.list()])
        setSpec(s)
        setCfgs(l)
        const [sess, sysNow, disc, pres, hwNow, planNow, jobNow] = await Promise.all([
          api.sessions.list().catch(() => ({ sessions: [] as never[] })),
          api.system.status().catch(() => null),
          fetch('/api/v1/providers/discover', { headers: hdrs }).catch(() => null),
          fetch('/api/v1/providers/presets', { headers: hdrs }).catch(() => null),
          fetch('/api/v1/system/hardware', { headers: hdrs }).catch(() => null),
          api.installs.plans().catch(() => null),
          api.installs.jobs().catch(() => null),
        ])
        setSessionsCount((sess as { sessions: unknown[] }).sessions.length)
        setSys(sysNow == null ? null : { auth: sysNow.auth ?? null, stt: sysNow.stt ?? null, tts: sysNow.tts ?? null })
        setNet(disc && disc.ok ? await disc.json() as { scan: ScanInfo; rows: Row[] } : null)
        setPresets(pres && pres.ok ? await pres.json() as Presets : null)
        setNetNote(disc && disc.ok ? null : 'network scan unavailable — nothing is claimed as detected here; the cards below still work by hand')
        setHw(hwNow && hwNow.ok ? await hwNow.json() as Hardware : null)
        setHwNote(hwNow && hwNow.ok ? null : 'hardware report unavailable — nothing is claimed about this machine here; the cards below still work')
        setInst(planNow)
        setInstNote(planNow ? null : 'one-click options unavailable here — the install plans could not be read; the cards below still work by hand')
        setJobs(jobNow?.jobs ?? {})
        setErr(null)
      } catch (e) {
        // The refresh failing is not an action the person took, so it gets words
        // instead of a raw JS error (the same words the Diagnostics page uses).
        setErr(`backend unreachable: ${String(e)} — the three categories below still show the last state it reported, and this page retries on its own`)
      } finally {
        inFlight = false
      }
    }
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])

  const fieldsOf = (kind: string): string[] => {
    const s = spec[kind]?.[ptype]
    if (!s) return []
    return [...s.required, ...s.optional].filter(
      (f) => !STT_TUNING.has(f) && !TTS_RENDER.has(f))
  }

  // --- The "how you want to run it" choice drives what each card shows ---
  // No choice yet (or "a mixture") offers everything; Local AI hides what can
  // only be reached by an address elsewhere, Hosted AI hides what would have to
  // be installed on this machine. The server is never filtered — only what this
  // page lays out, and what is hidden is counted in the open.
  const modeAllows = (_kind: string, s: SpecEntry): boolean =>
    mode === '' || mode === 'mixed' || s.portable === true
      ? true : s.local === (mode === 'local')

  // Local AI asks one question further: can this option run on THIS machine at
  // all, or does its own documentation put it on an operating system this box is
  // not running? That verdict is the server's (GET /providers/spec computes it
  // from its own platform probe against the option's documented platforms), so
  // an option only disappears here — never in the app — and hiddenNote counts it
  // in the open with the reason. Unknown never hides: only an explicit false does.
  const hostableHere = (s: SpecEntry): boolean | null => s.hostable_here ?? null
  const optionAllows = (kind: string, ptype: string): boolean => {
    const s = spec[kind]?.[ptype]
    return Boolean(s) && modeAllows(kind, s) && hostableHere(s) !== false
  }

  const toggleTool = (kind: string, pkey: string) => {
    setOpenTool((o) => ({ ...o, [kind]: o[kind] === pkey ? '' : pkey }))
  }

  // A tool button does two things, in order: it opens the tool's panel (that is the
  // press itself), and the panel's own button arms this category's form — that
  // option picked, its documented address filled (ADR-045's rule), nothing saved
  // yet. The form's own button then adds the card and makes it this category's
  // default, which is the answer to "where do I set the default".
  const startOption = (kind: string, pkey: string) => {
    const s = spec[kind]?.[pkey]
    if (!s) return
    setPtype(pkey)
    setOpenTool((o) => ({ ...o, [kind]: pkey }))
    setOpenStep(kind)
    setNewFields(seedFields(s))
    setNewKey('')
  }

  // Ask the voice tool named in the form which voices it has. A setup that is not
  // saved yet has no card id to ask by, so the fields as typed go to the server,
  // which builds a throwaway adapter, asks it once and shuts it down. This page
  // never names a voice itself: an engine with no list to give leaves its own
  // words in the note, and those words are shown rather than swallowed (ADR-064).
  const askVoices = async () => {
    const s = spec.tts?.[ptype]
    if (!s) return
    setProbeBusy('asking this voice tool what voices it has…')
    try {
      const r = await api.speech.voicesProbe({
        provider_type: ptype,
        endpoint: newFields.endpoint ?? '',
        model: newFields.model ?? '',
        voice_dir: newFields.voice_dir ?? '',
        api_key: newKey,
      })
      const rows = r.voices ?? []
      setProbeVoices((p) => ({
        ...p,
        [ptype]: rows.map((v) => ({ id: v.id, note: 'this service answers it now' })),
      }))
      // An empty list is a real answer, so it keeps a sentence with it: the tool
      // said nothing about its own voices, and whatever is on screen then comes
      // from its documentation rather than from it.
      setProbeNote(r.note || (rows.length ? '' : NO_VOICE_NAMES))
    } catch (e) {
      setProbeNote(`asking this service for its voices failed: ${String(e)}`)
    } finally {
      setProbeBusy(null)
    }
  }

  // One ask per tool + address, fired when the speaking form opens and again if
  // the address being typed changes. Typing an address one character at a time
  // must not fire a request per keystroke, so the voice field's own blur handler
  // re-asks; the ref only remembers what was last asked, never what was answered.
  const probedFor = useRef<string>('')
  useEffect(() => {
    if (openStep !== 'tts') return
    const s = spec.tts?.[ptype]
    if (!s || ![...s.required, ...s.optional].includes('voice')) return
    const key = `${ptype}|${newFields.endpoint ?? ''}`
    if (probedFor.current === key) return
    probedFor.current = key
    askVoices()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openStep, ptype, newFields.endpoint, spec])

  // The default switch: the same call the AI Providers page makes. The page does not
  // keep its own idea of what is in use — it re-reads the server's answer.
  async function makeDefault(kind: string) {
    const id = defaultPick[kind]
    if (!id) return
    setBusy(`making it the ${CAT[kind].noun} default…`)
    try {
      await api.providerCfg.select(kind, id)
      setCfgs(await api.providerCfg.list())
      setDefaultPick((d) => ({ ...d, [kind]: '' }))
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  // A mark tile is this app's own lettering, never a product's artwork (ADR-053),
  // and the shape inside it is drawn here with currentColor strokes only (ADR-054):
  // microphone for hearing, chat bubble for thinking, speaker for speaking.
  const kindGlyph = (kind: string) =>
    kind === 'stt'
      ? [
          <rect key="head" x="4.9" y="1.9" width="2.2" height="4.6" rx="1.1" />,
          <path key="cup" d="M3.6 4.2 v1.4 a2.4 2.4 0 0 0 4.8 0 v-1.4" />,
          <path key="stem" d="M6 8.1 v1.5" />,
          <path key="base" d="M4.6 10 h3" />,
        ]
      : kind === 'llm'
      ? [
          <rect key="bubble" x="2.4" y="2.6" width="7.2" height="5" rx="1.5" />,
          <path key="tail" d="M4.8 7.6 v2.2 h2.2" />,
        ]
      : [
          <path key="stem" d="M2.5 5.7 h1.5 v1.6 h-1.5 z" />,
          <path key="cone" d="M4 5.7 L5.8 3.8 v4.4 L4 8.3 z" />,
          <path key="wave1" d="M7.3 4.9 a2.3 2.3 0 0 1 0 2.6" />,
          <path key="wave2" d="M9.1 3.7 a4.2 4.2 0 0 1 0 5.4" />,
        ]

  const glyphSvg = (kind: string) => (
    <svg className="vf-option-glyph" viewBox="0 0 12 12" aria-hidden="true"
         fill="none" stroke="currentColor" strokeWidth="1.2"
         strokeLinecap="round" strokeLinejoin="round">
      {kindGlyph(kind)}
    </svg>
  )

  // One tool in the row: its name in words, not a two-letter puzzle (ADR-062). The
  // small tags on the button are facts the server already proved — a paid service,
  // an engine already inside this box, something the scan heard answering, or a
  // service this app can bring up in one click. A tool this build has no adapter
  // for stays pressable, because its panel is where that refusal is explained.
  const toolButton = (kind: string, pkey: string, s: SpecEntry) => {
    const row = SCAN_ROW[kind]?.[pkey]
      ? net?.rows.find((r) => r.id === SCAN_ROW[kind][pkey])
      : null
    const wheel = IN_BOX_WHEEL[kind]?.[pkey]
    const oneClick = ONE_CLICK[kind]?.[pkey]
    const open = openTool[kind] === pkey
    // Which tool the category is actually using right now is the server's answer
    // (the selected card), so the row itself says it instead of making the reader
    // line the name up with the default line above.
    const inUse = (cfgs[kind] ?? []).some((c) => c.selected && c.provider_type === pkey)
    return (
      <button key={pkey} type="button" onClick={() => toggleTool(kind, pkey)}
        aria-expanded={open ? 'true' : 'false'}
        aria-controls={`vf-tool-detail-${kind}-${pkey}`}
        className={`vf-tool-btn${open ? ' vf-tool-btn-on' : ''}${ptype === pkey && openStep === kind ? ' vf-tool-btn-picked' : ''}`}>
        {glyphSvg(kind)}
        {s.label}
        {inUse ? <span className="vf-tool-tag vf-tool-tag-ok">the default now</span> : null}
        {!s.local ? <span className="vf-tool-tag">{s.portable ? 'point at a server' : 'paid service'}</span> : null}
        {wheel ? <span className="vf-tool-tag">in this box</span> : null}
        {row?.detected ? <span className="vf-tool-tag vf-tool-tag-ok">heard here</span> : null}
        {oneClick ? <span className="vf-tool-tag">one click</span> : null}
        {s.adapter === 'none' ? <span className="vf-tool-tag vf-tool-tag-warn">not wired yet</span> : null}
      </button>
    )
  }

  // The panel a tool button opens, in flow under the row. Same facts the old list
  // printed and the old hover panel hid — nothing was dropped, and now the panel
  // also carries this tool's own install path, so details and install are one read.
  const toolDetail = (kind: string, pkey: string, s: SpecEntry) => {
    const row = SCAN_ROW[kind]?.[pkey]
      ? net?.rows.find((r) => r.id === SCAN_ROW[kind][pkey])
      : null
    const wheel = IN_BOX_WHEEL[kind]?.[pkey]
    const oneClick = ONE_CLICK[kind]?.[pkey]
    const needs = [...s.required, ...s.optional].filter((f) => !STT_TUNING.has(f) && !TTS_RENDER.has(f))
    const fits = hostableHere(s)
    const noAdapter = s.adapter === 'none'
    return (
      <div id={`vf-tool-detail-${kind}-${pkey}`} className="vf-tool-detail space-y-2">
        <div className="flex items-center gap-2 flex-wrap">
          <span className={`vf-option-mark${ptype === pkey && openStep === kind ? ' vf-option-mark-hi' : ''}`}>
            {glyphSvg(kind)}
            {s.mark ?? pkey.slice(0, 2).toUpperCase()}
          </span>
          <span className="text-sm text-zinc-100">{s.label}</span>
          <button type="button" onClick={() => setOpenTool((o) => ({ ...o, [kind]: '' }))} className="vf-btn text-xs">
            Close
          </button>
        </div>
        <Badge text={s.local
          ? (needs.includes('endpoint')
            ? 'you run it: this machine or your own network'
            : 'runs inside this app')
          : s.portable
            ? 'you point the app at a server — this machine or anywhere else'
            : 'a paid service: you point the app at it'} />
        {/* the hosting verdict is a local question only: a service that answers
            somewhere else gets no verdict printed on its panel at all. And when the
            scan already heard the tool answering HERE, "not verified" would argue
            with the line right under it, so it is left out. */}
        {s.local ? (fits === false ? <Badge text={s.hostable_why ?? 'not hostable on this machine'} tone="warn" />
          : fits === true ? <Badge text="this machine can host it" tone="ok" />
          : row?.detected ? null
          : <Badge text="hosting here not verified" tone="warn" />) : null}
        {row?.detected ? <Badge text="already answering on this machine" tone="ok" />
          : row ? <Badge text={row.detail} tone="warn" />
          : <Badge text={wheel ? 'engine in this box' : 'not scanned here'} tone="warn" />}
        {noAdapter ? <Badge text={s.adapter_why ?? 'no adapter for it in this build yet'} tone="bad" /> : null}
        <div className="text-xs text-zinc-300">
          {s.desc ? s.desc : 'the server carries no description for this tool — its own page below is the source'}
        </div>
        <div className="text-xs text-zinc-400">
          {s.required.length
            ? `what you must give it: ${s.required.map((f) => FIELD_LABEL[f] ?? f).join(', ')}`
            : 'nothing is required to give it'}
          {needs.filter((f) => !s.required.includes(f)).length
            ? ` · what it can also take: ${needs.filter((f) => !s.required.includes(f))
              .map((f) => FIELD_LABEL[f] ?? f).join(', ')}`
            : ''}
        </div>
        {pkey === 'mock' && (
          <div className="text-xs text-zinc-400">
            an offline test engine: it answers with tones rather than real speech or real transcription,
            so you can watch the pipeline wire up with nothing installed — it is not a working voice
          </div>
        )}
        {noAdapter && (
          <div className="text-xs text-zinc-400">
            what this app can honestly say: nothing is wired to it, because this build carries no
            adapter that speaks that service&#39;s own API shape. The button stays so the tool is
            visible; the tools above that do answer it are the ones to pick today.
          </div>
        )}
        {!s.local && !noAdapter && (
          <div className="text-xs text-zinc-400">
            {s.credential_note ?? (s.portable
              ? 'this one is an address you choose: your own server, or a company’s server — either way the address, and any key it asks for, come from whoever runs it'
              : 'the address it answers to and the key come from that service’s own site')}
            {s.default_endpoint ? <> — its own docs state the address {s.default_endpoint}</> : ''}
            {' '}put it in the Endpoint field of the form below this panel, and the key in its credential
            field. The key is encrypted on the server, and no read route sends it back to the browser.
          </div>
        )}
        {/* One verdict per tool, never two that argue with each other: a one-click
            install, or an engine already inside this box, or an address to fill in,
            or a server you have to run yourself. */}
        <div className="vf-stack space-y-2">
          <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">how this app gets it running here</span>
          {oneClick ? installPath(kind, pkey) : null}
          {oneClick && !s.local && (
            <div className="text-xs text-zinc-400">
              or skip this app&rsquo;s installer: if a server that answers that shape is already running
              somewhere, put its address in the Endpoint field of the form below instead — the one-click
              card is only for bringing it up here.
            </div>
          )}
          {wheel && (
            <div className="text-xs text-zinc-400">
              nothing to install — this box already runs {wheel}
              {row && !row.detected
                ? ' (this scan did not find the package; the server’s own install line below does)'
                : ''}
            </div>
          )}
          {!oneClick && !wheel && !s.local && !noAdapter && (
            <div className="text-xs text-zinc-400">
              nothing to install — {s.portable
                ? 'you run this one yourself, or point the app at a company that does'
                : 'the service already exists at that company'}. Fill the form below this panel
              with the address {s.default_endpoint ?? 'the page above names'} and your key, press
              &quot;Add, make default, test&quot;, and the test result prints under this card.
            </div>
          )}
          {!oneClick && !wheel && s.local && pkey !== 'mock' && (
            <div className="text-xs text-zinc-400">
              no one-click for this one — this app does not start it for you. To set it up by hand:
              run it from its own page below, leave it answering at the address its docs state
              ({needs.includes('endpoint') ? 'the Endpoint field takes it' : 'already set'}), and the test
              below this card proves it answers.
            </div>
          )}
          {pkey === 'mock' && (
            <div className="text-xs text-zinc-400">
              nothing to install and nothing to point at — the engine is in this box already, and it is the
              one you press &quot;Set this up and make it the default&quot; for if you only want to watch the
              pipeline wire itself together.
            </div>
          )}
          {row && !row.detected && toolPanel(row)}
          {row?.detected && (
            <div className="text-xs text-zinc-400">
              {row.base_url
                ? <>heard answering at {row.base_url}{row.latency_ms != null ? ` · answered in ${row.latency_ms} ms` : ''}</>
                : <>this box runs it — the package imports here, no address involved</>} — this card can
              use it as it stands
            </div>
          )}
        </div>
        {s.docs?.length || s.os_docs ? (
          <div className="vf-stack space-y-1">
            <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">its own pages</span>
            {(s.docs ?? []).map((d) => (
              <a key={d.url} href={d.url} target="_blank" rel="noreferrer"
                className="block text-xs text-[var(--vf-accent)] underline hover:text-[var(--vf-ink)]">{d.label}</a>
            ))}
            {s.os_docs ? (
              <a href={s.os_docs.url} target="_blank" rel="noreferrer"
                className="block text-xs text-[var(--vf-accent)] underline hover:text-[var(--vf-ink)]">
                {s.os_docs.label}
              </a>
            ) : null}
          </div>
        ) : null}
        <div className="flex items-center gap-2 flex-wrap">
          <button type="button" onClick={() => startOption(kind, pkey)} disabled={noAdapter}
            className="vf-btn disabled:opacity-40 text-sm">
            Set this up and make it the default
          </button>
          {noAdapter
            ? <span className="text-xs text-zinc-400">dead on purpose — nothing in this build speaks this service&#39;s own API yet</span>
            : <span className="text-xs text-zinc-400">opens the form below with this tool picked and its documented address filled; nothing is saved until you press the form&#39;s own button</span>}
        </div>
      </div>
    )
  }

  // The category's row of tools. Nothing here drops a tool — what the mode choice
  // hides is still counted and named by hiddenNote below the row, and what this
  // machine cannot host still says so inside the panel it opens.
  const optionCards = (kind: string) => (
    <div className="space-y-2">
      <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
        the tools for this category — press one and its details, its address and its install card open right here
        <span className="block">the letters on the marks are this app&#39;s own lettering, not the products&#39; artwork</span>
      </div>
      <div className="vf-tool-row">
        {Object.entries(spec[kind] ?? {})
          .filter(([k]) => optionAllows(kind, k))
          .map(([k, s]) => toolButton(kind, k, s))}
      </div>
      {openTool[kind] && spec[kind]?.[openTool[kind]]
        ? toolDetail(kind, openTool[kind], spec[kind][openTool[kind]])
        : <div className="text-xs text-zinc-400">
            no tool open — press one to read what it is, whether this machine can run it, what the scan heard,
            and how this app brings it up here
          </div>}
    </div>
  )

  // Which of the app's one-click options this card may offer. A tool the mode
  // hides above must not offer an install either, or the card would contradict
  // itself (ADR-044's rule, read through ONE_CLICK so the button and the install
  // name the same service ids). Hostability says the same thing here: an option
  // this machine cannot host is not offered for install.
  const installOptions = (kind: string) => {
    const all = inst?.plans[kind] ?? []
    const allowed = new Set<string>()
    Object.entries(spec[kind] ?? {}).forEach(([key, s]) => {
      const svc = ONE_CLICK[kind]?.[key]
      if (svc && modeAllows(kind, s) && hostableHere(s) !== false) allowed.add(svc)
    })
    return all.filter((p) => allowed.has(p.id))
  }

  async function startInstall(p: InstallPlan) {
    if (!confirmed[p.id]) return
    setBusy(`installing ${p.label}…`)
    try {
      await api.installs.run(p.id)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  // The install path of one tool, inside that tool's panel. Nothing runs from
  // reading it: the button is dead until the checkbox on the card itself is
  // ticked, and "installed" is only ever the server's own record of a service
  // that answered its own check. ADR-043's panels, the same ones the AI Providers
  // page renders — the wizard writes no command, image name, port or status here.
  const installPath = (kind: string, pkey: string) => {
    const svc = ONE_CLICK[kind]?.[pkey]
    if (!svc) return null
    const plan = installOptions(kind).find((p) => p.id === svc)
    if (!plan) {
      if ((inst?.plans[kind] ?? []).some((p) => p.id === svc)) {
        return (
          <div className="vf-warnbox">
            this app can one-click-install {svc}, but not under the mode you chose — switch the
            &quot;how you want to run it&quot; choice above and this card appears.
          </div>
        )
      }
      return instNote ? <div className="vf-warnbox">{instNote}</div> : null
    }
    const running = Object.entries(jobs).filter(([, j]) => j.kind === kind)
    return (
      <div className="space-y-2">
        <div className="text-xs text-zinc-400">
          one click from this page — {plan.label}: {MODE_LINE[plan.mode] ?? plan.mode}
        </div>
        {confirmCard(plan)}
        <div className="flex items-center gap-2 flex-wrap">
          <label className="text-xs text-zinc-400 flex items-center gap-1">
            <input type="checkbox" checked={confirmed[plan.id] ?? false}
              onChange={(e) => setConfirmed((c) => ({ ...c, [plan.id]: e.target.checked }))} />
            I confirmed the command on the card above
          </label>
          <button type="button" onClick={() => startInstall(plan)} disabled={!confirmed[plan.id]}
            className="vf-btn disabled:opacity-40 text-sm">
            Install
          </button>
        </div>
        {running.length ? running.map(([id, job]) => jobCard(id, job)) : (
          <div className="text-xs text-zinc-400">
            nothing started from this card yet — pressing Install starts the ONE service on the card
            above, and its progress appears here only once the app recorded a job for it.
          </div>
        )}
      </div>
    )
  }

  // The default of a category is the setup the server has SELECTED (POST
  // /providers/configs/{kind}/{id}/select). Every conversation that starts after
  // the switch uses it. This line used to exist for one thing only — the language
  // model's model name — which is why the maintainer could not find where to set the
  // speech and voice defaults. All three cards print it now, and all three can
  // change it.
  const defaultRow = (kind: string) => {
    const list = cfgs[kind] ?? []
    const sel = list.find((c) => c.selected)
    const eng = kind === 'stt' ? sys?.stt?.engine : kind === 'tts' ? sys?.tts?.engine : null
    const chosen = defaultPick[kind] ?? ''
    return (
      <div className="vf-card-hi space-y-2">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
          the default for this category — what every conversation that starts from here uses
        </div>
        {sel
          ? <Badge text={`in use: ${sel.name}`} tone="ok" />
          : eng
            ? <Badge text={`in use: the deploy default (${eng}) — no saved card names it yet`} tone="ok" />
            : <Badge text="nothing in use yet" tone="warn" />}
        {sel ? <div className="text-xs text-zinc-400">{cardFields(sel)}</div> : null}
        {list.length > 1 ? (
          <div className="flex items-center gap-2 flex-wrap">
            <label className="flex items-center gap-1 text-xs">
              <span className="text-zinc-400">switch to</span>
              <select
                value={chosen}
                onChange={(e) => setDefaultPick((d) => ({ ...d, [kind]: e.target.value }))}
                className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
              >
                <option value="">one of your saved setups…</option>
                {list.map((c) => (
                  <option key={c.id} value={c.id}>{c.name}{c.selected ? ' — in use now' : ''}</option>
                ))}
              </select>
            </label>
            <button type="button" onClick={() => makeDefault(kind)}
              disabled={!chosen || chosen === sel?.id} className="vf-btn disabled:opacity-40 text-sm">
              Make it the default
            </button>
            {chosen && chosen === sel?.id
              ? <span className="text-xs text-zinc-400">that one is already in use</span>
              : <span className="text-xs text-zinc-400">changes only this category; the server keeps every setup you have saved</span>}
          </div>
        ) : list.length === 1 ? (
          <div className="text-xs text-zinc-400">
            one setup saved here, and it is the one in use. Add a second one below and this line grows a
            switch you can move back and forth.
          </div>
        ) : (
          <div className="text-xs text-zinc-400">
            {eng
              ? 'no saved card to switch between — the deploy default above comes from the server environment, not from a card on this page. Press a tool below to save a named card you can switch back to.'
              : 'nothing saved here yet. Press a tool below, then the form’s “Add, make default, test” button — that is what gives this category a default, and this line is where you change it later.'}
          </div>
        )}
        {kind === 'llm' ? modelDefaultRow() : null}
        {kind === 'tts' ? styleRow() : null}
      </div>
    )
  }

  // Underneath the language model card sits a second default: which model the service
  // that is in use answers with. The names come from that service itself (its own list
  // route) or from the scan that already heard it answering — never typed in here.
  const modelDefaultRow = () => (
    <>
      <div className="vf-rule" />
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
          the model the default answers with
        </span>
        <button type="button" onClick={listModels} className="vf-btn text-xs">
          List the models the default service offers
        </button>
        <select
          aria-label="the model the default answers with"
          onChange={(e) => pickModel(e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
        >
          <option value="">which model the default uses…</option>
          {llmModels.map((m) => {
            const size = m.size_bytes != null ? ` — ${(m.size_bytes / 1e9).toFixed(1)} GB` : ''
            const tools = m.supports_tools ? ' · can call tools' : m.supports_tools === false ? ' · text only' : ''
            return <option key={m.id} value={m.id}>{m.id}{size}{tools}</option>
          })}
        </select>
        {llmScan ? (
          <span className="text-xs text-zinc-400">
            the scan already heard a language service answering with {(llmScan.models ?? []).join(', ')}
            — you can pick one of those without guessing a name
          </span>
        ) : (
          <span className="text-xs text-zinc-400">
            a local model needs an address it answers to; the list above comes from the service that is
            the default now
          </span>
        )}
      </div>
      {modelsNote && <p className="text-xs text-[var(--vf-warn)]">{modelsNote}</p>}
    </>
  )

  const styleRow = () => (
    <div className="flex items-center gap-2 flex-wrap">
      <label className="flex items-center gap-1 text-xs">
        <span className="text-zinc-400">speaking style of whichever voice is the default</span>
        <select
          value={styleChoice}
          onChange={(e) => setStyleChoice(e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs"
        >
          <option value="natural">Natural — everyday, calm</option>
          <option value="expressive">Expressive — laughs, pauses, emphasis</option>
          <option value="professional">Professional — steady, formal</option>
        </select>
      </label>
      <button type="button" onClick={saveStyle} className="vf-btn text-xs">Save style</button>
      <NavLink to="/speech" className="vf-link-line text-xs text-zinc-400 hover:text-zinc-200">
        the Speech page has the per-voice details →
      </NavLink>
    </div>
  )

  // Honest about what the choice hides: counted, named, and switchable.
  const hiddenNote = (_kind: string) => {
    const hidden = Object.entries(spec[_kind] ?? {}).filter(([, s]) => !modeAllows(_kind, s))
    if (!hidden.length) return null
    const other = mode === 'local' ? 'hosted' : 'local'
    const n = hidden.length
    const list = hidden.map(([, s]) => s.label).join(', ')
    return (
      <div className="vf-warnbox">
        {`${n} more tool${n === 1 ? '' : 's'} belong${n === 1 ? 's' : ''} to the other choice (${MODE_LABEL[other]}): `}
        {list}
        {'. Switch the radio above to show them; nothing is hidden from the app, only on this page.'}
      </div>
    )
  }

  // The other reason a tool disappears in Local AI: its own documentation puts
  // it on an operating system this machine is not running. Named, counted, and
  // switchable like the mode count above — the app keeps the tool either way.
  const hostableNote = (_kind: string) => {
    if (mode !== 'local') return null
    const out = Object.entries(spec[_kind] ?? {})
      .filter(([, s]) => modeAllows(_kind, s) && hostableHere(s) === false)
    if (!out.length) return null
    const n = out.length
    const list = out.map(([, s]) => `${s.label} — ${s.hostable_why ?? 'this machine did not confirm it'}`).join('; ')
    return (
      <div className="vf-warnbox">
        {`${n} more tool${n === 1 ? '' : 's'} run${n === 1 ? 's' : ''} locally in name only: `}
        {list}
        {'. The panel above names what this machine reports about itself; switch the "how you want to run' +
          ' it" radio to Hosted AI (or a mixture) to see the services that answer over the internet. The' +
          ' app still keeps these tools — only this page leaves them out.'}
      </div>
    )
  }

  // What this machine can run: verdict first, then the evidence behind it (CPU,
  // accelerator, memory), in plain words. Every number comes from the server's
  // report; a gap says unknown instead of showing zero, and the sizing table is
  // named as an estimate. The card recommends a size, never a download.
  const hwCard = () => {
    if (!hw) return hwNote ? <div className="vf-warnbox">{hwNote}</div> : null
    const facts = hw.hardware ?? {}
    const advice = hw.advice ?? []
    const fits = hw.fits ?? []
    const sizing = hw.sizing ?? {}
    const verdictChip = (v: string | undefined) =>
      v === 'fits' ? 'ok' : v === 'tight' ? 'warn' : v === 'will not fit' ? 'bad' : 'warn'
    const verdictWords = (v: string | undefined) =>
      v === 'fits' ? 'runs with room to spare' : v === 'tight' ? 'fits tightly'
        : v === 'will not fit' ? 'does not fit' : 'unknown'
    const head = advice.find((line) => line.startsWith('biggest model class'))
    const rest = advice.filter((line) => line !== head)
    const one = (x: number | null | undefined) =>
      x == null ? null : Math.round((x as number) * 10) / 10
    const unknowns = [...(facts.unknown ?? []),
      ...(facts.gpu_query_note ? [facts.gpu_query_note] : [])]
    return (
      <div className="space-y-2">
        <div className="text-sm text-zinc-200">
          {head ? head : <>Nothing here is confirmed to fit: no memory number answered, so
            nothing can be sized. Pick by hand, and the test card at the bottom tells you what
            actually answers.</>}
        </div>
        <div className="vf-grid gap-3 grid-cols-2">
          <div className="vf-stack space-y-1">
            {fits.map((f) => (
              <div key={f.id ?? f.label} className="vf-stack space-y-1">
                <Badge tone={verdictChip(f.verdict)}
                  text={`${f.label}: ${verdictWords(f.verdict)}`} />
                <div className="text-xs text-zinc-400">
                  {f.weights_gb_q4_k_m != null
                    ? `${f.weights_gb_q4_k_m} GB of weights at Q4_K_M` : 'weight unknown'}
                  {f.headroom_gb != null
                    ? `, about ${one(f.headroom_gb)} GB of room here` : ', room unknown'}
                  {f.verdict !== 'fits' && f.why ? ` — ${f.why}` : ''}
                </div>
              </div>
            ))}
          </div>
          <div className="vf-stack space-y-1">
            <div className="vf-kv gap-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">processor</span>
              <span>{facts.cpu_label ?? 'unknown'} ·{' '}
                {facts.logical_cpus != null ? `${facts.logical_cpus} logical CPUs` : 'CPUs unknown'}</span>
              <span className="text-xs text-[var(--vf-ink-dim)]">from: {facts.cpu_label_source ?? 'unknown'}</span>
            </div>
            <div className="vf-kv gap-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">graphics memory</span>
              <span>{facts.gpu_names?.length ? facts.gpu_names![0] : 'none found'}
                {facts.gpu_dedicated_gb != null
                  ? ` · ${one(facts.gpu_dedicated_gb)} GB of its own` : ''}</span>
              <span className="text-xs text-[var(--vf-ink-dim)]">from: {facts.gpu_source ?? 'unknown'}</span>
            </div>
            <div className="vf-kv gap-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">memory</span>
              <span>{facts.memory_gb != null
                ? `${facts.memory_gb} GB usable${facts.memory_total_gb != null
                  ? ` of ${facts.memory_total_gb} GB total` : ''}` : 'unknown'}</span>
              <span className="text-xs text-[var(--vf-ink-dim)]">from: {facts.memory_source ?? 'unknown'}</span>
            </div>
          </div>
        </div>
        {rest.length ? (
          <div className="vf-stack space-y-1">
            <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
              what to do on this machine</span>
            {rest.map((line, i) => (
              <div key={i} className="text-xs text-zinc-300">{line}</div>
            ))}
          </div>
        ) : null}
        {sizing.estimate && (
          <div className="vf-warnbox">
            the sizes above are an estimate: {sizing.why_estimate} · it assumes{' '}
            {Object.entries(sizing.bytes_per_param ?? {})
              .map(([k, v]) => `${k} = ${v} bytes per parameter`).join(', ')}
            {' '}and {String(sizing.overhead_gb)} GB of working room
          </div>
        )}
        {unknowns.length ? (
          <div className="vf-warnbox">not known about this machine: {unknowns.join(' · ')} —
            {' '}nothing is invented for them.</div>
        ) : null}
        {(hw.not_measured ?? []).length ? (
          <div className="vf-warnbox">{(hw.not_measured ?? []).join(' · ')}</div>
        ) : null}
        <div className="text-xs text-zinc-400">
          this fold reads what this machine reports about itself, which takes a couple of
          seconds; nothing here times how fast a model answers — that is what the test card
          measures. The recommendation is a size, never a download.
        </div>
      </div>
    )
  }

  const tuningOffered = (kind: string): boolean => {
    const s = spec[kind]?.[ptype]
    return Boolean(s) && (s.optional ?? []).some((f: string) => STT_TUNING.has(f))
  }
  const renderOffered = (kind: string): boolean => {
    const s = spec[kind]?.[ptype]
    return Boolean(s) && (s.optional ?? []).some((f: string) => TTS_RENDER.has(f))
  }

  const skipStep = useCallback((step: string) => {
    const skipped = JSON.parse(localStorage.getItem('vf_setup_skipped') ?? '[]') as string[]
    if (!skipped.includes(step)) skipped.push(step)
    localStorage.setItem('vf_setup_skipped', JSON.stringify(skipped))
    setOpenStep(null)
  }, [])

  const saveMode = useCallback((m: string) => {
    localStorage.setItem('vf_setup_mode', m)
    setMode(m)
  }, [])

  const beginStep = useCallback((kind: string) => {
    const allowed = Object.entries(spec[kind] ?? {}).filter(([k]) => optionAllows(kind, k))
    const heard = allowed.find(([k]) => net?.rows?.some((r) => r.detected && r.id === SCAN_ROW[kind]?.[k]))
    const chosen = heard?.[0] ?? allowed.find(([k]) => k !== 'mock')?.[0] ?? allowed[0]?.[0] ?? ''
    setPtype(chosen)
    setOpenTool((o) => ({ ...o, [kind]: chosen }))
    setOpenStep(kind)
    const s = chosen ? spec[kind]?.[chosen] : undefined
    setNewFields(seedFields(s))
    setNewKey('')
  }, [spec, mode, net])

  async function connectStep(kind: string) {
    if (!ptype) return
    setBusy(`adding ${kind}…`)
    try {
      const label = spec[kind]?.[ptype]?.label ?? ptype
      const body: Record<string, unknown> = { provider_type: ptype, name: cardName(label) }
      for (const [k, v] of Object.entries(newFields)) if (v !== '') body[k] = v
      if (newKey) body.api_key = newKey
      const made = await api.providerCfg.add(kind, body)
      await api.providerCfg.select(kind, made.id)
      setBusy(`testing ${made.name}…`)
      const report = await api.providerCfg.test(kind, made.id)
      if (kind === 'tts' && styleChoice) await api.speech.set(styleChoice, '')
      setTestAll((m) => ({ ...m, [kind]: report.ok ? 'ok' : 'failed' }))
      setErr(null)
      setOpenStep(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function runAllTests() {
    setBusy('running the tests…')
    try {
      const out: Record<string, string> = {}
      for (const kind of ['stt', 'llm', 'tts']) {
        const c = cfgs[kind].find((x) => x.selected)
        if (!c) {
          const eng = kind === 'stt' ? sys?.stt?.engine : kind === 'tts' ? sys?.tts?.engine : null
          out[kind] = eng ? `no card to test — deploy default runs (${eng})` : 'nothing set up'
          continue
        }
        const r = await api.providerCfg.test(kind, c.id)
        out[kind] = r.ok ? `ok in ${r.latency_ms ?? '?'} ms` : 'failed'
      }
      setTestAll(out)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function saveStyle() {
    try {
      await api.speech.set(styleChoice, '')
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }

  const stt = statusOf(cfgs, 'stt', sys)
  const llm = statusOf(cfgs, 'llm', sys)
  const tts = statusOf(cfgs, 'tts', sys)
  const STATUS: Record<string, { text: string; tone?: 'ok' | 'warn' }> = { stt, llm, tts }
  const allOk = [stt, llm, tts].every((s) => s.tone === 'ok')
  const ready = [stt, llm, tts].filter((s) => s.tone === 'ok').length
  const skipped = JSON.parse(localStorage.getItem('vf_setup_skipped') ?? '[]') as string[]
  const scanRows = (kind: string) => net ? net.rows.filter((r) => r.kind === kind).map(rowCard) : null
  const llmScan = (() => {
    if (!net) return null
    const hit = net.rows.find((r) => r.kind === 'llm' && r.detected)
    return hit && hit.models?.length ? hit : null
  })()

  // One category card: what it is, its default, and its tools. This is the whole
  // page — there is no fourth card above the fold. The per-category class is the
  // left rule and wash that tells the three apart at a glance; the title, the
  // mark tile and the words below say the same thing, so the colour is a second
  // signal and never the only one (ADR-064).
  const categoryCard = (kind: string, extra: () => any) => (
    <section className={`vf-card vf-card-cat-${kind} space-y-3`}>
      <div className="vf-cat-head">
        <span className="vf-option-mark">
          {glyphSvg(kind)}
          {CAT[kind].mark}
        </span>
        <h2 className="text-base font-semibold text-zinc-100">{CAT[kind].title}</h2>
        <Badge text={STATUS[kind].text} tone={STATUS[kind].tone} />
        {skipped.includes(kind) ? <Badge text="skipped — you can set it up later" tone="warn" /> : null}
      </div>
      <p className="text-xs text-zinc-400">{CAT[kind].what}</p>
      {extra()}
    </section>
  )

  // Names the Model/Voice dropdowns offer. Two sources, both the server's: what a
  // service on this machine reports answering right now, and what the preset
  // table documents for the tool chosen above (ADR-052 — a first-time user should
  // never have to guess an id). The page names none of them itself.
  const liveModels = (kind: string): NamedOption[] =>
    kind === 'llm' ? llmModels.map((m) => ({ id: m.id, note: 'the selected service lists it now' })) : []
  const liveVoices = (kind: string): NamedOption[] =>
    kind === 'tts' ? [
      // Answered just now, for the tool the form is filling in — first, because it
      // is the freshest answer and it is the one the fields above were typed for.
      ...(probeVoices[ptype] ?? []),
      ...(net?.rows ?? [])
        .filter((r) => r.kind === 'tts' && r.voices?.length)
        .flatMap((r) => (r.voices ?? []).map((v) => ({ id: v, note: `the ${ROW_LABEL[r.id] ?? r.id} server here reports it` }))),
    ] : []
  // What the preset table documents as voices for the tool the form names: weights
  // already sitting on this machine, weights that tool can go and get, and the ids
  // its own documentation names. The page adds no name of its own.
  const documentedVoices = (p: string): NamedOption[] => {
    const group = (presets?.tts as unknown as Record<string, unknown> | undefined)?.[p]
    if (!group) return []
    if (Array.isArray(group)) {
      return (group as VoicePreset[]).map((v) => ({
        id: v.id,
        note: [v.language, v.desc].filter(Boolean).join(' — ') || 'this tool documents it',
      }))
    }
    const g = group as { present?: { id: string }[]; upstream?: VoicePreset[] }
    return [
      ...(g.present ?? []).map((v) => ({ id: v.id, note: 'a weight already on this machine' })),
      ...(g.upstream ?? []).map((v) => ({ id: v.id, note: v.language ? `a weight this tool can download — ${v.language}` : 'a weight this tool can download' })),
    ]
  }
  const optionNames = (kind: string, field: string): NamedOption[] => {
    const doc = field === 'voice'
      ? [...(presets?.voices?.[ptype] ?? []), ...documentedVoices(ptype)]
      : kind === 'stt' ? presets?.stt_models?.[ptype] ?? [] : presets?.models?.[ptype] ?? []
    const live = field === 'model' ? liveModels(kind) : liveVoices(kind)
    const merged: NamedOption[] = []
    for (const o of [...live, ...doc]) {
      if (!merged.some((m) => m.id === o.id)) merged.push(o)
    }
    return merged
  }

  // Must be a plain per-render closure: useCallback froze the FIRST render's
  // openStep (null), so every category opened the speech-to-text form with an empty
  // provider dropdown — observed when clicking "Set up the language model".
  const stepForm = (kind: string) => {
    // The tool picked above decides the fields and whether a key is asked for at
    // all: a service you run yourself needs no key here, a paid one does. Named
    // `picked` because the map callbacks below use `s` for the spec entry.
    const picked = spec[kind]?.[ptype]
    return (
      <div className="rounded-md border border-zinc-700 bg-zinc-950 p-3 space-y-3">
        <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
          New {kind === 'stt' ? 'speech-to-text' : kind === 'llm' ? 'language model' : 'text-to-speech'} setup
        </div>
        <select
          aria-label="which provider to set up"
          value={ptype}
          onChange={(e) => setPtype(e.target.value)}
          className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
        >
          {Object.entries(spec[kind] ?? {})
            .filter(([k]) => optionAllows(kind, k))
            .map(([k, s]) => (
              <option key={k} value={k}>{s.label}</option>
            ))}
        </select>
        <div className="text-xs text-zinc-400">
          {`these are the tools your choice above allows (${Object.entries(spec[kind] ?? {}).filter(([k]) => optionAllows(kind, k)).length} of ${Object.keys(spec[kind] ?? {}).length} for this category) — press the tool above for the one you want, then fill only the fields it actually needs`}
        </div>
        {fieldsOf(kind).map((f) => {
          const opts = ['model', 'voice'].includes(f) ? optionNames(kind, f) : []
          const typed = newFields[f] ?? ''
          // the row this voice text refers to, however this tool spells it (ADR-065)
          const spell = f === 'voice' && opts.length ? voiceChoice(opts, typed) : null
          return (
          <div key={f} className="space-y-1">
            {['model', 'voice'].includes(f) && opts.length ? (
              <label className="block flex items-center gap-2 text-xs">
                <span className="text-zinc-400">{FIELD_LABEL[f] ?? f}
                  <span className="block text-[var(--vf-ink-dim)] text-xs">
                    from what this machine answers now and what its documentation names — pick one, or type your own below
                  </span>
                </span>
                <select
                  value={f === 'voice' ? (spell ?? '') : typed}
                  onChange={(e) => setNewFields((s) => ({ ...s, [f]: e.target.value }))}
                  className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                >
                  {opts.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.is_default ? `${o.id} — the documented default`
                       : o.deprecated ? `${o.id} — deprecated on its page`
                       : o.note ? `${o.id} — ${o.note}` : o.id}
                    </option>
                  ))}
                </select>
                <input
                  value={typed}
                  onChange={(e) => setNewFields((s) => ({ ...s, [f]: e.target.value }))}
                  className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                />
              </label>
            ) : (
              <label className="block flex items-center gap-2 text-xs">
                <span className="text-zinc-400">{FIELD_LABEL[f] ?? f}
                  {f === 'speed' ? (
                    <span className="block text-[var(--vf-ink-dim)] text-xs">
                      how fast it speaks; 1 is its normal pace — the form starts there so a blank box is never a guess
                    </span>
                  ) : null}
                </span>
                <input
                  type={f === 'speed' ? 'number' : 'text'}
                  {...(f === 'speed' ? { min: 0.25, max: 4, step: 0.05 } : {})}
                  value={typed}
                  onChange={(e) => setNewFields((s) => ({ ...s, [f]: e.target.value }))}
                  onBlur={f === 'endpoint' && kind === 'tts' ? () => {
                    // The address was being typed; now that it stopped moving, ask
                    // that service for its voices instead of waiting for a reload.
                    probedFor.current = ''
                    askVoices()
                  } : undefined}
                  className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
                />
              </label>
            )}
            {kind === 'tts' && f === 'voice' && (probeBusy || probeNote || !optionNames('tts', 'voice').length) ? (
              <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                <span>{probeBusy ?? probeNote ?? 'nothing on this machine named a voice for this tool yet'}</span>
                {probeBusy ? null : (
                  <button
                    type="button"
                    className="vf-btn text-xs"
                    onClick={() => { probedFor.current = ''; askVoices() }}
                  >ask this tool directly</button>
                )}
              </div>
            ) : null}
            {spell && spell !== typed ? (
              <div className="flex items-center gap-2 text-xs text-[var(--vf-ink-dim)]">
                <span>{`you typed "${typed}"; this tool lists the same voice as "${spell}" — press use to take the spelling it answers to`}</span>
                <button type="button" className="vf-btn text-xs" onClick={() => setNewFields((s) => ({ ...s, [f]: spell }))}>{`use "${spell}"`}</button>
              </div>
            ) : null}
            {kind === 'tts' && f === 'voice' ? (
              <div className="text-xs text-[var(--vf-ink-dim)]">
                {presets ? weightHint(ptype, typed, presets.tts, newFields.voice_dir ?? '') : ''}
              </div>
            ) : null}
          </div>
          )
        })}
        {tuningOffered(kind) && (
          <div className="text-xs text-zinc-400">
            The recogniser&rsquo;s decoding dials (voice-activity filter, the thresholds that drop
            invented speech, decoding beams, minimum clip length) are left at their shipped values
            here. Change them on the AI Providers page only if the recogniser writes words you never said.
          </div>
        )}
        {renderOffered(kind) && (
          <div className="text-xs text-zinc-400">
            The voice&rsquo;s render dials (generation steps, sample seed, the beat left after each
            sentence) are left at the engine&rsquo;s own values here. Tune them on the AI Providers
            page if the voice comes out choppy or the beats between sentences feel wrong.
          </div>
        )}
        {picked && !picked.local && (
          <label className="block flex items-center gap-2 text-xs">
            <span className="text-zinc-400">API key (some services need none)</span>
            <input
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              className="bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1 text-xs w-64"
            />
          </label>
        )}
        {picked ? (
          <div className="text-xs text-zinc-400">
            this saves one card named &ldquo;{cardName(picked.label)}&rdquo;, makes it the default for this
            category and runs the test on it. The name is the tool&rsquo;s own label, less the punctuation
            the server&rsquo;s name rule refuses.
          </div>
        ) : null}
        <div className="flex items-center gap-2 flex-wrap">
          <button type="button" onClick={() => connectStep(kind)} disabled={!ptype} className="vf-btn disabled:opacity-40 text-sm">
            Add, make default, test
          </button>
          <button type="button" onClick={() => skipStep(kind)} className="vf-btn text-xs">
            Skip this category
          </button>
          <NavLink to="/providers" className="vf-link-line text-xs text-zinc-400 hover:text-zinc-200">
            Prefer the full control center? Open AI Providers →
          </NavLink>
        </div>
      </div>
    )
  }

  // A fold: the reference material that used to be cards on this page. Closed by
  // default, opened by a press, and everything inside it is still the server's.
  const fold = (title: string, body: () => any) => (
    <details className="vf-fold">
      <summary>{title}</summary>
      <div className="vf-fold-body space-y-3">{body()}</div>
    </details>
  )

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero space-y-2">
        <div className="flex items-center gap-3 flex-wrap">
          <h1 className="text-2xl font-semibold text-zinc-100">Get started</h1>
          <img
            src="/brand/logo-384.png"
            alt="the LocFinch logo: a finch perched on a microphone inside a waveform ring, above the wordmark LocFinch"
            className="vf-brand"
          />
        </div>
        <p className="text-sm text-zinc-400">
          A conversation needs three services, so this page is three cards. Each one names the default
          that category is using right now, lets you change it, and opens a panel per tool with that
          tool&#39;s details and how this app gets it running here. Nothing is simulated: every status is
          a real test of a real service, and your picks are saved — leave and come back at any time.
        </p>
        <div className="flex items-center gap-2 flex-wrap">
          <Badge text={`listening: ${stt.text}`} tone={stt.tone} />
          <Badge text={`thinking: ${llm.text}`} tone={llm.tone} />
          <Badge text={`speaking: ${tts.text}`} tone={tts.tone} />
          {net ? <Badge text={`${net.scan.detected} of ${net.scan.total} services answered on this network`} tone="ok" /> :
            <Badge text="network scan unavailable" tone="warn" />}
        </div>
      </div>
      {err && <p className="text-sm text-[var(--vf-err)]">{err}</p>}
      {busy && <p className="text-xs text-[var(--vf-warn)]">working: {busy}…</p>}
      {netNote && <div className="vf-warnbox">{netNote}</div>}

      <div className="vf-card space-y-2">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-sm text-zinc-100">How you want to run it</span>
          {mode ? <Badge text={MODE_LABEL[mode] ?? mode} tone="ok" /> : <Badge text="not chosen yet — every tool is on offer" tone="warn" />}
        </div>
        <p className="text-xs text-zinc-400">
          This decides which tools the three cards below show: Local AI hides the ones that only work by
          pointing at an address somewhere else, Hosted AI hides the ones that would have to be installed
          on this machine, a mixture shows both. Only this page changes — the app itself keeps everything,
          and anything hidden here is counted on screen so you can switch back. Your pick is saved in this
          browser.
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          {Object.keys(MODE_LABEL).map((m) => (
            <label key={m} className="flex items-center gap-1 text-sm">
              <input type="radio" checked={mode === m} onChange={() => saveMode(m)} />
              {MODE_LABEL[m]}
            </label>
          ))}
        </div>
      </div>

      {categoryCard('stt', () => (
        <>
          {defaultRow('stt')}
          {optionCards('stt')}
          {hiddenNote('stt')}
          {hostableNote('stt')}
          {openStep === 'stt' && stepForm('stt')}
          {!cfgs.stt.some((c) => c.selected) && openStep !== 'stt' && !skipped.includes('stt') && (
            <button type="button" onClick={() => beginStep('stt')} className="vf-btn text-xs">
              {CAT.stt.setup}
            </button>
          )}
          {net && !net.rows.some((r) => r.kind === 'stt' && r.detected) && (
            <div className="text-xs text-zinc-400">
              Nothing speech-related answered on this network — the &quot;get this tool&quot; panel in each
              tool above shows exactly how to run one.
            </div>
          )}
        </>
      ))}

      {categoryCard('llm', () => (
        <>
          {defaultRow('llm')}
          {optionCards('llm')}
          {hiddenNote('llm')}
          {hostableNote('llm')}
          {openStep === 'llm' && stepForm('llm')}
          {!cfgs.llm.some((c) => c.selected) && openStep !== 'llm' && !skipped.includes('llm') && (
            <button type="button" onClick={() => beginStep('llm')} className="vf-btn text-xs">
              {CAT.llm.setup}
            </button>
          )}
        </>
      ))}

      {categoryCard('tts', () => (
        <>
          {defaultRow('tts')}
          {optionCards('tts')}
          {hiddenNote('tts')}
          {hostableNote('tts')}
          {openStep === 'tts' && stepForm('tts')}
          {!cfgs.tts.some((c) => c.selected) && openStep !== 'tts' && !skipped.includes('tts') && (
            <button type="button" onClick={() => beginStep('tts')} className="vf-btn text-xs">
              {CAT.tts.setup}
            </button>
          )}
        </>
      ))}

      <div className="vf-card space-y-2">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-sm text-zinc-100">Check it and talk</span>
          {allOk ? <Badge text="all three answer — ready for a conversation" tone="ok" /> :
            <Badge text={`${ready} of 3 services answer`} tone={ready ? 'warn' : undefined} />}
          {sessionsCount > 0 ? <Badge text={`you have started ${sessionsCount} conversation(s)`} tone="ok" /> :
            <Badge text="no conversation started yet" tone="warn" />}
        </div>
        {Object.entries(testAll).map((([k, v]) => (
          <div key={k} className="text-xs text-zinc-400">
            {k === 'stt' ? 'speech recognition' : k === 'llm' ? 'language model' : 'voice'}: {v}
          </div>
        )))}
        <div className="flex items-center gap-2 flex-wrap">
          <button type="button" onClick={runAllTests}
            disabled={allOk && Object.keys(testAll).length > 0}
            className="vf-btn disabled:opacity-40 text-sm">
            Test the three defaults now
          </button>
          <NavLink to="/voice" className="vf-btn text-sm" title="Voice Studio">
            Open the Voice Studio →
          </NavLink>
        </div>
        <p className="text-xs text-zinc-400">
          Open the Voice Studio, start a session, allow the microphone, and simply talk. With a voice
          service connected, the answer comes out loud; without one it appears on the screen.
        </p>
      </div>

      {fold('Keeping this private (the admin token)', () => (
        <>
          {sys?.auth === 'token'
            ? <Badge text={sys.auth_source === 'generated'
              ? 'this server generated its own admin token on its first run and asks for it on every call'
              : 'this server asks for a bearer token on every call'} tone="ok" />
            : sys?.auth === 'dev'
              ? <Badge text="open by request: LF_ALLOW_UNAUTHENTICATED means this server's admin API is unauthenticated" tone="warn" />
              : <Badge text="server status unavailable — auth mode unknown here" tone="warn" />}
          <p className="text-sm text-zinc-300">
            One shared token authorises every /api/v1 route and the live control socket. A server
            started without LF_ADMIN_TOKEN no longer runs open: it generates a token on its first
            run, keeps it in a file named admin_token inside its data folder, reuses it on every
            restart and asks for it on every call. Running with no token at all is now something
            you have to ask for by name — LF_ALLOW_UNAUTHENTICATED=true, which is what dev mode
            means here. The port is reachable from other devices on your network by default, so
            that token is the lock on the whole box: whoever holds it can change providers, read
            conversation history and call services in your home.
          </p>
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Setting it (five steps)</div>
            <div className="vf-stack space-y-1">
              <div className="text-xs text-zinc-400">
                1 — find out what this box already uses: python -m app.admin_token --show prints the token
                in force (inside a container, run the same command in that container).
                python -m app.admin_token --rotate writes a new one into the admin_token file in the data
                folder. Either way the server has to restart to pick up a change.
              </div>
              <div className="text-xs text-zinc-400">
                2 — or make a fresh token yourself in any shell: python -c &quot;import secrets; print(secrets.token_urlsafe(32))&quot;
              </div>
              <div className="text-xs text-zinc-400">
                3 — hand it to the server before launching it, either way:
                <span className="block">
                  in the shell that starts it (PowerShell): $env:LF_ADMIN_TOKEN = &quot;&lt;your token&gt;&quot; and then
                  start the app — a variable set this way wins over the data-folder file, and the server
                  then does not write that file at all
                </span>
                <span className="block">
                  or in a plain-text file named .env kept in the folder you launch from (the repo root
                  when you start it with --app-dir backend, backend/.env if you launch from inside backend),
                  holding the line LF_ADMIN_TOKEN=&lt;your token&gt;. The app reads exactly one .env, the one
                  beside the running process; .env.example in the repo root is a template you copy from,
                  never read on its own.
                </span>
              </div>
              <div className="text-xs text-zinc-400">
                4 — send that token from the browser once: open the home page of this app and paste it into
                the unlock card, or run localStorage.setItem(&#39;vf_admin_token&#39;, &#39;&lt;your token&gt;&#39;) in the
                developer console and reload. Every request the pages make carries it, and the value stays
                in this browser.
              </div>
              <div className="text-xs text-zinc-400">
                5 — a wrong or missing token is refused (401) and the pages say what happened; nothing is
                half-applied. Changing the token means restarting the server and re-pasting it in the browser.
              </div>
            </div>
          </div>
          <div className="vf-warnbox">
            What the token never is: no read route echoes it back — not even the one this server
            generated for itself — it is kept out of log lines, and the status route says only
            &quot;token&quot; or &quot;dev&quot; plus where the token came from.
          </div>
          <NavLink to="/providers" className="text-xs text-zinc-400 hover:text-zinc-200">
            Keys the services themselves need (a provider's own credential) are entered on the AI Providers
            page →
          </NavLink>
        </>
      ))}

      {fold('What this machine can run (the hardware report)', () => hwCard())}

      {fold('What the network scan heard on this machine', () => (
        <>
          <div className="text-xs text-zinc-400">
            {net
              ? `read from this machine ${net.scan.scanned_at} — ${net.scan.detected} of ${net.scan.total} services answered within ${net.scan.timeout_s} s. Read-only: the scan never changes any configuration.`
              : 'the scan did not answer, so nothing below claims anything was detected.'}
          </div>
          {scanRows('stt')}
          {scanRows('llm')}
          {scanRows('tts')}
        </>
      ))}

      {fold('The voice and model names this machine can answer to', () => (
        presets ? (
          <>
            <div className="vf-stack space-y-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">voices you can name right now</span>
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
                  <span className="text-zinc-400">{p.desc} · {p.language} — a download away, not on disk yet</span>
                </div>
              ))}
              {presets.tts.goldfinch.map((g) => (
                <div key={g.id} className="vf-field">
                  <span className="font-mono">{g.id}</span>
                  <span className="text-zinc-400">{g.desc} · runs inside this box (no server)</span>
                  {g.expressive && <Badge text="expressive — native sound tags" tone="ok" />}
                </div>
              ))}
            </div>
            <div className="vf-kv flex-col gap-1">
              {presets.sources.map((s) => (
                <a key={s.url} href={s.url} target="_blank" rel="noreferrer" className="text-zinc-400 underline hover:text-zinc-200">{s.label}</a>
              ))}
            </div>
            <div className="text-xs text-zinc-400">
              only names the server itself verified: what a service on this box reports answering now, and what
              that project&#39;s documentation names. Nothing here is a name this page invented.
            </div>
          </>
        ) : <div className="vf-warnbox">the preset tables did not answer, so no names are listed here.</div>
      ))}

      <div className="vf-warnbox">
        Every status, address, image name, port and command on this page is what a server route answered —
        the three cards read GET /api/v1/providers/spec, /providers/discover, /providers/presets and
        /providers/install/plans, and the tests come from /providers/configs/&#123;kind&#125;/&#123;id&#125;/test.
        The full control center, including the fields this page leaves out, is the AI Providers page.
      </div>
    </div>
  )
}
