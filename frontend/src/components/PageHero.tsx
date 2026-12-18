// Shared page banner — the maintainer's design note: every page opens with vf-hero saying, in
// plain words, what the page is for and what it can do right now. The chips are
// the caller's own reading of backend fields: this component never infers a
// state, it only renders the {label, tone} pairs a page actually observed.
// an unrecognised tone renders as idle rather than inventing a status colour
function chipClass(tone: string): string {
  return tone === 'ok' ? 'vf-chip-ok'
    : tone === 'warn' ? 'vf-chip-warn'
    : tone === 'err' ? 'vf-chip-err'
    : 'vf-chip-idle'
}

export default function PageHero({ title, purpose, chips, readWhen }: {
  title: string
  // one plain-language sentence: what this page is for, and what it can do now
  purpose: string
  // right-side status strip: the states a page read off the backend
  chips: { label: string; tone: string }[]
  // optional honest note about where the numbers/states came from
  readWhen?: string
}) {
  return (
    <div className="vf-hero flex flex-wrap items-center justify-between gap-6">
      <div className="max-w-3xl space-y-1">
        <h1 className="text-[22px] leading-[1.25] font-semibold tracking-[-0.01em] text-[var(--vf-ink)]">{title}</h1>
        <p className="text-sm text-[var(--vf-ink-dim)]">{purpose}</p>
        {readWhen && <p className="text-xs text-[var(--vf-ink-dim)]">{readWhen}</p>}
      </div>
      {chips.length > 0 && (
        <div className="flex flex-wrap justify-end gap-2 items-center">
          {chips.map((c, i) => (
            <span key={i} className={chipClass(c.tone)}>{c.label}</span>
          ))}
        </div>
      )}
    </div>
  )
}
