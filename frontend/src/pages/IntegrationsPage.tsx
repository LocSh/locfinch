import HomeAssistantPage from '../pages/HomeAssistantPage'
import { useEffect, useState } from 'react'
import { api } from '../lib/api'

export default function IntegrationsPage() {
  const [ha, setHa] = useState<{ configured: boolean; hint?: string } | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    api.ha.status().then((s) => {
      setHa({ configured: s.configured, hint: s.hint })
      setErr(null)
    }).catch((e) => setErr(String(e)))
  }, [])

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Integrations</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Optional add-ons. The conversation works with neither of them present — these are extensions, not
            requirements.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">add-on read failed</span>}
          <span className={ha?.configured ? 'vf-chip-ok' : 'vf-chip-warn'}>
            Home Assistant: {ha ? (ha.configured ? 'linked' : 'not linked') : 'unknown'}
          </span>
          <span className="vf-chip-err">MetaHuman avatar: not implemented</span>
        </div>
      </div>

      <div className="vf-stack">
        {err && <div className="text-sm text-[var(--vf-err)]">{err}</div>}

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Home Assistant</div>
          <div className="text-sm text-[var(--vf-ink)]">
            {ha?.configured
              ? 'Configured. The assistant may act on the devices below its allowlist, and anything with a ' +
                'side effect is confirmed with you before it runs.'
              : ha?.hint || 'Not configured. Set LF_HA_URL and LF_HA_TOKEN for the backend; the assistant simply has no devices to act on.'}
          </div>
          <div className="vf-warnbox">
            Connecting an assistant is an environment decision today; there is no in-app credential form for it yet,
            so this page tells you the state rather than pretending to set it.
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
