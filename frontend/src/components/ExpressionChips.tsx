// Expression controls for the Voice Studio. The lit set is decided by the server
// (GET /api/v1/speech/expressions): per marker key it reports kind
// ("native" | "approximated" | "unavailable"), the substitute the provider will
// really use, and the marker style to send. Nothing here is hardcoded about a
// provider: keys the server has not listed stay dim ("support unknown"), and
// clicking never inserts a marker the server says cannot work.
type ExprEntry = { kind: string; substitute: string; send: string }
type ExprMap = Record<string, ExprEntry> | null

const VOCAL_KEYS = ['laugh', 'chuckle', 'giggle', 'sigh', 'gasp', 'breath', 'yawn']
const PAUSE_KEYS = ['p:short', 'p:thoughtful', 'p:dramatic']

function kindOf(expr: ExprMap, key: string): string {
  return expr ? (expr[key]?.kind ?? '') : ''
}

function chipCls(expr: ExprMap, key: string): string {
  const kind = kindOf(expr, key)
  if (kind === 'native') return 'vf-chip-ok'
  if (kind === 'approximated') return 'vf-chip-warn'
  return 'vf-chip-idle'
}

function tipFor(expr: ExprMap, key: string): string {
  if (!expr) return 'provider support unknown — no marker list came from the server; clicking inserts nothing'
  const kind = kindOf(expr, key)
  if (kind === 'native') return 'this provider renders it natively — clicking inserts the marker at the marker cursor'
  if (kind === 'approximated') {
    const sub = expr?.[key]?.substitute ?? ''
    return `approximated — the provider will use ${sub || 'its advertised substitute'} instead; clicking still inserts the marker`
  }
  if (kind === 'unavailable') return 'this provider cannot do this marker — clicking inserts nothing'
  return 'the server did not list this marker — support unknown; clicking inserts nothing'
}

function displayKey(key: string): string {
  return key.startsWith('e:') || key.startsWith('d:') || key.startsWith('p:') ? key.slice(2) : key
}

export default function ExpressionChips({ expr, provider, unknown, pick }: {
  expr: ExprMap
  provider: string | null
  unknown: string | null
  pick: (key: string) => void
}) {
  const emoKeys = expr ? Object.keys(expr).filter((k) => k.startsWith('e:')).sort() : []
  const delKeys = expr ? Object.keys(expr).filter((k) => k.startsWith('d:')).sort() : []
  const approxKeys = expr ? Object.keys(expr).filter((k) => expr[k]?.kind === 'approximated') : []

  const row = (label: string, keys: string[]) => (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-[var(--vf-ink-dim)]">{label}</span>
      {keys.map((k) => (
        <button key={k} className={chipCls(expr, k)} title={tipFor(expr, k)} onClick={() => pick(k)}>
          {displayKey(k)}
        </button>
      ))}
    </div>
  )

  return (
    <div className="vf-card space-y-2">
      <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Expression — decided by the server</div>
      {expr && (
        <div className="text-xs text-[var(--vf-ink-dim)]">
          support read for provider: {provider ?? 'the server listed support without naming it'} —
          lit chips the provider can do, amber chips it only approximates, dim chips it cannot do
          (clicking one inserts nothing).
        </div>
      )}
      {row('vocalizations', VOCAL_KEYS)}
      {row('emotion — one per answer (picking a new one replaces the previous)', emoKeys)}
      {row('delivery', delKeys)}
      {row('pauses', PAUSE_KEYS)}
      {approxKeys.length > 0 && (
        <div className="vf-warnbox">
          <span className="text-xs">
            {approxKeys.length} of these markers are not native on this provider — what the provider does instead, per marker:{' '}
          </span>
          {approxKeys.map((k) => (
            <span key={k} className="text-xs font-mono mr-3">
              {displayKey(k)} → {(expr?.[k]?.substitute) || 'the server did not name the substitute'}
            </span>
          ))}
        </div>
      )}
      {unknown && <div className="vf-warnbox">{unknown}</div>}
    </div>
  )
}
