// Browser audio for a session: getUserMedia mic -> sendrecv m-line, plus a
// recvonly m-line the server fills with the assistant's audio (TTS downlink,
// silent until a TTS engine is configured). Signaling: POST /webrtc/offer
// (single offer/answer round, no trickle ICE yet).
// If a live link dies (server restart, network drop, ICE 'failed') a watchdog
// automatically re-offers on the SAME mic stream — no second permission
// prompt — up to MAX_REOFFERS times with backoff, then surfaces an error the
// UI can Retry from. The server replaces the old PeerConnection per session.

export type MicState = 'off' | 'requesting' | 'connecting' | 'live' | 'error'

export interface MicHandle {
  stop: () => void
  stream: MediaStream // processed send stream (post software-gain): meters/monitoring match what the server hears
  setGain: (g: number) => void // apply input gain live (0 = mute send)
  support: { echo: string; noise: string; agc: string } // what the browser reports honoring capture flags
}

export interface MicOpts {
  inputDeviceId?: string // exact deviceId constraint; undefined = system default
  inputGain?: number // 0..2 software gain applied before sending; default 1
  echoCancellation?: boolean // browser capture flag, default true (honor is still the browser's call)
  noiseSuppression?: boolean // browser capture flag, default true
  autoGainControl?: boolean // browser capture flag, default true
}

const MAX_REOFFERS = 5

export async function listAudioDevices(): Promise<{ inputs: MediaDeviceInfo[]; outputs: MediaDeviceInfo[] }> {
  const all = await navigator.mediaDevices.enumerateDevices()
  return {
    inputs: all.filter((d) => d.kind === 'audioinput'),
    outputs: all.filter((d) => d.kind === 'audiooutput'),
  }
}

export function supportsSinkId(): boolean {
  return typeof (HTMLMediaElement.prototype as any).setSinkId === 'function'
}

export function describeMicError(e: unknown): string {
  const name = (e as any)?.name ?? ''
  if (name === 'NotAllowedError' || name === 'SecurityError')
    return 'Microphone permission denied. Allow it in the browser prompt (https or localhost required).'
  if (name === 'NotFoundError' || name === 'OverconstrainedError')
    return 'No microphone device found on this machine.'
  return (e as any)?.message ?? String(e ?? '')
}

// A backend restart drops live sessions (they live in memory), so the
// session this mic belongs to can stop existing while the browser still holds
// it. Retrying then can never work: the server answers 404 for the session id
// before any SDP is read. Say that, in words, instead of burning the retry
// budget and ending with "press Retry" for a Retry that cannot succeed.
function sessionGone(e: unknown): boolean {
  // An Error stringifies as "Error: <message>", so match the message itself.
  const text = (e as any)?.message ?? String(e ?? '')
  return /^40\d — .*session not found/.test(text)
}

const SESSION_GONE_MSG =
  'This session no longer exists on the server (a backend restart forgets live sessions) — start a new session from the Voice page.'

interface PeerHandle {
  close: () => void // close PC only (keep the mic stream)
  failed: Promise<void> // resolves when this PC hits failed/closed
}

async function connectOnce(
  sessionId: string,
  stream: MediaStream,
  offer: (sid: string, sdp: string) => Promise<{ sdp: string }>,
  onState: (s: MicState, note?: string) => void,
  onRemoteAudio?: (s: MediaStream) => void,
  onConnected?: () => void,
): Promise<PeerHandle> {
  const pc = new RTCPeerConnection()
  let markFailed: () => void
  const failed = new Promise<void>((r) => (markFailed = r))
  stream.getAudioTracks().forEach((t) => pc.addTrack(t, stream))
  pc.addTransceiver('audio', { direction: 'recvonly' }) // assistant downlink
  if (onRemoteAudio) {
    pc.ontrack = (e) => {
      const remote = e.streams[0]
      if (remote) onRemoteAudio(remote)
    }
  }

  pc.onconnectionstatechange = () => {
    const st = pc.connectionState
    if (st === 'connected') {
      onState('live')
      if (onConnected) onConnected()
    } else if (st === 'disconnected') {
      // Browsers often recover from 'disconnected' on their own; only act on
      // 'failed' so a brief network hiccup doesn't churn the session.
      onState('live', 'WebRTC link unstable — waiting for recovery')
    } else if (st === 'failed' || st === 'closed') {
      markFailed()
    }
  }

  try {
    const local = await pc.createOffer()
    await pc.setLocalDescription(local)
    // Wait for complete SDP (v0 has no trickle ICE on the server side).
    if (pc.localDescription && pc.localDescription.type === 'offer' && pc.iceGatheringState !== 'complete') {
      await new Promise<void>((resolve) => {
        const check = () => {
          if (pc.iceGatheringState === 'complete') {
            pc.removeEventListener('icegatheringstatechange', check)
            resolve()
          }
        }
        pc.addEventListener('icegatheringstatechange', check)
        setTimeout(resolve, 3000) // LAN: host candidates suffice; don't hang forever
      })
    }
    const answer = await offer(sessionId, pc.localDescription!.sdp)
    await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp })
  } catch (e) {
    pc.close() // fires 'closed' -> failed resolves, so the watchdog keeps trying
    throw e
  }

  return { close: () => pc.close(), failed }
}

export async function startMic(
  sessionId: string,
  offer: (sid: string, sdp: string) => Promise<{ sdp: string }>,
  onState: (s: MicState, note?: string) => void,
  onRemoteAudio?: (s: MediaStream) => void,
  opts?: MicOpts,
): Promise<MicHandle> {
  onState('requesting')
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: opts?.echoCancellation ?? true,
      noiseSuppression: opts?.noiseSuppression ?? true,
      autoGainControl: opts?.autoGainControl ?? true,
      ...(opts?.inputDeviceId ? { deviceId: { exact: opts.inputDeviceId } } : {}),
    },
  })
  // Capture flags are REQUESTS; the browser decides what to honor. Read back
  // honestly when the track exposes capabilities (Chrome), unknown elsewhere.
  const support: { echo: string; noise: string; agc: string } = (() => {
    const fmt = (x: unknown): string =>
      typeof x === 'boolean' ? (x ? 'yes' : 'no')
        : x === undefined ? 'unknown'
        : 'supported'
    try {
      const track = stream.getTracks()[0]
      const caps = (track as unknown as { getCapabilities?: () => Record<string, unknown> }).getCapabilities?.()
      if (!caps) return { echo: 'unknown', noise: 'unknown', agc: 'unknown' }
      return { echo: fmt(caps.echoCancellation), noise: fmt(caps.noiseSuppression), agc: fmt(caps.autoGainControl) }
    } catch {
      return { echo: 'unknown', noise: 'unknown', agc: 'unknown' }
    }
  })()
  // Software gain chain: capture -> gain -> send stream. What the server (VAD,
  // STT, call recording) receives is exactly what the post-gain meter shows;
  // browser capture/echo handling still runs BEFORE this stage.
  const ctx = new AudioContext()
  const src = ctx.createMediaStreamSource(stream)
  const gainNode = ctx.createGain()
  gainNode.gain.value = Math.max(0, Math.min(2, opts?.inputGain ?? 1))
  const dest = ctx.createMediaStreamDestination()
  src.connect(gainNode)
  gainNode.connect(dest)
  const send = dest.stream
  // Capture stays open across signaling retries (permission prompt once only).
  let lastErr: unknown
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      if (attempt > 1) onState('connecting', `Retrying (${attempt - 1}/2)…`)
      let peer = await connectOnce(sessionId, send, offer, onState, onRemoteAudio, () => {
        reoffers = 0 // a fresh 'connected' resets the recovery budget
      })

      // Watchdog: while the session lives, re-offer whenever the PC dies.
      let stopped = false
      let reoffers = 0
      void (async () => {
        while (!stopped && reoffers < MAX_REOFFERS) {
          await peer.failed
          if (stopped) return
          reoffers++
          onState('connecting', `Link lost — re-offering (${reoffers}/${MAX_REOFFERS})…`)
          await new Promise((r) => setTimeout(r, 500 * reoffers))
          if (stopped) return
          peer.close()
          try {
            peer = await connectOnce(sessionId, send, offer, onState, onRemoteAudio, () => {
              reoffers = 0
            })
          } catch (e) {
            if (sessionGone(e)) {
              // The session this mic belongs to is gone; another offer cannot
              // help. Release the mic (LED off) and say why, once.
              onState('error', SESSION_GONE_MSG)
              stopped = true
              peer.close()
              stream.getTracks().forEach((t) => t.stop())
              void ctx.close().catch(() => {})
              return
            }
            // connectOnce failed (e.g. server not up yet); `peer` is unchanged,
            // whose 'failed' already resolved, so the loop keeps the link alive
            // for a session that still exists; backoff above throttles churn.
          }
        }
        if (!stopped) {
          // Gave up: release the mic (LED off) so Retry starts cleanly.
          stopped = true
          peer.close()
          stream.getTracks().forEach((t) => t.stop())
          void ctx.close().catch(() => {})
          onState('error', `WebRTC link lost after ${MAX_REOFFERS} re-offers — press Retry`)
        }
      })()

      return {
        stream: send,
        support,
        setGain: (g: number) => { gainNode.gain.value = Math.max(0, Math.min(2, g)) },
        stop: () => {
          stopped = true
          peer.close()
          stream.getTracks().forEach((t) => t.stop()) // release the capture LED too
          void ctx.close().catch(() => {})
        },
      }
    } catch (e) {
      lastErr = e
      if (sessionGone(e)) {
        // Retrying an offer to a session the server no longer has cannot work;
        // give up with words the UI can show instead of a bare 404.
        stream.getTracks().forEach((t) => t.stop())
        void ctx.close().catch(() => {})
        throw new Error(SESSION_GONE_MSG)
      }
      if (attempt < 3) await new Promise((r) => setTimeout(r, 500 * attempt))
    }
  }
  stream.getTracks().forEach((t) => t.stop())
  void ctx.close().catch(() => {})
  throw lastErr
}
