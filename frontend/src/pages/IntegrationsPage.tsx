import HomeAssistantPage from '../pages/HomeAssistantPage'
import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import type { HaSettings, HaTestResult } from '../lib/api'

// Domains offered as checkboxes. The list is a convenience, not a limit — any name
// Home Assistant itself uses can be typed in below. These gate *acting* on devices;
// reading states is not restricted by this list (see docs/CONFIG.md).
const SUGGESTED = [
  'light', 'switch', 'climate', 'media_player', 'scene', 'script',
  'cover', 'fan', 'lock', 'vacuum', 'humidifier', 'alarm_control_panel',
  'notify', 'input_boolean', 'timer', 'automation',
]
const DOMAIN_RE = /^[a-z][a-z0-9_]{0,40}$/
const MAX_DOMAINS = 24  // the backend's own cap, mirrored so the page cannot offer a save it will refuse

function source(s: HaSettings['url_source']): string {
  return s === 'database' ? 'set on this page'
    : s === 'environment' ? 'set in .env as LF_HA_*'
    : 'not set'
}

export default function IntegrationsPage() {
  const [cfg, setCfg] = useState<HaSettings | null>(null)
  const [url, setUrl] = useState('')
  const [token, setToken] = useState('')
  const [domains, setDomains] = useState<string[]>([])
  const [newDomain, setNewDomain] = useState('')
  const [test, setTest] = useState<HaTestResult | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState<string | null>(null)

  // A save returns the connection now in force, with its sources — that is what the page
  // shows, rather than what was typed, so a fallback caused by the server is visible.
  const adopt = useCallback((s: HaSettings) => {
    setCfg(s)
    setUrl(s.url)
    setDomains(s.allowed_domains)
    setToken('')
  }, [])

  useEffect(() => {
    api.ha.settings()
      .then((s) => { adopt(s); setErr(null) })
      .catch((e) => setErr(String(e?.message ?? e)))
  }, [adopt])

  const universe = Array.from(new Set([...domains, ...SUGGESTED]))

  function toggleDomain(d: string) {
    setTest(null)
    setDomains((prev) => (prev.includes(d) ? prev.filter((x) => x !== d) : [...prev, d]))
  }

  function addDomain() {
    const d = newDomain.trim()
    if (!DOMAIN_RE.test(d)) {
      setMsg({ ok: false, text: `"${d}" is not a domain name — lowercase letters, digits and underscore, starting with a letter` })
      return
    }
    if (!domains.includes(d)) setDomains([...domains, d])
    setNewDomain('')
    setMsg(null)
    setTest(null)
  }

  async function runTest() {
    setBusy('test')
    setMsg(null)
    try {
      const draft: { url?: string; token?: string } = { url: url.trim() }
      if (token.trim()) draft.token = token.trim()
      setTest(await api.ha.testSettings(draft))
    } catch (e: any) {
      setMsg({ ok: false, text: String(e?.message ?? e) })
    } finally {
      setBusy('')
    }
  }

  async function save() {
    setBusy('save')
    setMsg(null)
    setTest(null)
    try {
      const patch: { url?: string; token?: string; allowed_domains?: string[] } = {
        url: url.trim(),
        allowed_domains: domains,
      }
      if (token.trim()) patch.token = token.trim()
      adopt(await api.ha.saveSettings(patch))
      setMsg({
        ok: true,
        text: 'Saved, and the running backend is using it now — no restart. A voice session that was in the '
          + 'middle of a device call when this was saved may report that call as unreadable and need a new turn.',
      })
    } catch (e: any) {
      setMsg({ ok: false, text: String(e?.message ?? e) })
    } finally {
      setBusy('')
    }
  }

  async function forget() {
    setBusy('forget')
    setMsg(null)
    try {
      adopt(await api.ha.clearSettings())
      setMsg({ ok: true, text: 'Removed from this deployment. The values in .env are in force again, shown below.' })
    } catch (e: any) {
      setMsg({ ok: false, text: String(e?.message ?? e) })
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Home &amp; devices</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Optional add-ons. The conversation works with neither of them present — these are extensions, not
            requirements.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">add-on read failed</span>}
          <span className={cfg?.configured ? 'vf-chip-ok' : 'vf-chip-warn'}>
            Home Assistant: {cfg ? (cfg.configured ? 'linked' : 'not linked') : 'unknown'}
          </span>
          <span className="vf-chip-err">MetaHuman avatar: not implemented</span>
        </div>
      </div>

      <div className="vf-stack">
        {err && <div className="text-sm text-[var(--vf-err)]">{err}</div>}

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Home Assistant connection</div>
          <div className="text-sm text-[var(--vf-ink)]">
            {cfg?.configured
              ? <>Address <span className="font-mono">{cfg.url}</span>, from {source(cfg.url_source)}.
                {' '}{cfg.has_token
                  ? <>A token is in the backend&rsquo;s hands — {cfg.token_length} characters, from {source(cfg.token_source)}.
                      It is stored encrypted and is never sent back to this browser, so it can be replaced here but never shown.</>
                  : 'No token is set in either place, so Home Assistant will refuse every read until one is pasted below.'}
              </>
              : cfg?.hint || 'No address is set in either place, so the assistant has no devices to act on.'}
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            <label className="block space-y-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Home Assistant address</span>
              <input
                className="w-full p-1 rounded bg-[var(--vf-panel)] border border-[var(--vf-line)] text-sm font-mono"
                value={url}
                onChange={(e) => { setUrl(e.target.value); setTest(null) }}
                placeholder="http://homeassistant.local:8123"
                spellCheck={false}
              />
              <span className="text-xs text-[var(--vf-ink-dim)]">
                http or https, host and port. A path is allowed for a reverse proxy. Anything already in .env is used
                if this is cleared and saved empty — an empty address is refused.
              </span>
            </label>
            <label className="block space-y-1">
              <span className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">Long-lived access token</span>
              <input
                className="vf-input w-full font-mono"
                type="password"
                value={token}
                onChange={(e) => { setToken(e.target.value); setTest(null) }}
                placeholder={cfg?.has_token ? `replace the saved token (${cfg.token_length} characters)` : 'paste the token here'}
                spellCheck={false}
                autoComplete="off"
              />
              <span className="text-xs text-[var(--vf-ink-dim)]">
                Made in Home Assistant under your profile → Security → Long-lived access tokens. Write-only: it is
                encrypted at rest and never displayed again. Leave it empty to keep the token that is already stored.
              </span>
            </label>
          </div>

          <div className="space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)]">
              Which devices the assistant may act on — {domains.length} of at most {MAX_DOMAINS} selected
              <span className="normal-case"> · currently {source(cfg?.domains_source ?? 'none')}</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {universe.map((d) => (
                <label key={d} className="flex items-center gap-2 text-sm text-[var(--vf-ink)] cursor-pointer">
                  <input type="checkbox" checked={domains.includes(d)} onChange={() => toggleDomain(d)} />
                  <span className="font-mono">{d}</span>
                </label>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                className="p-1 rounded bg-[var(--vf-panel)] border border-[var(--vf-line)] text-sm font-mono"
                style={{ width: 220 }}
                value={newDomain}
                onChange={(e) => setNewDomain(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addDomain() } }}
                placeholder="another domain"
                aria-label="another Home Assistant domain name to allow"
                spellCheck={false}
              />
              <button onClick={addDomain} className="vf-btn">Add domain</button>
              {domains.length === 0 && (
                <span className="text-xs text-[var(--vf-warn)]">
                  Nothing selected: the assistant will not be offered any device at all. Reading states still works.
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <button onClick={() => void runTest()} disabled={!!busy} className="vf-btn">
              {busy === 'test' ? 'Testing…' : 'Test this address and token'}
            </button>
            <button onClick={() => void save()} disabled={!!busy} className="vf-btn-hi">
              {busy === 'save' ? 'Saving…' : 'Save and use now'}
            </button>
            {cfg?.saved && (
              <button onClick={() => void forget()} disabled={!!busy} className="vf-btn">
                {busy === 'forget' ? 'Removing…' : 'Remove the saved values (fall back to .env)'}
              </button>
            )}
          </div>

          {test && (
            <div className={test.ok ? 'text-sm text-[var(--vf-ok)]' : 'text-sm text-[var(--vf-err)]'}>
              {test.ok
                ? <>Home Assistant answered at <span className="font-mono">{test.url}</span>
                    {' “'}{test.api_message}{'”'}, and this token can see {test.entities} entities.
                    {test.used_token ? '' : ' (tested with the token already stored, not a new one)'}
                  </>
                : test.stage === 'url'
                  ? <>The address is the problem: {test.error}</>
                  : <>The address is fine — <span className="font-mono">{test.url}</span> answered — but the token is not: {test.error}</>}
            </div>
          )}
          {msg && (
            <div className={msg.ok ? 'text-sm text-[var(--vf-ok)]' : 'text-sm text-[var(--vf-err)]'}>{msg.text}</div>
          )}

          <div className="vf-warnbox">
            Values saved here take priority over <span className="font-mono">LF_HA_URL</span>,{' '}
            <span className="font-mono">LF_HA_TOKEN</span> and <span className="font-mono">LF_HA_ALLOWED_DOMAINS</span>{' '}
            in .env, field by field, and removing them here hands control back to .env. Saving is live: it does not
            restart the container. A token in .env is never displayed here — only its length and where it came from.
          </div>
        </div>

        <div className="pt-3">
          <HomeAssistantPage />
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Unreal MetaHuman avatar</div>
          <div className="text-sm text-[var(--vf-warn)]">
            Not implemented. There is no Pixel Streaming configuration, no avatar selection and no control for it
            anywhere in this app — the audio conversation runs without a picture of a speaker.
          </div>
          <div className="vf-warnbox">
            This is an open piece of work (roadmap Phase 8), listed here so the page cannot read as if an avatar were
            merely switched off.
          </div>
        </div>
      </div>
    </div>
  )
}
