import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { api } from './api'
import { describeMicError, startMic, type MicHandle, type MicState } from './webrtc'

export type Ev = { v: number; type: string; turn_id?: string; ts: string; payload: Record<string, any> }
export type Msg = { role: 'user' | 'assistant'; text: string; interrupted?: boolean; stt?: string }
export type SessPolicy = { profile_id: string; interruption_mode: string; smart_speech_ms: number; vad_override?: Record<string, number>; ha_allowed_entities?: string[]; ha_confirm_entities?: string[] }
export type PendingConfirm = { confirm_id: string; name: string; args: Record<string, any>; turn_id: string; expires_in_s: number }

type SessionCtx = {
  status: 'idle' | 'connecting' | 'connected' | 'closed'
  sessionId: string | null
  error: string | null
  events: Ev[]
  history: Msg[]
  liveReply: string
  thinking: boolean
  input: string
  setInput: (s: string) => void
  micState: MicState
  micError: string | null
  speaking: boolean
  ttsEngine: string | null
  autoReply: boolean  // server starts a turn from a heard sentence only when a TTS engine runs (mirrors the server gate)
  voiceReplies: boolean
  setVoiceReplies: (b: boolean) => void
  voice: string                        // the voice this conversation answers in ('' = the engine's own)
  setVoice: (v: string) => void        // persisted per browser; live from the next sentence spoken
  sess: SessPolicy | null
  pendingConfirms: PendingConfirm[]
  resolveConfirm: (confirmId: string, approve: boolean) => Promise<void>
  audioElRef: React.MutableRefObject<HTMLAudioElement | null>
  micStream: MediaStream | null     // live capture (for the input level meter)
  remoteStream: MediaStream | null  // assistant downlink (for the output meter)
  inputDeviceId: string
  setInputDevice: (id: string) => void   // persists; applies when mic is (re)enabled
  outputDeviceId: string
  setOutputDevice: (id: string) => void  // persists; applies immediately via setSinkId
  sinkError: string | null
  micGain: number                       // software input gain 0..2, persisted
  setMicGain: (g: number) => void       // applies live on a running mic + persists
  capEcho: boolean                      // getUserMedia capture requests, persisted per browser
  capNoise: boolean
  capAgc: boolean
  setCapture: (echo: boolean, noise: boolean, agc: boolean) => void
  captureSupport: { echo: string; noise: string; agc: string } | null // browser-reported honoring, read back
  start: () => Promise<void>
  stop: () => Promise<void>
  toggleMic: () => Promise<void>
  sendTurn: () => Promise<void>
  interrupt: () => Promise<void>
}

const Ctx = createContext<SessionCtx | null>(null)

export function useSession(): SessionCtx {
  const c = useContext(Ctx)
  if (!c) throw new Error('useSession outside SessionProvider')
  return c
}

/**
 * Owns the live session (control WS, mic PeerConnection, downlink audio, event
 * fold) at APP level, so navigating between pages never tears it down.
 * Cleanup on unmount only happens when the whole app goes away.
 */
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<SessionCtx['status']>('idle')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Which stage a session-level complaint came from, so the stage that starts
  // working again can retract its own message instead of leaving a stale claim
  // on screen (ADR-079). A ref, not state: handleEvent reads it in the same
  // event pass that sets it, and nothing renders it on its own. Each stage that is
  // allowed to report a failure also gets to take it back when it works again: a
  // transcript retracts the ear's complaint, and the first audio of a reply
  // retracts the voice's (assistant.speech.started, ADR-086). A turn failure is the
  // one that stays, because nothing later in the same call proves the model call
  // succeeded.
  const errStageRef = useRef<string | null>(null)
  const [events, setEvents] = useState<Ev[]>([])
  const [history, setHistory] = useState<Msg[]>([])
  const [liveReply, setLiveReply] = useState('')
  const [thinking, setThinking] = useState(false)
  const [input, setInput] = useState('')
  const [micState, setMicState] = useState<MicState>('off')
  const [micError, setMicError] = useState<string | null>(null)
  const [speaking, setSpeaking] = useState(false)
  const [ttsEngine, setTtsEngine] = useState<string | null>(null)
  const [voiceReplies, setVoiceReplies] = useState(true)
  // The voice this conversation answers in (ADR-064). Per browser, like the mic
  // settings; '' means "whatever the configured engine was built with".
  const [voice, setVoiceState] = useState(localStorage.getItem('vf_voice') ?? '')
  const setVoice = (v: string) => {
    setVoiceState(v)
    localStorage.setItem('vf_voice', v)
  }
  const [sess, setSess] = useState<SessPolicy | null>(null)
  const [pendingConfirms, setPendingConfirms] = useState<PendingConfirm[]>([])
  const sidRef = useRef<string | null>(null)
  const [micStream, setMicStream] = useState<MediaStream | null>(null)
  const [remoteStream, setRemoteStream] = useState<MediaStream | null>(null)
  const [inputDeviceId, setInputDeviceId] = useState(localStorage.getItem('vf_input_device') ?? '')
  const [micGain, setMicGainState] = useState(() => {
    const g = parseFloat(localStorage.getItem('vf_input_gain') ?? '')
    return Number.isFinite(g) ? Math.max(0, Math.min(2, g)) : 1
  })
  const gainRef = useRef(micGain)
  gainRef.current = micGain
  const [outputDeviceId, setOutputDeviceId] = useState(localStorage.getItem('vf_output_device') ?? '')
  const [sinkError, setSinkError] = useState<string | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const micRef = useRef<MicHandle | null>(null)
  const audioElRef = useRef<HTMLAudioElement | null>(null)
  const turnRef = useRef<string | null>(null)
  const liveRef = useRef('')
  liveRef.current = liveReply
  const inDevRef = useRef(inputDeviceId)
  inDevRef.current = inputDeviceId

  // Browser capture profile (per-browser memory, like devices/gain): what to ask
  // getUserMedia for; the browser still decides what it honors (read back in webrtc).
  const [capEcho, setCapEchoState] = useState((localStorage.getItem('vf_echo') ?? '1') === '1')
  const [capNoise, setCapNoiseState] = useState((localStorage.getItem('vf_noise') ?? '1') === '1')
  const [capAgc, setCapAgcState] = useState((localStorage.getItem('vf_agc') ?? '1') === '1')
  const capRef = useRef({ echo: capEcho, noise: capNoise, agc: capAgc })
  const [captureSupport, setCaptureSupport] = useState<{ echo: string; noise: string; agc: string } | null>(null)

  function setCapture(echo: boolean, noise: boolean, agc: boolean) {
    setCapEchoState(echo)
    setCapNoiseState(noise)
    setCapAgcState(agc)
    capRef.current = { echo, noise, agc }
    localStorage.setItem('vf_echo', echo ? '1' : '0')
    localStorage.setItem('vf_noise', noise ? '1' : '0')
    localStorage.setItem('vf_agc', agc ? '1' : '0')
  }

  function setInputDevice(id: string) {
    setInputDeviceId(id)
    localStorage.setItem('vf_input_device', id) // applied on next mic enable (reopening capture is the honest way)
  }

  function setOutputDevice(id: string) {
    setOutputDeviceId(id)
    localStorage.setItem('vf_output_device', id)
  }

  // Output device applies live to the downlink element (Chrome/Edge support).
  // A remembered device can stop existing on the machine (unplug it, switch
  // displays) — the browser then rejects it by name; say exactly that in words
  // and keep the honest fact that audio still plays through the system default.
  useEffect(() => {
    const el = audioElRef.current as HTMLMediaElement & { setSinkId?: (id: string) => Promise<void> } | null
    if (el && typeof el.setSinkId === 'function') {
      if (outputDeviceId) {
        el.setSinkId(outputDeviceId).catch((e: any) =>
          setSinkError(
            e?.name === 'NotFoundError'
              ? `That remembered speaker no longer exists in this browser — audio plays through the system default instead. Pick another entry (or "System default") in Audio & Devices.`
              : `Output device: ${e?.name ?? e}`
          )
        )
      } else {
        setSinkError(null) // empty = system default, nothing to apply
      }
    }
  }, [outputDeviceId])

  useEffect(() => {
    api.system.status().then((s) => setTtsEngine(s.tts?.engine ?? null)).catch(() => setTtsEngine(null))
    return () => {
      wsRef.current?.close()
      micRef.current?.stop()
    }
  }, [])

  // Keep the backend per-session speak flag in sync with the checkbox.
  useEffect(() => {
    if (sessionId) api.sessions.speak(sessionId, voiceReplies).catch(() => {})
  }, [sessionId, voiceReplies])

  // ...and the voice this conversation answers in. The server reads it per
  // sentence, so a change lands on what is spoken next, never on audio already
  // playing; a session created after the choice is made starts with it.
  useEffect(() => {
    if (sessionId) api.sessions.voice(sessionId, voice).catch(() => {})
  }, [sessionId, voice])

  function handleEvent(ev: Ev) {
    setEvents((e) => [...e, ev].slice(-200))
    const cur = turnRef.current
    switch (ev.type) {
      case 'assistant.thinking':
        setThinking(true)
        break
      case 'assistant.response.started':
        turnRef.current = ev.turn_id ?? null
        setLiveReply('')
        setThinking(false)
        break
      case 'assistant.text.delta':
        if (ev.turn_id === cur) setLiveReply((t) => t + (ev.payload.text ?? ''))
        break
      case 'assistant.response.completed':
        if (ev.turn_id === cur) {
          setHistory((h) => [...h, { role: 'assistant', text: ev.payload.text ?? '' }])
          setLiveReply('')
        }
        break
      case 'assistant.interrupted':
        if (cur && ev.turn_id === cur) {
          setHistory((h) => [...h, { role: 'assistant', text: liveRef.current, interrupted: true }])
          setLiveReply('')
        }
        setThinking(false)
        break
      case 'assistant.error':
        setError(String(ev.payload.message ?? 'assistant error'))
        errStageRef.current = 'turn'
        setThinking(false)
        break
      case 'provider.error':
        // A stage died while the turn itself survived or did not exist: the ear
        // (stt), the voice (tts) or the model call (llm). The server sends one
        // per call and names the stage; on the voice page this is the only
        // notice a person gets that a part of the pipeline is gone (ADR-079).
        setError(String(ev.payload.message ?? 'provider error'))
        errStageRef.current = String(ev.payload.stage ?? 'provider')
        break
      case 'assistant.speech.started':
        // The voice produced audio for a reply and handed it to the server's
        // downlink (ADR-086). That is proof the voice stage works, so a "the voice
        // engine failed" line would now be a false claim: the stage that recovered
        // retracts its own report, exactly as a transcript retracts an stt one. It
        // does not claim the listener heard anything -- past the server that is
        // WebRTC's business, and nothing reports back from a browser speaker.
        if (errStageRef.current === 'tts') {
          errStageRef.current = null
          setError(null)
        }
        break
      case 'session.closed':
        // The server ended this session (reaper after abandonment, another tab,
        // or a hang-up). Stop presenting it as live: every next action would 404.
        setStatus('closed')
        setThinking(false)
        setLiveReply('')
        setSess(null)
        setSpeaking(false)
        setPendingConfirms([])
        setError('This session was closed on the server — open the Voice page to start a new one.')
        errStageRef.current = null
        sidRef.current = null
        setSessionId(null)
        break
      case 'user.speech_started':
        setSpeaking(true)
        break
      case 'user.speech_stopped':
        setSpeaking(false)
        break
      case 'user.transcript.final':
        // Segment-mode STT only (server sends these when an STT engine is enabled)
        if (errStageRef.current === 'stt') {
          // A transcript is proof the ear works again. Leaving "speech recognition
          // failed" on the screen would itself be a false claim now, so the stage
          // that recovered retracts its own report.
          errStageRef.current = null
          setError(null)
        }
        setHistory((h) => [...h, { role: 'user', text: ev.payload.text ?? '', stt: ev.payload.engine }])
        break
      case 'tool.confirm.required':
      case 'tool.confirm.resolved':
        // Re-read the session (authoritative list) rather than trusting one event;
        // independent of generation IDs on purpose: a barge-in must not hide a
        // still-live pending action.
        if (sidRef.current)
          api.sessions.get(sidRef.current)
            .then((s) => setPendingConfirms(s.pending_confirms ?? []))
            .catch(() => {})
        break
    }
  }

  async function start() {
    setError(null)
    errStageRef.current = null
    setEvents([])
    setHistory([])
    setPendingConfirms([])
    setStatus('connecting')
    try {
      const s = await api.sessions.create(undefined, voice || undefined)
      setSessionId(s.session_id)
      sidRef.current = s.session_id
      setSess({ profile_id: s.profile_id, interruption_mode: s.interruption_mode, smart_speech_ms: s.smart_speech_ms, vad_override: s.vad_override, ha_allowed_entities: s.ha_allowed_entities, ha_confirm_entities: s.ha_confirm_entities })
      localStorage.setItem('vf_last_session_id', s.session_id)
      // The socket opens with a single-use pass rather than a credential that lives as
      // long as the session (ADR-071). A browser cannot put a header on a WebSocket
      // handshake, so the address carries something that is spent the moment it is
      // used and dead 30 seconds later whether it was used or not.
      const t = await api.sessions.wsTicket(s.session_id)
      const ws = new WebSocket(
        `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/control?session_id=${s.session_id}&ticket=${t.ticket}`,
      )
      wsRef.current = ws
      ws.onopen = () => setStatus('connected')
      ws.onclose = () => {
        setStatus((st) => (st === 'closed' ? st : 'idle'))
        // A channel we still believed in just died on its own (backend restart,
        // dropped tab). The session may or may not still exist server-side, so
        // the page must stop presenting it as usable: no live chip, no policy
        // chip, no id an action could target, and words saying what happened.
        if (sidRef.current) {
          sidRef.current = null
          setSessionId(null)
          setSess(null)
          setThinking(false)
          setLiveReply('')
          setSpeaking(false)
          setPendingConfirms([])
          turnRef.current = null
          setError('This page lost its control channel to the session (a backend restart, or the page was left) — the server knows whether the session survived. Start a new session from the Voice page.')
        }
      }
      ws.onmessage = (m) => handleEvent(JSON.parse(m.data))
    } catch (e) {
      setStatus('idle')
      setError(String(e))
    }
  }

  async function stop() {
    micRef.current?.stop()
    micRef.current = null
    setMicState('off')
    setMicStream(null)
    setSpeaking(false)
    const sid = sessionId
    // Clear what the page believes BEFORE closing the channel: onclose fires
    // asynchronously, and it only complains about a channel it still owned.
    sidRef.current = null
    setSessionId(null)
    setStatus('closed')
    wsRef.current?.close()
    wsRef.current = null
    setRemoteStream(null)
    if (sid) await api.sessions.close(sid).catch(() => {})
    setSess(null)
    setPendingConfirms([])
    turnRef.current = null
  }

  async function resolveConfirm(confirmId: string, approve: boolean) {
    if (!sessionId) return
    try {
      await api.sessions.confirm(sessionId, confirmId, approve)
    } catch (e) {
      setError(String(e))
    }
    const s = await api.sessions.get(sessionId).catch(() => null)
    if (s) setPendingConfirms(s.pending_confirms ?? [])
  }

  async function toggleMic() {
    if (!sessionId) return
    if (micRef.current) {
      micRef.current.stop()
      micRef.current = null
      setMicState('off')
      setMicStream(null)
      setSpeaking(false)
      return
    }
    setMicError(null)
    try {
      micRef.current = await startMic(sessionId, api.webrtc.offer, (s, err) => {
        setMicState(s)
        if (err) setMicError(`Mic connection: ${err}`)
        if (s === 'live') setMicError(null)
        if (s === 'error') {
          setSpeaking(false)
          setMicStream(null)
          micRef.current = null // watchdog gave up -> Retry mic starts fresh
        }
      }, (remote) => {
        setRemoteStream(remote)
        const el = audioElRef.current
        if (el && el.srcObject !== remote) {
          el.srcObject = remote
          el.play().catch(() => {})
        }
      }, { inputDeviceId: inDevRef.current || undefined, inputGain: gainRef.current, echoCancellation: capRef.current.echo, noiseSuppression: capRef.current.noise, autoGainControl: capRef.current.agc })
      if (micRef.current) setMicStream(micRef.current.stream)
      setCaptureSupport(micRef.current ? micRef.current.support : null)
    } catch (e) {
      setMicState('error')
      setMicError(describeMicError(e))
    }
  }

  async function sendTurn() {
    if (!sessionId || !input.trim()) return
    setHistory((h) => [...h, { role: 'user', text: input.trim() }])
    try {
      await api.sessions.turn(sessionId, input.trim())
    } catch (e) {
      setError(String(e))
    }
    setInput('')
  }

  async function interrupt() {
    if (sessionId) await api.sessions.interrupt(sessionId).catch(() => {})
  }

  function setMicGain(g: number) {
    const v = Math.max(0, Math.min(2, g))
    setMicGainState(v)
    localStorage.setItem('vf_input_gain', String(v))
    micRef.current?.setGain(v) // live on a running mic
  }

  return (
    <Ctx.Provider
      value={{
        status, sessionId, error, events, history, liveReply, thinking,
        input, setInput, micState, micError, speaking, ttsEngine,
        autoReply: ttsEngine !== null,
        voiceReplies, setVoiceReplies, voice, setVoice,
        sess, pendingConfirms, resolveConfirm, audioElRef,
        micStream, remoteStream,
        inputDeviceId, setInputDevice, outputDeviceId, setOutputDevice, sinkError,
        micGain, setMicGain,
        capEcho, capNoise, capAgc, setCapture, captureSupport,
        start, stop, toggleMic, sendTurn, interrupt,
      }}
    >
      {children}
    </Ctx.Provider>
  )
}
