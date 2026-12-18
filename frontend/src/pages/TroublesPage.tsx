import { useEffect, useState } from 'react'
import { NavLink } from 'react-router-dom'
import { api } from '../lib/api'
import type { LogRecord } from '../lib/api'

// Troubles & what to do: recent real failures from the server's own log,
// translated into plain words (what happened / what it means / what to do),
// with the raw record kept expandable underneath — never a guessed cause.

const guides: Array<[RegExp, Record<string, string>]> = [
  [/credential (rejected|was rejected)|rejected the credential/i, {
    what: 'The provider refused the saved credential.',
    means: 'The key stored for that service is wrong, stale, or was revoked — not the server itself.',
    do: 'Open that service\'s card on the AI Providers page and save the correct key (clear the old one first if unsure).',
    href: '/providers',
  }],
  [/home assistant rejected the token/i, {
    what: 'Home Assistant refused the stored token.',
    means: 'The HA token is wrong or expired for that instance.',
    do: 'Re-generate a long-lived token in Home Assistant and re-save it on the Home Assistant page.',
  }],
  [/invalid or missing admin token/i, {
    what: 'This server asked for an admin token the browser did not send.',
    means: 'The deployment is in locked-down mode and this browser has no token stored yet.',
    do: 'Paste the token into the unlock card on the Overview page — with no LF_ADMIN_TOKEN set, the server generated one on its first run and `python -m app.admin_token --show` prints it. It is kept in this browser under vf_admin_token, and the same card can clear it.',
    href: '/overview',
  }],
  [/provider error in turn/i, {
    what: 'A provider call failed in the middle of a conversation turn.',
    means: 'One request was refused, timed out, or came back broken — the conversation itself stays open.',
    do: 'Re-test that service from its card. If the test now passes, it was transient; if it fails, the card shows why.',
    href: '/providers',
  }],
  [/failed to fetch|connection refused|timed? ?out|unreachable/i, {
    what: 'A service could not be reached from this machine.',
    means: 'The endpoint is down, the address is wrong, or this network cannot see it.',
    do: 'Check the base URL on that card and test it again; local services need the server to actually be running.',
    href: '/providers',
  }],
]

function translate(message: string): Record<string, string> | null {
  for (const [re, g] of guides) {
    if (re.test(message)) return g
  }
  return null
}

export default function TroublesPage() {
  const [recs, setRecs] = useState<LogRecord[]>([])
  const [cfg, setCfg] = useState<Record<string, any[]> | null>(null)
  const [sys, setSys] = useState<Record<any, any> | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    const load = async () => {
      try {
        const w = await api.logs.list('WARNING')
        const e = await api.logs.list('ERROR')
        const merged = [...w.records, ...e.records]
          .sort((a, b) => (a.ts < b.ts ? 1 : -1))
          .slice(0, 8)
        setRecs(merged)
        setCfg(await api.providerCfg.list())
        setSys(await api.system.status())
        setErr(null)
      } catch (ex) {
        setErr(String(ex))
      }
    }
    load()
    const t = setInterval(load, 8000)
    return () => clearInterval(t)
  }, [])

  const warnings: { level: string; text: string }[] = []
  if (sys?.stt) {
    warnings.push({
      level: 'info',
      text: 'Speech recognition here runs in segment mode: sentences are transcribed when they finish. Native streaming transcription is unavailable with this engine — LocFinch uses chunked transcription, so first-word delays are a little higher. Nothing is hidden from you.',
    })
  }
  if (cfg) {
    for (const kind of ['stt', 'llm', 'tts']) {
      for (const c of cfg[kind] ?? []) {
        if (!c.selected) continue
        if (!c.has_credentials && !c.local) {
          warnings.push({
            level: 'warn',
            text: `${kind.toUpperCase()} · ${c.name}: a remote service with no key saved yet — expect its test to fail until you add one.`,
          })
        }
        if (kind === 'llm' && c.fields?.model == null) {
          warnings.push({
            level: 'warn',
            text: `LLM · ${c.name}: no model selected — the provider's own list order decides which model answers. Pick one on the card.`,
          })
        }
        if (c.last_test && !c.last_test.ok) {
          warnings.push({
            level: 'bad',
            text: `${kind.toUpperCase()} · ${c.name}: the last test failed (${c.last_test.detail}). Fix it before starting a conversation.`,
          })
        }
        if (c.selected && !c.last_test) {
          warnings.push({
            level: 'warn',
            text: `${kind.toUpperCase()} · ${c.name}: selected but never tested — the first conversation is the first real test. Run the test on the card first.`,
          })
        }
      }
    }
  }

  const blocking = warnings.filter((w) => w.level === 'bad').length
  const headsUp = warnings.filter((w) => w.level === 'warn').length

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Troubles &amp; what to do</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            When something goes wrong, this page reads the server's own log and translates it into
            plain words — and it lists the honest facts about your current setup before a conversation,
            so nothing downgrades itself silently behind your back.{' '}
            {blocking
              ? <><span className="font-mono">{blocking}</span> thing(s) to fix first — start there.</>
              : headsUp
                ? <>Nothing is broken right now; <span className="font-mono">{headsUp}</span> thing(s) are worth knowing before you talk.</>
                : <>Nothing in the current setup is flagged, and the recent log shows no trouble to translate.</>}
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">server reads failed</span>}
          <span className={blocking ? 'vf-chip-err' : headsUp ? 'vf-chip-warn' : 'vf-chip-ok'}>
            setup check: {blocking ? `${blocking} to fix` : headsUp ? `${headsUp} to know` : 'clean'}
          </span>
          <span className={recs.length ? 'vf-chip-warn' : 'vf-chip-ok'}>
            trouble in the log: {recs.length} line(s)
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {err && <div className="text-sm text-[var(--vf-err)]">{err}</div>}

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Before you talk — current setup</div>
          {warnings.length === 0 && <span className="vf-chip-ok">no warnings on the current selections</span>}
          {warnings.map((wv, i) => (
            <div key={i} className="flex items-center gap-2 text-xs">
              <span className={wv.level === 'bad' ? 'vf-chip-err' : wv.level === 'warn' ? 'vf-chip-warn' : 'vf-chip-idle'}>
                {wv.level === 'bad' ? 'fix first' : wv.level === 'warn' ? 'heads up' : 'how it works'}
              </span>
              <span className="text-[var(--vf-ink)]">{wv.text}</span>
            </div>
          ))}
          <NavLink to="/providers" className="text-xs text-[var(--vf-ink-dim)] hover:text-[var(--vf-ink)]">Open the provider cards →</NavLink>
        </div>

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Recent trouble, translated</div>
          {recs.length === 0 && <span className="vf-chip-ok">no provider or server trouble in the recent log</span>}
          {recs.map((r, i) => {
            const g = translate(r.message ?? '')
            return (
              <div key={i} className="space-y-1">
                  <div className="text-xs font-mono text-[var(--vf-ink-dim)]">{new Date(r.ts).toLocaleString()} · {r.level}</div>
                  {g ? (
                    <>
                      <div className="text-xs text-[var(--vf-ink)]">{g.what}</div>
                      <div className="vf-warnbox">{g.means}</div>
                      <div className="text-xs text-[var(--vf-ink)]">{g.do}</div>
                      {g.href && <NavLink to={g.href} className="text-xs text-[var(--vf-ink-dim)] hover:text-[var(--vf-ink)]">Open the setting →</NavLink>}
                    </>
                  ) : (
                    <div className="vf-warnbox">
                      No plain-words translation on file for this line — not guessing; the raw record is shown as-is.
                    </div>
                  )}
                  <details className="rounded bg-zinc-950 border border-zinc-800 p-2 text-xs">
                    <summary className="text-[var(--vf-ink-dim)]">technical detail</summary>
                    <pre className="font-mono text-[var(--vf-ink)]">{`${r.logger}: ${r.message ?? ''}`}</pre>
                  </details>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
