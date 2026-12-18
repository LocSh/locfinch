// Thin REST client for the backend (/api/v1). Dev server proxies to :8000.
const BASE = '/api/v1'

// Admin bearer token for locked-down deployments: store in localStorage
// (localStorage.setItem('vf_admin_token', '...')). A server with no LF_ADMIN_TOKEN
// now generates one on its first run instead of running open (ADR-070), so "no
// token remembered here" no longer means the server is unlocked — it means this
// browser has not been told the token yet.
function adminHeaders(): Record<string, string> {
  const tok = localStorage.getItem('vf_admin_token')
  // A remembered token must be printable ASCII, or fetch itself dies with a
  // browser-level TypeError (observed: someone stored the card's • placeholder
  // and got "cannot convert value ... to ByteString"). Say it in words instead.
  if (tok && !/^[\x20-\x7e]+$/.test(tok))
    throw new Error('The remembered admin token contains characters that cannot be sent (commonly the • placeholder). Clear it on the home page unlock card and paste the plain token.')
  return tok ? { Authorization: `Bearer ${tok}` } : {}
}

/** Turn a rejected response into words the UI can show: the status code plus
 * the server's own message (FastAPI wraps it in {"detail": ...}), never raw JSON. */
async function fail(res: Response): Promise<Error> {
  const raw = await res.text()
  const parts: string[] = []
  try {
    const j = JSON.parse(raw)
    const d = (j as Record<string, any>).detail
    if (typeof d === 'string') parts.push(d)
    else if (Array.isArray(d)) {
      for (const item of d) {
        const msg = typeof item?.msg === 'string' ? item.msg : JSON.stringify(item)
        const loc = Array.isArray(item?.loc)
          ? item.loc.filter((x: any) => typeof x === 'string' && x !== 'body').pop()
          : null
        parts.push(typeof loc === 'string' ? `${msg} (${loc})` : msg)
      }
    } else parts.push(JSON.stringify(d))
  } catch {
    parts.push(raw)
  }
  const detail = parts.filter(Boolean).join('; ')
  return new Error(detail ? `${res.status} — ${detail}` : `${res.status} request rejected`)
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...adminHeaders(), ...(init?.headers as Record<string, string>) },
  })
  if (res.status === 401) throw new Error('Admin token required — open the home page and paste the deployment token into the amber unlock card (it is the LF_ADMIN_TOKEN value).')
  if (!res.ok) throw await fail(res)
  return res.status === 204 ? (undefined as T) : res.json()
}

export interface VadConfig {
  start_threshold: number
  end_threshold: number
  min_silence_ms: number
  max_speech_s: number
  pad_ms: number
}

export interface TurnMetric {
  session_id: string
  turn_id: string
  ts: string
  ttft_ms: number | null
  duration_ms: number | null
  chars: number | null
}

// What the server still remembers about provider failures (ADR-085). In memory on
// the server: a restart clears it, and `dropped` says how many older ones fell out.
// `message` is the sentence the client in that call was shown, which the backend
// builds from the exception class -- never the provider's address or key.
export interface ProviderFailure {
  ts: string
  kind: string            // 'provider.error' | 'assistant.error'
  stage: string           // 'llm' | 'stt' | 'tts' | 'turn'
  session_id: string | null
  message: string
}

export interface FailureLog {
  failures: ProviderFailure[]
  remembered: number
  dropped: number
  capacity: number
  window_start: string | null
  note: string
}

// What a language-model provider says it is holding in memory (ADR-067). Every
// byte figure comes from the provider itself; a provider that cannot answer
// carries a note or an error field instead of an empty list that would look like a measurement.
export interface LlmLoadedModel {
  name: string
  vram_bytes: number
  size_bytes: number
  expires_at?: string | null
}

export interface LlmProviderMemory {
  config_id: string
  provider: string
  can_unload: boolean
  models: LlmLoadedModel[]
  vram_bytes: number
  note?: string
  error?: string | null
}

export interface LlmUnloadOutcome {
  config_id: string
  provider: string
  attempted: string[]
  freed: string[]
  before?: LlmLoadedModel[]
  after?: LlmLoadedModel[]
  still_loaded?: string[]
  vram_before_bytes?: number
  vram_after_bytes?: number
  freed_bytes?: number
  note?: string
  error?: string
  errors?: string[]
}

export interface LlmUnloadResult {
  providers: LlmUnloadOutcome[]
  vram_before_bytes: number
  vram_after_bytes: number
  note: string
}

export interface SystemStatus {
  version: string
  event_protocol: number
  auth: 'token' | 'dev'
  // where the in-force token came from (ADR-070): env = LF_ADMIN_TOKEN, file = the
  // server's own data folder, generated = this box made one on its first run
  auth_source?: 'env' | 'file' | 'generated' | 'none' | 'unknown'
  turn_configured: boolean
  ollama_base_url: string
  llm_default_model?: string | null  // null/absent = no configured default (the provider's list order is used)
  vad_model: string
  vad: VadConfig
  vad_limits: Record<keyof VadConfig, [number, number]>
  vad_defaults: VadConfig
  stt?: { engine: string; model: string; mode: 'segment' } | null
  tts?: { engine: string } | null
  home_assistant?: { configured: boolean; base_url?: string }
  session_reaper: { on: boolean; ttl_s: number; sweep_s: number }
  recording_retention: { on: boolean; max_sessions: number }
}

export interface HaEntity {
  entity_id: string
  domain: string
  state: string
  friendly_name: string
}

// The Home Assistant connection, as the backend reports it (ADR-094). There is no token
// field here on purpose: the token is write-only, so the UI shows its length and where it
// came from and cannot display it. Each *_source is 'database' (saved on this page),
// 'environment' (LF_HA_* in .env) or 'none'.
export interface HaSettings {
  configured: boolean
  url: string
  url_source: 'database' | 'environment' | 'none'
  has_token: boolean
  token_length: number
  token_source: 'database' | 'environment' | 'none'
  allowed_domains: string[]
  domains_source: 'database' | 'environment' | 'none'
  saved?: boolean
  hint?: string
}

export interface HaTestResult {
  ok: boolean
  stage: 'ok' | 'url' | 'auth'
  reachable: boolean
  token_ok: boolean
  entities: number | null
  api_message: string
  error: string
  used_token: boolean
  url: string
}

export interface ProviderConfig {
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

export interface SessionHistory {
  session_id: string
  profile_id: string
  status: string
  live: boolean
  created_at: string
  updated_at: string
  recordings: string[]
}

export interface LogRecord {
  ts: string
  level: string
  logger: string
  message: string
}

export const api = {
  health: () => req<{ status: string }>('/healthz'),
  version: () => req<{ app: string; version: string; event_protocol: number }>('/version'),
  profiles: {
    list: () => req<any[]>('/profiles'),
    active: () => req<any>('/profiles/active'),
    get: (id: string) => req<any>(`/profiles/${id}`),
    create: (doc: any) => req<any>('/profiles', { method: 'POST', body: JSON.stringify(doc) }),
    update: (id: string, doc: any) => req<any>(`/profiles/${id}`, { method: 'PUT', body: JSON.stringify(doc) }),
    remove: (id: string, purge = false) => req<void>(`/profiles/${id}${purge ? '?purge_sessions=true' : ''}`, { method: 'DELETE' }),
    duplicate: (id: string) => req<any>(`/profiles/${id}/duplicate`, { method: 'POST' }),
    activate: (id: string) => req<any>(`/profiles/${id}/activate`, { method: 'POST' }),
  },
  sessions: {
    list: () => req<{ sessions: SessionHistory[]; total: number }>('/sessions'),
    create: (profileId?: string, voice?: string) =>
      req<{ session_id: string; profile_id: string; ws_token?: string; status: string; interruption_mode: string; smart_speech_ms: number; vad_override: Record<string, number>; ha_allowed_entities: string[]; ha_confirm_entities: string[]; voice: string }>('/sessions', {
        method: 'POST',
        body: JSON.stringify({ ...(profileId ? { profile_id: profileId } : {}), ...(voice ? { voice } : {}) }),
      }),
    // One single-use pass for one control-socket connect (ADR-071). The socket URL
    // never carries a credential that outlives the handshake, so nothing that keeps
    // URLs - a proxy log, browser history - ends up holding a live secret.
    wsTicket: (id: string) =>
      req<{ session_id: string; ticket: string; expires_in_s: number }>(`/sessions/${id}/ws-ticket`, { method: 'POST' }),
    get: (id: string) => req<any>(`/sessions/${id}`),
    confirm: (id: string, confirmId: string, approve: boolean) =>
      req<{ confirm_id: string; approved: boolean; executed: boolean; ok?: boolean; result: string }>(
        `/sessions/${id}/confirm`, { method: 'POST', body: JSON.stringify({ confirm_id: confirmId, approve }) }),
    close: (id: string) => req<any>(`/sessions/${id}/close`, { method: 'POST' }),
    speak: (id: string, enabled: boolean) =>
      req<{ speak: boolean }>(`/sessions/${id}/speak`, { method: 'POST', body: JSON.stringify({ enabled }) }),
    // The voice this conversation answers in ('' = the engine's own default).
    voice: (id: string, voice: string) =>
      req<{ voice: string }>(`/sessions/${id}/voice`, { method: 'POST', body: JSON.stringify({ voice }) }),
    turn: (id: string, text: string) =>
      req<{ turn_id: string; generation_id: number }>(`/sessions/${id}/turns`, {
        method: 'POST',
        body: JSON.stringify({ text }),
      }),
    interrupt: (id: string) => req<{ generation_id: number }>(`/sessions/${id}/interrupt`, { method: 'POST' }),
  },
  webrtc: {
    offer: (sessionId: string, sdp: string) =>
      req<{ sdp: string; session_id: string }>('/webrtc/offer', {
        method: 'POST',
        body: JSON.stringify({ session_id: sessionId, sdp }),
      }),
    stats: (sessionId: string) => req<any>(`/webrtc/stats/${sessionId}`),
    recording: (sessionId: string, on: boolean) =>
      req<{ recording: boolean; note?: string; dir?: string; files?: { name: string; bytes: number }[] }>(
        '/webrtc/recording', { method: 'POST', body: JSON.stringify({ session_id: sessionId, on }) }),
    recordings: (sessionId: string) =>
      req<{ files: { name: string; bytes: number }[]; active: boolean }>(
        `/webrtc/recordings/${encodeURIComponent(sessionId)}`),
    recordingsAll: () =>
      req<{ recordings: { session_id: string; files: { name: string; bytes: number }[]; bytes: number; mtime: number; active: boolean }[]; total_bytes: number; retention: { max_sessions: number; policy: string; swept_at: string } }>(
        '/webrtc/recordings'),
    recordingDelete: (sessionId: string) =>
      req<{ deleted: string }>(`/webrtc/recordings/${encodeURIComponent(sessionId)}`, { method: 'DELETE' }),
    downloadRecording: async (sessionId: string, name: string) => {
      const res = await fetch(`${BASE}/webrtc/recordings/${encodeURIComponent(sessionId)}/${name}`,
        { headers: adminHeaders() })
      if (!res.ok) throw await fail(res)
      const url = URL.createObjectURL(await res.blob())
      const a = document.createElement('a')
      a.href = url
      a.download = `${sessionId}-${name}`
      a.click()
      URL.revokeObjectURL(url)
    },
  },
  system: {
    status: () => req<SystemStatus>('/system'),
    setVad: (patch: Partial<VadConfig>) =>
      req<VadConfig>('/system/vad', { method: 'PUT', body: JSON.stringify(patch) }),
    llmLoaded: () => req<{ providers: LlmProviderMemory[] }>('/system/llm-loaded'),
    llmUnload: (body: { model?: string; config_id?: string }) =>
      req<LlmUnloadResult>('/system/llm-unload', { method: 'POST', body: JSON.stringify(body) }),
    turnMetrics: (limit = 20) =>
      req<TurnMetric[]>(`/system/metrics/turns?limit=${limit}`),
    failures: (limit = 25) =>
      req<FailureLog>(`/system/failures?limit=${limit}`),
  },
  ha: {
    status: () => req<HaSettings & {
      reachable?: boolean
      api_message?: string
      error?: string
      push?: { connected: boolean; since: string | null }
    }>('/ha'),
    settings: () => req<HaSettings>('/ha/settings'),
    // token is write-only: send a string to set one, '' to remove the saved one, and
    // leave the key out to keep whatever is already stored.
    saveSettings: (patch: { url?: string; token?: string; allowed_domains?: string[] }) =>
      req<HaSettings>('/ha/settings', { method: 'PUT', body: JSON.stringify(patch) }),
    clearSettings: () => req<HaSettings>('/ha/settings', { method: 'DELETE' }),
    testSettings: (draft: { url?: string; token?: string }) =>
      req<HaTestResult>('/ha/settings/test', { method: 'POST', body: JSON.stringify(draft) }),
    entities: (domains: string) => req<HaEntity[]>(`/ha/entities?domains=${encodeURIComponent(domains)}`),
    call: (domain: string, service: string, data: Record<string, unknown>) =>
      req<{ ok: boolean; changed: number }>('/ha/call', { method: 'POST', body: JSON.stringify({ domain, service, data }) }),
  },
  logs: {
    list: (level?: string, limit = 100, since?: string) =>
      req<{ records: LogRecord[]; returned: number; window_start: string | null; note: string }>(
        `/logs?limit=${limit}` +
          (level ? `&level=${encodeURIComponent(level)}` : '') +
          (since ? `&since=${encodeURIComponent(since)}` : '')),
  },
  providerCfg: {
    spec: () => req<Record<string, Record<string, { label: string; local: boolean; required: string[]; optional: string[] }>>>('/providers/spec'),
    list: () => req<{ stt: ProviderConfig[]; llm: ProviderConfig[]; tts: ProviderConfig[] }>('/providers/configs'),
    get: (kind: string, id: string) => req<ProviderConfig>(`/providers/configs/${kind}/${id}`),
    add: (kind: string, body: Record<string, unknown>) =>
      req<ProviderConfig>(`/providers/configs/${kind}`, { method: 'POST', body: JSON.stringify(body) }),
    edit: (kind: string, id: string, patch: Record<string, unknown>) =>
      req<ProviderConfig>(`/providers/configs/${kind}/${id}`, { method: 'PUT', body: JSON.stringify(patch) }),
    remove: (kind: string, id: string) =>
      req<void>(`/providers/configs/${kind}/${id}`, { method: 'DELETE' }),
    duplicate: (kind: string, id: string) =>
      req<ProviderConfig>(`/providers/configs/${kind}/${id}/duplicate`, { method: 'POST' }),
    select: (kind: string, id: string) =>
      req<ProviderConfig>(`/providers/configs/${kind}/${id}/select`, { method: 'POST' }),
    test: (kind: string, id: string) =>
      req<{ ok: boolean; detail: string; latency_ms: number | null }>(
        `/providers/configs/${kind}/${id}/test`, { method: 'POST' }),
    setCredential: (kind: string, id: string, apiKey: string) =>
      req<{ has_credentials: boolean; id: string }>(
        `/providers/configs/${kind}/${id}/credential`, { method: 'PUT', body: JSON.stringify({ api_key: apiKey }) }),
    clearCredential: (kind: string, id: string) =>
      req<{ cleared: boolean }>(`/providers/configs/${kind}/${id}/credential`, { method: 'DELETE' }),
    revealCredential: (kind: string, id: string) =>
      req<{ value: string; shown_once: boolean; note: string }>(
        `/providers/configs/${kind}/${id}/credential/reveal`, { method: 'POST', body: JSON.stringify({ confirm: true }) }),
  },
  installs: {
    plans: () =>
      req<{ docker: { ok: boolean; detail: string }; file: string;
            plans: Record<'stt' | 'llm' | 'tts', any[]> }>('/providers/install/plans'),
    jobs: () => req<{ jobs: Record<string, any> }>('/providers/install/jobs'),
    run: (serviceId: string) =>
      req<{ status: string; id: string; watch: string }>(
        `/providers/install/${encodeURIComponent(serviceId)}`, {
          method: 'POST',
          body: JSON.stringify({ confirm: true }),
        }),
  },
  recordingUrl: (sid: string, name: string): Promise<string> => {
    // Downloads the WAV through the same auth header the REST client uses, then
    // hands the browser an object URL: an <audio> tag cannot send Authorization
    // itself, so a locked-down deployment would otherwise 401 on playback.
    const url = BASE + `/webrtc/recordings/${encodeURIComponent(sid)}/${encodeURIComponent(name)}`
    return fetch(url, { headers: adminHeaders() }).then((res) => {
      if (!res.ok) throw new Error(`recording not available (${res.status})`)
      return res.blob().then((b) => URL.createObjectURL(b))
    })
  },
  providers: {
    list: () => req<{ llm: { id: string; capabilities: string[] }[] }>('/providers'),
    test: (pid: string) => req<{ ok: boolean; detail: string; latency_ms: number | null }>(`/providers/llm/${pid}/test`, { method: 'POST' }),
    models: (pid: string) => req<{ models: { id: string; size_bytes: number | null; supports_tools: boolean | null }[] }>(`/providers/llm/${pid}/models`),
    modelInfo: (pid: string, name: string) =>
      req<{ name: string; capabilities: string[]; supports_tools: boolean }>(`/providers/llm/${pid}/model?name=${encodeURIComponent(name)}`),
    pull: (model: string) =>
      req<{ status: string; model: string }>('/providers/ollama/pull', {
        method: 'POST',
        body: JSON.stringify({ model, confirm: true }),
      }),
    pulls: () => req<{ pulls: Record<string, { status: string; completed: number; total: number; detail: string }> }>('/providers/ollama/pulls'),
  },
  speech: {
    get: () => req<SpeechStatus>('/speech'),
    set: (style: string, custom = '') =>
      req<SpeechStatus['flags'] & Record<string, any>>('/speech', {
        method: 'PUT', body: JSON.stringify({ style, custom }),
      }),
    voices: (configId: string) =>
      req<{ voices: { id: string; language: string | null }[]; note: string }>(
        `/speech/voices/${encodeURIComponent(configId)}`),
    // A card that has not been saved yet: the set-up wizard asks the same
    // question the saved card can answer (ADR-064). Nothing is stored.
    voicesProbe: (body: { provider_type: string; endpoint?: string; model?: string; voice_dir?: string; api_key?: string }) =>
      req<{ voices: { id: string; language: string | null }[]; note: string }>(
        '/speech/voices', { method: 'POST', body: JSON.stringify(body) }),
    lab: (text: string, configId?: string, voice?: string, speed?: number) =>
      req<LabResult>('/speech/lab', {
        method: 'POST',
        body: JSON.stringify({ text, config_id: configId, voice, speed }),
      }),
  },
}

export interface SpeechEngineReport {
  expressive_capable: boolean
  expressive_tags: Record<string, string>
  vocalization: { native: string[]; approximation: string[]; none: string[]; note: string }
  fillers: { native: boolean; approximation: boolean; note: string }
  emotion: { native: boolean; approximation: boolean; note: string }
  delivery: { native: boolean; approximation: boolean; note: string }
  timing: { native: boolean; approximation: boolean; note: string }
}

export interface SpeechStatus {
  style: string
  custom: string
  flags: { vocal: string; fillers: boolean; emotion: boolean; delivery: boolean; pause: string }
  style_prompt_preview: string
  engines: Array<{
    id: string
    name: string
    provider_type: string
    selected: boolean
    buildable?: boolean
    error?: string
    last_test?: { ok: boolean; detail: string; latency_ms: number | null } | null
    capabilities?: string[]
    report?: SpeechEngineReport
  }>
}

export interface LabResult {
  audio_b64: string
  sample_rate: number
  metrics: { ttfa_ms: number | null; wall_ms: number; audio_s: number; rtf: number | null; chunks: number; truncated: boolean }
  provider: { label: string; name: string; capabilities: string[]; report: SpeechEngineReport }
  segments: Array<{ text: string | null; pause_after_ms: number }>
}
