// Honest, non-fake placeholder used for features scheduled in later phases.
export default function PhaseNotice({ phase, feature }: { phase: string; feature: string }) {
  return (
    <div className="vf-warnbox space-y-1">
      <span className="font-semibold">{feature}</span> is not implemented yet — it is scheduled for
      <span className="font-semibold">{phase}</span>. No controls are shown because none would work yet.
    </div>
  )
}
