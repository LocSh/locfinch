// One-click install panels — GET /providers/install/plans and /providers/install/jobs
// (ADR-043). The AI Providers page and the set-up wizard show the SAME card, so the
// card is written once here and both pages call it: every word on it comes from the
// server's own plan/job record, and nothing in this file writes a command, an image
// name, a port or a status of its own. If the server did not say it, it is not printed.

export type InstallPlan = {
  id: string
  kind: string
  label: string
  mode: string
  commands: string[]
  writes: string[]
  image?: string | null
  port?: number | null
  card?: Record<string, any> | null
  blocked?: string | null
  docker?: { ok: boolean; detail: string } | null
  verify?: string | null
  listening?: { detected: boolean; detail: string; base_url: string } | null
  in_box?: { wheel: string; importable: boolean; detail: string } | null
}
export type InstallFile = {
  docker: { ok: boolean; detail: string }
  file: string
  plans: Record<string, InstallPlan[]>
}
export type InstallJob = {
  id: string
  kind: string
  label: string
  status: string
  steps: { step: string; ok: boolean; detail: string }[]
  detail: string
  config_id?: string | null
  last_test?: { ok: boolean; detail: string; latency_ms: number | null } | null
  started_at?: string | null
}

// What the mode says, in the server's own three modes; an unknown mode prints itself.
export const MODE_LINE: Record<string, string> = {
  docker: 'one click installs it',
  'in-box': 'nothing to install — this box runs it',
  manual: 'manual: the project runs it — this app saves the address and tests it',
}

// A status the app recorded for a job it ran; the words describe that record only.
const STATUS_CHIP: Record<string, [string, 'ok' | 'warn' | 'bad']> = {
  running: ['installing…', 'warn'],
  installed: ['installed and answering', 'ok'],
  manual: ['no vetted image — nothing was run', 'warn'],
  not_available: ['not importable in this box yet', 'warn'],
  no_docker: ['no docker daemon answered', 'warn'],
  compose_foreign: ['compose file is not ours — not rewritten', 'bad'],
  not_listening: ['started but never answered — not installed', 'bad'],
  listening_only: ['answers, but the card could not be saved', 'warn'],
  card_only: ['card saved, the test could not run', 'warn'],
  failed: ['stopped', 'bad'],
}

function Badge({ text, tone }: { text: string; tone?: 'ok' | 'warn' | 'bad' }) {
  const cls = tone === 'ok' ? 'vf-chip-ok'
    : tone === 'warn' ? 'vf-chip-warn'
    : tone === 'bad' ? 'vf-chip-err'
    : 'vf-chip-idle'
  return <span className={cls}>{text}</span>
}

// The confirm card the UI shows BEFORE the second click: the exact command, image,
// port, answer check, file and card the server says it will use.
export const confirmCard = (p: InstallPlan) => (
  <div className="vf-card space-y-2">
    <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
      What the Install button will do — nothing has run yet
    </div>
    {p.mode === 'docker' && (
      <>
        <div className="font-mono text-xs text-[var(--vf-ok)] break-wrap">{p.commands.join('\n')}</div>
        <div className="text-xs text-zinc-400">
          image {p.image} · port {p.port} · answered check {p.verify}
        </div>
        <div className="text-xs text-zinc-400">file it writes: {p.writes.join(', ')}</div>
        {p.card && (
          <div className="text-xs text-zinc-400">
            card it saves: {p.card.name} ({p.card.provider_type}) · fields {JSON.stringify(p.card.fields)}
          </div>
        )}
        {p.docker && <Badge text={p.docker.ok ? 'docker daemon answered here' : `docker: ${p.docker.detail}`}
          tone={p.docker.ok ? 'ok' : 'warn'} />}
        {p.listening?.detected
          ? <Badge text="already answering on this port — it will not be started twice" tone="ok" />
          : null}
        {p.blocked && <div className="vf-warnbox">{p.blocked}</div>}
        <div className="text-xs text-zinc-400">
          installed only means this service answered its own check; the card is then tested and set as the
          default for this category.
        </div>
      </>
    )}
    {p.mode === 'in-box' && (
      <>
        <Badge text={p.in_box?.importable ? 'nothing to download or start' : 'the wheel is not importable in this box yet'}
          tone={p.in_box?.importable ? 'ok' : 'warn'} />
        <div className="text-xs text-zinc-400">
          {p.in_box?.detail} the button writes the provider card, tests that connection and makes it the
          default for this category.
        </div>
      </>
    )}
    {p.mode === 'manual' && (
      <div className="vf-warnbox">
        No vetted upstream image exists for this one, so the app will not guess an install command — the
        Get-this-tool panel shows that project's own commands instead.
      </div>
    )}
  </div>
)

// A job the app started: statuses come from the backend's own job record only.
export const jobCard = (id: string, job: InstallJob) => {
  const chip: [string, 'ok' | 'warn' | 'bad'] = STATUS_CHIP[job.status] ?? [job.status, 'warn']
  return (
    <div key={id} className="vf-card space-y-1">
      <Badge text={`${job.label} — ${chip[0]}`} tone={chip[1]} />
      <div className="text-xs text-[var(--vf-ink-dim)]">started {job.started_at ? new Date(job.started_at).toLocaleString() : ''}</div>
      {job.steps?.map((s, i) => (
        <div key={i} className="text-xs text-zinc-400">
          <span className="font-mono">{s.step}</span>: {s.ok ? 'ok' : 'no'} — {s.detail}
        </div>
      ))}
      {job.last_test && (
        <div className="text-xs text-zinc-400">
          connection test: {job.last_test.ok ? 'ok' : 'failed'}
          {job.last_test.latency_ms != null ? ` · ${job.last_test.latency_ms} ms` : ''} — {job.last_test.detail}
        </div>
      )}
      {job.config_id && <Badge text="now this category's default" tone="ok" />}
    </div>
  )
}
