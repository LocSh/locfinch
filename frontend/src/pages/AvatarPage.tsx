import PhaseNotice from '../components/PhaseNotice'

export default function AvatarPage() {
  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Avatar (Unreal MetaHuman)</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Nothing here exists yet: no avatar to turn on or off, no Pixel Streaming setup and no avatar to
            choose. The conversation runs as audio only — you hear the assistant, you do not see it.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          <span className="vf-chip-err">avatar: not implemented</span>
        </div>
      </div>

      <div className="vf-stack">
        <PhaseNotice phase="Phase 8" feature="Avatar enable/disable, Pixel Streaming configuration, avatar selection" />
      </div>
    </div>
  )
}
