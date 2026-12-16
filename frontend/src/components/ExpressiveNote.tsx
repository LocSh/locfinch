// Per assistant turn: which expressive markers that reply actually used, and how
// the active provider treated each one. The kind (native / approximated /
// unavailable) and the substitute wording come from the server's support map —
// when that map is missing, every key stays dim and says support unknown.
type ExprEntry = { kind: string; substitute: string; send: string }
type ExprMap = Record<string, ExprEntry> | null

function displayKey(key: string): string {
  return key.startsWith('e:') || key.startsWith('d:') || key.startsWith('p:') ? key.slice(2) : key
}

export default function ExpressiveNote({ keys, expr, provider }: {
  keys: string[]
  expr: ExprMap
  provider: string | null
}) {
  return (
    <div className="flex flex-wrap gap-2 text-xs">
      <span className="text-[var(--vf-ink-dim)]">
        expressive markers this reply used: {provider ?? 'the server did not name the provider'}
        {expr ? '' : ' — support unknown, all keys dimmed'}
      </span>
      {keys.map((k) => {
        const en = expr?.[k]
        const kind = en?.kind ?? ''
        return (
          <span key={k} className={kind === 'native' ? 'vf-chip-ok' : kind === 'approximated' ? 'vf-chip-warn' : 'vf-chip-idle'}
            title={kind === 'native' ? 'rendered with the provider native form'
              : kind === 'approximated' ? `substitute applied: ${en?.substitute || 'not named by the server'}`
              : kind === 'unavailable' ? 'the provider could not do this marker'
              : 'support unknown — the server gave no kind for this marker'}>
            {displayKey(k)}
            {kind === 'approximated' ? ` applied as ${(en?.substitute) || 'a substitute the server did not name'}` : ''}
            {kind === '' ? ' (support unknown)' : ''}
            {kind === 'unavailable' ? ' (the provider could not do it)' : ''}
          </span>
        )
      })}
    </div>
  )
}
