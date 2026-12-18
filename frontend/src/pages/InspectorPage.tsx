import { useSession } from '../lib/session'

type Ev = { v: number; type: string; turn_id?: string; ts: string; payload: Record<string, any> }

const chipCls = (tone?: 'ok' | 'warn' | 'bad'): string =>
  tone === 'ok' ? 'vf-chip-ok' : tone === 'warn' ? 'vf-chip-warn' : tone === 'bad' ? 'vf-chip-err' : 'vf-chip-idle'

const ms = (ts: string): number => Date.parse(ts)

export default function InspectorPage() {
  const s = useSession()
  const { status, micState, thinking, liveReply, events, error } = s
  const autoReply = s.autoReply

  const ev: Ev[] = events as Ev[]

  const byType: Record<string, Ev[]> = {}
  for (const e of ev) {
    const list = byType[e.type]
    if (list) list.push(e)
    else byType[e.type] = [e]
  }

  const turnIds = ev.filter((e) => e.turn_id).map((e) => e.turn_id as string)
  const cur = turnIds.length ? turnIds[turnIds.length - 1] : ''
  const ofTurn = (type: string): Ev[] =>
    (byType[type] ?? []).filter((e) => e.turn_id === cur)

  const t = (type: string): number | null => {
    const l = byType[type]
    return l && l.length ? ms(l[l.length - 1].ts) : null
  }
  const firstOfTurn = (type: string): number | null => {
    const l = ofTurn(type)
    return l.length ? ms(l[0].ts) : null
  }
  const lastOfTurn = (type: string): number | null => {
    const l = ofTurn(type)
    return l.length ? ms(l[l.length - 1].ts) : null
  }

  const heard = ofTurn('user.transcript.final')
  const partial = ofTurn('user.transcript.partial')
  const started = t('assistant.response.started')
  const firstDelta = firstOfTurn('assistant.text.delta')
  const speechStart = firstOfTurn('assistant.speech.started')
  const completed = lastOfTurn('assistant.response.completed')
  const finalT = heard.length ? ms(heard[heard.length - 1].ts) : null
  const micStarted = (byType['user.speech_started'] ?? [])
    .filter((e) => finalT === null || ms(e.ts) <= finalT)
  const micStart = micStarted.length ? ms(micStarted[micStarted.length - 1].ts) : null

  const fmt = (x: number | null): string => x === null ? '—' : `${Math.round(x)} ms`
  const metrics: Array<[string, number | null]> = [
    ['you spoke → transcript in full', finalT !== null && micStart !== null ? finalT - micStart : null],
    ['answer started → first token', started !== null && firstDelta !== null ? firstDelta - started : null],
    ['answer started → first audio', started !== null && speechStart !== null ? speechStart - started : null],
    ['answer started → answer complete', started !== null && completed !== null ? completed - started : null],
  ]

  const interruptions = ofTurn('assistant.interrupted').length
  const audioChunks = ofTurn('assistant.audio.chunk').length
  const errs = (byType['provider.error'] ?? []).slice(-3)
  const anyErr = (byType['assistant.error'] ?? []).slice(-3)

  const micStage = micState === 'live'
    ? (t('user.speech_started') !== null && (t('user.speech_started') as number) > (t('user.speech_stopped') ?? -1)
      ? 'hearing you now' : 'waiting for speech')
    : 'not receiving'
  const sttStage = heard.length
    ? { text: `heard: ${heard[heard.length - 1].payload.text ?? ''}`.slice(0, 120), tone: 'ok' as 'ok' }
    : partial.length
      ? { text: `partial: ${partial[partial.length - 1].payload.text ?? ''}`.slice(0, 120), tone: 'ok' as 'ok' }
      : { text: 'no transcript events — STT engine off means nothing to show', tone: 'warn' as 'warn' }
  const llmStage = thinking
    ? { text: 'generating…', tone: 'warn' as 'warn' }
    : liveReply.length
      ? { text: `streaming — ${liveReply.length} characters so far`, tone: 'ok' as 'ok' }
      : completed !== null
        ? { text: 'answer ready', tone: 'ok' as 'ok' }
        : heard.length && !autoReply
          ? { text: 'words heard, no answer started — spoken answers need a TTS engine; send the turn with the text you said', tone: 'warn' as 'warn' }
          : { text: 'waiting', tone: undefined as undefined }
  // ADR-086. This row used to read the LISTENER'S mic state (the `speaking` flag, set
  // by user.speech_started) as if it described the assistant's voice, so it said
  // "speaking" while the person was talking and the assistant was silent. The voice
  // reports for itself now. The claim stays narrow: audio was produced for this
  // reply and queued for the downlink. Nothing reports back from a browser speaker,
  // so this row does not say anyone heard it.
  const firstAudioMs = started !== null && speechStart !== null ? speechStart - started : null
  const ttsStage = speechStart !== null
    ? {
      text: firstAudioMs === null
        ? 'voice produced audio for this reply (whether it reached your speakers is not reported back)'
        : `voice produced audio — first chunk ${fmt(firstAudioMs)} after the answer started (delivery to your speakers is not reported back)`,
      tone: 'ok' as 'ok',
    }
    : audioChunks > 0
      ? { text: `${audioChunks} chunks delivered — reply finished`, tone: 'ok' as 'ok' }
      : { text: 'no audio event for this reply — silent reply, or the voice stage died (see Provider trouble below)', tone: 'warn' as 'warn' }


  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Conversation Inspector</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            The live pipeline, stage by stage — every state and number below comes from real event
            timestamps on this very session; nothing here is estimated. Open the Voice Studio to start
            a conversation, then watch this page to see which stage is slow or failing.
          </p>
        </div>
        {/* Live region: this row exists precisely because its contents change on
            their own. Without aria-live the change is silent to a screen reader.
            (ADR-089) */}
        <div role="status" aria-live="polite" className="flex flex-wrap gap-2 justify-end">
          {error && <span className="vf-chip-err">session read failed</span>}
          <span className={status === 'connected' ? 'vf-chip-ok' : 'vf-chip-err'}>session: {status}</span>
          <span className="vf-chip-idle">events read: {ev.length} · turn {cur || '—'}</span>
          {cur && <span className="vf-chip-ok">turn measurable: {fmt(finalT)}</span>}
          {(errs.length + anyErr.length) > 0 && <span className="vf-chip-err">trouble logged: {errs.length + anyErr.length}</span>}
        </div>
      </div>

      <div className="vf-stack">
        {error && <div role="alert" className="text-sm text-[var(--vf-err)]">{error}</div>}
        {status !== 'connected' && (
          <div className="text-sm text-[var(--vf-ink-dim)]">
            Not connected — start a session on the Voice Studio and this inspector reads its live events.
          </div>
        )}

        {/* four live stages side by side (plain grid, documented card class) */}
        <div className="grid grid-cols-4 gap-x-4 gap-y-2 text-sm">
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Microphone</div>
            <span role="status" aria-live="polite" className={micState === 'live' ? 'vf-chip-ok' : 'vf-chip-idle'}>{micStage}</span>
          </div>
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Speech recognition</div>
            <span role="status" aria-live="polite" className={chipCls(sttStage.tone)}>{sttStage.text}</span>
          </div>
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Language model</div>
            <span role="status" aria-live="polite" className={chipCls(llmStage.tone)}>{llmStage.text}</span>
          </div>
          <div className="vf-card space-y-2">
            <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Text-to-speech</div>
            <span role="status" aria-live="polite" className={chipCls(ttsStage.tone)}>{ttsStage.text}</span>
          </div>
        </div>

        {cur && (
          <div className="vf-card space-y-2">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">This turn — measured</div>
            <div className="vf-kv">
              {metrics.map(([label, val]) => (
                <div key={label}>
                  {label} <span className="font-mono">{fmt(val)}</span>
                </div>
              ))}
              <div>interruptions detected <span className="font-mono">{interruptions}</span></div>
              <div>audio chunks over the control channel (the browser downlink is WebRTC, so this stays 0) <span className="font-mono">{audioChunks}</span></div>
            </div>
            <div className="vf-warnbox">
              A dash means that stage has no event pair on this turn yet — nothing here is filled in from
              another turn or estimated.
            </div>
          </div>
        )}

        {(errs.length > 0 || anyErr.length > 0) && (
          <div className="vf-card space-y-2">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">Provider trouble</div>
            {[...errs, ...anyErr].map((e, i) => (
              <div key={i} className="text-xs text-[var(--vf-err)]">
                <span className="font-mono">{new Date(e.ts).toLocaleTimeString()}</span>{' '}
                <span className="font-mono">{JSON.stringify(e.payload)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
