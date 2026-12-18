import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { useSession } from '../lib/session'
import { listAudioDevices, supportsSinkId } from '../lib/webrtc'

type Stats = {
  session_id: string
  connection_state: string
  audio_frames_in: number
  pcm_bytes_16k_mono_in: number
  vad_speech_segments: number
  audio_frames_out: number
  audio_frames_out_silent: number
  out_buffered_seconds: number
  out_dropped_seconds: number
  out_flushed_seconds: number
}

/** RMS level meter fed by a WebAudio AnalyserNode on a real MediaStream. */
function LevelMeter({ stream, label, empty }: { stream: MediaStream | null; label: string; empty: string }) {
  const [level, setLevel] = useState(0)
  const [peak, setPeak] = useState(0)
  useEffect(() => {
    setLevel(0)
    setPeak(0)
    if (!stream) return
    let raf = 0
    let ctx: AudioContext | null = null
    let decay = 0
    try {
      ctx = new AudioContext()
      void ctx.resume().catch(() => {})
      const src = ctx.createMediaStreamSource(stream)
      const an = ctx.createAnalyser()
      an.fftSize = 1024
      src.connect(an) // meter only — deliberately NOT connected to output (no monitoring echo)
      const buf = new Uint8Array(an.fftSize)
      const tick = () => {
        an.getByteTimeDomainData(buf)
        let sum = 0
        for (let i = 0; i < buf.length; i++) {
          const v = (buf[i] - 128) / 128
          sum += v * v
        }
        const rms = Math.sqrt(sum / buf.length)
        setLevel(Math.min(1, rms * 3))
        decay = Math.max(decay * 0.97, rms)
        setPeak(Math.min(1, decay * 3))
        raf = requestAnimationFrame(tick)
      }
      raf = requestAnimationFrame(tick)
      return () => {
        cancelAnimationFrame(raf)
        src.disconnect()
        void ctx?.close().catch(() => {})
      }
    } catch {
      return () => cancelAnimationFrame(raf)
    }
  }, [stream])
  return (
    <div className="flex items-center gap-3">
      <span className="text-sm text-[var(--vf-ink-dim)] w-28 shrink-0">{label}</span>
      {stream ? (
        <div className="relative h-3 flex-1 max-w-xs rounded bg-[var(--vf-line)] overflow-hidden">
          <div className="absolute inset-y-0 left-0 bg-[var(--vf-accent)] transition-[width] duration-75" style={{ width: `${level * 100}%` }} />
          <div className="absolute inset-y-0 w-0.5 bg-[var(--vf-accent-2)]" style={{ left: `${peak * 100}%` }} title="held peak" />
        </div>
      ) : (
        <span className="text-xs text-[var(--vf-idle)]">{empty}</span>
      )}
    </div>
  )
}

export default function AudioPage() {
  const {
    sessionId, micStream, remoteStream, micState,
    inputDeviceId, setInputDevice, outputDeviceId, setOutputDevice, sinkError,
    micGain, setMicGain,
    capEcho, capNoise, capAgc, setCapture, captureSupport,
  } = useSession()
  const [sid, setSid] = useState<string>(() => sessionId ?? localStorage.getItem('vf_last_session_id') ?? '')
  const [stats, setStats] = useState<Stats | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [live, setLive] = useState(true)
  const [inputs, setInputs] = useState<MediaDeviceInfo[]>([])
  const [outputs, setOutputs] = useState<MediaDeviceInfo[]>([])
  const [monitor, setMonitor] = useState(false)
  const [rec, setRec] = useState<{ active: boolean; files: { name: string; bytes: number }[] } | null>(null)
  const [recMsg, setRecMsg] = useState<string | null>(null)
  const [disk, setDisk] = useState<{ recordings: { session_id: string; files: { name: string; bytes: number }[]; bytes: number; mtime: number; active: boolean }[]; total_bytes: number; retention: { max_sessions: number; policy: string; swept_at: string } } | null>(null)
  const monRef = useRef<HTMLAudioElement | null>(null)
  const sidRef = useRef(sid)
  sidRef.current = sid

  useEffect(() => {
    if (sessionId) setSid(sessionId)
  }, [sessionId])

  // Local mic monitoring: play back exactly what we SEND (post-gain stream).
  useEffect(() => {
    const el = monRef.current
    if (!el) return
    if (monitor && micStream) {
      el.srcObject = micStream
      void el.play().catch(() => {})
      if (outputDeviceId && typeof (el as any).setSinkId === 'function') {
        void (el as any).setSinkId(outputDeviceId).catch(() => {})
      }
    } else {
      el.pause()
      el.srcObject = null
    }
  }, [monitor, micStream, outputDeviceId])

  // Device list: labels only exist after mic permission, so refresh when mic goes live.
  useEffect(() => {
    let stop = false
    const load = async () => {
      try {
        const d = await listAudioDevices()
        if (!stop) { setInputs(d.inputs); setOutputs(d.outputs) }
      } catch { /* enumerateDevices can fail in odd browsers; selects just stay empty */ }
    }
    void load()
    return () => { stop = true }
  }, [micState])

  useEffect(() => {
    if (!live || !sid) { setStats(null); return }
    let stop = false
    const poll = async () => {
      while (!stop) {
        try {
          const s = await api.webrtc.stats(sidRef.current)
          if (!stop) { setStats(s); setNote(null) }
        } catch (e) {
          const msg = String(e)
          if (!stop) { setStats(null); setNote(msg.includes('404') ? 'No WebRTC connection for that session — enable the mic on the Voice page, or the session has ended.' : msg) }
        }
        await new Promise((r) => setTimeout(r, 2000))
      }
    }
    void poll()
    return () => { stop = true }
  }, [live, sid])

  const loadRec = async () => {
    if (!sid) { setRec(null); return }
    try { setRec(await api.webrtc.recordings(sid)) } catch { setRec(null) }
  }
  useEffect(() => { void loadRec() }, [sid]) // eslint-disable-line react-hooks/exhaustive-deps

  const loadDisk = async () => {
    try { setDisk(await api.webrtc.recordingsAll()) } catch { setDisk(null) }
  }
  useEffect(() => { void loadDisk() }, [])

  async function deleteDisk(sidToDelete: string) {
    if (!window.confirm(`Delete ALL recordings for session ${sidToDelete}? This cannot be undone.`)) return
    setRecMsg(null)
    try {
      await api.webrtc.recordingDelete(sidToDelete)
      setRecMsg(`Deleted recordings for ${sidToDelete}.`)
    } catch (e) {
      setRecMsg(String((e as Error)?.message ?? e))
    }
    await loadDisk()
    await loadRec()
  }

  async function toggleRecording() {
    if (!sid) { setRecMsg('Enter a session id first (start a session on the Voice page).'); return }
    setRecMsg(null)
    try {
      const r = await api.webrtc.recording(sid, !(rec?.active))
      setRecMsg(r.note ?? (r.recording ? 'Recording — the WAV files grow live on the server disk.' : 'Recording stopped; files finalized.'))
      await loadRec()
      await loadDisk()
    } catch (e) {
      setRecMsg(String((e as Error)?.message ?? e))
      await loadRec()
      await loadDisk()
    }
  }

  const Row = ({ label, value, hint }: { label: string; value: string; hint?: string }) => (
    <div className="flex justify-between gap-4 py-1 border-b border-[var(--vf-line)] last:border-0">
      <span className="text-[var(--vf-ink-dim)]">{label}{hint && <span className="block text-xs text-[var(--vf-idle)]">{hint}</span>}</span>
      <span className="font-mono text-right text-[var(--vf-ink)]">{value}</span>
    </div>
  )

  const selectCls = 'bg-zinc-950 border border-zinc-700 rounded-md px-2 py-1.5 text-sm max-w-xs w-full'
  const labelsKnown = inputs.some((d) => d.label !== '')

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Audio link</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Real server-side counters for one session's WebRTC audio path (your mic → 16 kHz PCM → VAD,
            and the assistant downlink), plus browser-side device selection and level meters.{' '}
            <span>
              {stats
                ? <>Counters read for session <span className="font-mono">{stats.session_id}</span>: {stats.connection_state} ·
                   <span className="font-mono">{(stats.pcm_bytes_16k_mono_in / 32000).toFixed(1)} s</span> of mic audio in ·
                   <span className="font-mono">{stats.vad_speech_segments}</span> speech segments seen.</>
                : <>No counters in hand yet — pick a session below and the page reads them every 2 seconds.</>}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {note && <span className="vf-chip-warn">counter read: {note}</span>}
          {stats && <span className="vf-chip-ok">counters live</span>}
          {!stats && !note && <span className="vf-chip-idle">counters: waiting for a session</span>}
          <span className="vf-chip-idle">auto-refresh: {live ? 'on, every 2 s' : 'off'}</span>
          {sinkError && <span className="vf-chip-err">output switch failed</span>}
        </div>
      </div>

      <div className="vf-stack">
        <div className="vf-card space-y-2">
          <div className="text-xs uppercase tracking-wide text-[var(--vf-ink-dim)] mb-1">Which session</div>
          <div className="flex items-center gap-2">
            <input
              value={sid}
              onChange={(e) => setSid(e.target.value.trim())}
              aria-label="the session to watch"
              placeholder="session id (e.g. sess-…)"
              className="bg-zinc-950 border border-zinc-700 rounded-md px-3 py-2 text-sm font-mono w-64"
            />
            <label className="flex items-center gap-2 text-sm text-[var(--vf-ink-dim)]">
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
              auto-refresh (2 s)
            </label>
          </div>
          <div className="text-xs text-[var(--vf-ink-dim)]">
            Start a session and enable the mic on the Voice page, then watch things move here.
          </div>
        </div>

        {stats && (
          <div className="vf-card space-y-2 max-w-xl">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">Server counters — read now</div>
            <Row label="Connection state" value={stats.connection_state} />
            <Row label="Mic frames in" value={String(stats.audio_frames_in)} hint="20 ms WebRTC frames received" />
            <Row label="Mic audio in" value={`${(stats.pcm_bytes_16k_mono_in / 32000).toFixed(1)} s`} hint="resampled 16 kHz mono PCM (bytes ÷ 32000/s)" />
            <Row label="VAD speech segments" value={String(stats.vad_speech_segments)} hint="utterances detected (fed to STT when an engine is on)" />
            <Row label="Downlink frames sent" value={String(stats.audio_frames_out)} hint="includes pacing frames while idle" />
            <Row label="…of which silent" value={String(stats.audio_frames_out_silent)} hint="track stays alive with silence when the assistant has nothing to say — honest counter" />
            <Row label="Assistant audio buffered" value={`${stats.out_buffered_seconds.toFixed(2)} s`} hint="synthesized but not yet sent to the browser" />
            <Row label="…audio the assistant lost" value={`${stats.out_dropped_seconds.toFixed(2)} s`}
              hint={stats.out_dropped_seconds > 0
                ? 'spoken audio that never reached you — the downlink ran out of room. This should be 0.00'
                : '0.00 means no spoken audio was thrown away. A long reply waits for you to catch up instead of skipping ahead'} />
            <Row label="…audio you interrupted" value={`${stats.out_flushed_seconds.toFixed(2)} s`}
              hint="counted apart from a loss: you barged in, so the rest was stopped on purpose" />
          </div>
        )}

        <div className="vf-card max-w-xl space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Devices &amp; levels (browser side)</div>
          <div>
            <div className="text-xs text-[var(--vf-ink-dim)] mb-1">Input device (applies the next time you enable the mic)</div>
            <select aria-label="the input device" value={inputDeviceId} onChange={(e) => setInputDevice(e.target.value)} className={selectCls}>
              <option value="">System default</option>
              {inputs.map((d) => (
                <option key={d.deviceId} value={d.deviceId}>{d.label || `Microphone (${d.deviceId.slice(0, 8)}…)`}</option>
              ))}
            </select>
            {!labelsKnown && inputs.length > 0 && (
              <div className="text-xs text-[var(--vf-idle)] mt-1">Device names are hidden until the microphone permission is granted at least once.</div>
            )}
          </div>
          <div>
            <div className="text-xs text-[var(--vf-ink-dim)] mb-1">Output device (applies immediately to assistant audio)</div>
            {supportsSinkId() ? (
              <select aria-label="the output device" value={outputDeviceId} onChange={(e) => setOutputDevice(e.target.value)} className={selectCls}>
                <option value="">System default</option>
                {outputs.map((d) => (
                  <option key={d.deviceId} value={d.deviceId}>{d.label || `Speakers (${d.deviceId.slice(0, 8)}…)`}</option>
                ))}
              </select>
            ) : (
              <div className="text-sm text-[var(--vf-warn)]">This browser can't switch output devices (Chrome/Edge needed). Assistant audio keeps playing through the system default.</div>
            )}
            {sinkError && <div className="text-xs text-[var(--vf-err)] mt-1">{sinkError}</div>}
          </div>
          <div>
            <div className="text-xs text-[var(--vf-ink-dim)] mb-1">
              Input gain (software, applied before sending): <span className="font-mono">{micGain.toFixed(2)}×</span>
            </div>
            <input
              aria-label="input gain"
              type="range" min={0} max={2} step={0.05} value={micGain}
              onChange={(e) => setMicGain(parseFloat(e.target.value))}
              className="w-full max-w-xs accent-[var(--vf-accent)]"
            />
            <div className="text-xs text-[var(--vf-idle)] mt-1">
              Applies live. What the server (VAD, STT, recording) receives is post-gain — the mic meter below reads
              the same post-gain stream, so at 0.00× it goes flat and the server truly hears nothing. Browser echo /
              noise handling still runs before this stage.
            </div>
          </div>
          <div>
            <label className="flex items-center gap-2 text-sm text-[var(--vf-ink)]">
              <input type="checkbox" checked={monitor} onChange={(e) => setMonitor(e.target.checked)} />
              Monitor my mic locally (post-gain)
            </label>
            <div className="text-xs text-[var(--vf-idle)] mt-1">
              Plays back exactly what you send, through the output device above. Use headphones — speakers feeding
              the mic can make the assistant hear itself.
            </div>
            <audio ref={monRef} autoPlay playsInline className="hidden" />
          </div>
          <div className="space-y-2">
            <LevelMeter stream={micStream} label="Mic input" empty="no live mic — enable it on the Voice page" />
            <LevelMeter stream={remoteStream} label="Assistant out" empty="no downlink yet (needs voice replies + a TTS engine)" />
          </div>
          <div className="vf-warnbox">
            Meters read the actual streams via WebAudio analyzers (RMS), not fake animations — a silent stream shows
            a flat bar. The mic meter reads the post-gain send stream (what the server actually receives).
          </div>
        </div>

        <div className="vf-card max-w-xl space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Capture profile — this browser's environment</div>
          <p className="text-xs text-[var(--vf-ink-dim)]">
            Device, gain, and these three browser-side capture requests together form one
            environment profile, remembered per browser and re-applied every time the mic opens —
            including when the watchdog reconnects it. The browser keeps the final word on honoring:
          </p>
          <label className="flex items-center gap-2 text-sm text-[var(--vf-ink)]">
            <input type="checkbox" checked={capEcho} onChange={(e) => setCapture(e.target.checked, capNoise, capAgc)} />
            Echo cancellation
          </label>
          <label className="flex items-center gap-2 text-sm text-[var(--vf-ink)]">
            <input type="checkbox" checked={capNoise} onChange={(e) => setCapture(capEcho, e.target.checked, capAgc)} />
            Noise suppression
          </label>
          <label className="flex items-center gap-2 text-sm text-[var(--vf-ink)]">
            <input type="checkbox" checked={capAgc} onChange={(e) => setCapture(capEcho, capNoise, e.target.checked)} />
            Browser auto gain control (LocFinch's own slider above is separate)
          </label>
          <div className="text-xs text-[var(--vf-ink)]">
            {captureSupport
              ? `this browser reports: echo ${captureSupport.echo} · noise ${captureSupport.noise} · auto-gain ${captureSupport.agc}`
              : 'open the mic once to read what this browser reports honoring'}
          </div>
          <div className="vf-warnbox">
            Sample rates, honestly: the browser captures at its device's native rate; the server resamples to
            16 kHz mono PCM for VAD/STT/recording — every recording file above is 16 kHz. If the link drops,
            the mic watchdog re-offers automatically (up to 5 times, with backoff, no second permission prompt)
            and the mic state shows "Link lost — re-offering"; after that it says "press Retry".
          </div>
        </div>

        <div className="vf-card max-w-xl space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Call recording (server-side)</div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => void toggleRecording()}
              className={rec?.active ? 'vf-btn-danger' : 'vf-btn'}
            >
              {rec?.active ? 'Stop the recording' : 'Record this call'}
            </button>
            {rec?.active && <span className="text-xs text-[var(--vf-err)]">recording — the WAV files grow live on the server disk</span>}
          </div>
          {recMsg && <div className="text-sm text-[var(--vf-warn)]">{recMsg}</div>}
          {rec && rec.files.length > 0 && (
            <div className="space-y-1">
              {rec.files.map((f) => (
                <div key={f.name} className="flex items-center justify-between gap-3 text-sm">
                  <span className="font-mono text-[var(--vf-ink)]">{f.name} <span className="text-[var(--vf-ink-dim)]">({(f.bytes / 1024).toFixed(0)} KiB)</span></span>
                  <button
                    onClick={() => void api.webrtc.downloadRecording(sid, f.name).catch((e) => setRecMsg(String(e?.message ?? e)))}
                    className="vf-btn"
                  >
                    Save it
                  </button>
                </div>
              ))}
            </div>
          )}

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-3">
              <div className="vf-kv">
                <div>recordings on disk <span className="font-mono">{disk ? `${disk.recordings.length} session(s), ${(disk.total_bytes / 1024).toFixed(0)} KiB total` : '— loading…'}</span></div>
                <div>retention (ADR-059) <span className="font-mono">{disk ? (disk.retention.max_sessions > 0 ? `keeps the newest ${disk.retention.max_sessions} sessions' audio; ${disk.retention.swept_at}` : `off — every session's audio stays until you delete it`) : '— loading…'}</span></div>
              </div>
              <button
                onClick={() => void loadDisk()}
                className="vf-btn"
              >
                Read the disk again
              </button>
            </div>
            {disk?.recordings.map((r) => (
              <div key={r.session_id} className="flex items-center justify-between gap-2 text-xs">
                <span className="font-mono text-[var(--vf-ink)] truncate" title={r.session_id}>
                  {r.session_id}{r.active && <span className="text-[var(--vf-err)]"> · recording now</span>}
                </span>
                <span className="text-[var(--vf-ink-dim)] whitespace-nowrap">
                  {new Date(r.mtime * 1000).toLocaleString()} · {(r.bytes / 1024).toFixed(0)} KiB
                </span>
                <span className="flex gap-1 whitespace-nowrap">
                  {r.files.map((f) => (
                    <button
                      key={f.name}
                      onClick={() => void api.webrtc.downloadRecording(r.session_id, f.name).catch((e) => setRecMsg(String(e?.message ?? e)))}
                      className="vf-btn"
                    >
                      Save {f.name.replace('.wav', '')}
                    </button>
                  ))}
                  <button
                    onClick={() => void deleteDisk(r.session_id)}
                    disabled={r.active}
                    title={r.active ? 'Stop the recording first' : 'Delete this session\'s whole recording folder'}
                    className="vf-btn-danger disabled:opacity-40"
                  >
                    Delete the folder
                  </button>
                </span>
              </div>
            ))}
          </div>
          <div className="vf-warnbox">
            Recording attaches to the LIVE WebRTC connection and writes two 16 kHz mono WAVs on the server
            (recordings/&lt;session&gt;/): mic.wav — exactly what VAD/STT hear — and assistant.wav — exactly what the
            downlink sent, silence included. Two separate tracks on purpose: uplink and downlink share no
            sample-accurate common clock, so a single "mixed" file would fake an alignment we don't have.
            Files persist after the call, and retention (ADR-059) decides what stays: only the newest sessions
            inside the cap printed above keep their audio, older finished sessions are swept at start-up and
            whenever a recording stops, and a session that is still recording is never swept. Delete one above
            when you're done with it; LF_RECORDING_MAX_SESSIONS=0 turns the cap off.
          </div>
        </div>
      </div>
    </div>
  )
}
