"""WebRTC signaling (Phase 3 uplink + Phase 4 downlink): HTTP SDP offer/answer.

Design notes:
- One PeerConnection per session; SDP offer arrives via POST (admin token), we
  answer. No trickle ICE (single offer/answer round) — sufficient for LAN.
- Uplink: the browser mic feeds AudioInputPipeline (16 kHz mono s16) which
  VAD/STT consume. Downlink: a sendonly AssistantAudioTrack drains the
  session's PcmOutBuffer; it emits silence until a TTS engine (LF_TTS_ENGINE)
  actually writes PCM — nothing is faked.
- ICE: host/srflx by default; TURN is a compose profile (ADR-013) wired via
  LF_ICE_TURN_URL once needed.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

from .auth import require_admin
from ..core.audio import AudioInputPipeline, PcmSink
from ..core.audio_out import PcmOutBuffer, AssistantAudioTrack
from ..core.recording import SessionRecorder
from ..core.retention import sweep_once
from ..core.speak import SpeakPipeline
from ..core.vad import SR, SileroVad, VadTask, resolve_vad_cfg
from ..events.schemas import EventType, make_event

log = logging.getLogger("locfinch.webrtc")
router = APIRouter(prefix="/webrtc", tags=["webrtc"], dependencies=[Depends(require_admin)])


class OfferBody(BaseModel):
    session_id: str
    sdp: str


class AnswerBody(BaseModel):
    sdp: str
    session_id: str


async def close_webrtc(app_state, session_id: str) -> None:
    entry = app_state.webrtc.pop(session_id, None)
    if entry:
        # PeerConnection first: its transport resolves the futures our pump tasks
        # wait on, so stopping the tasks afterwards finds them done and asyncio never
        # reports "Task was destroyed but it is pending!" (a known wart, logged rather than hidden).
        try:
            await entry["pc"].close()
        except Exception:
            log.debug("webrtc close failed for %s", session_id, exc_info=True)
        if entry.get("recorder"):
            await entry["recorder"].stop()  # finalizes WAV files
            # ADR-059: same reason as the POST /recording off path — a closed session
            # is now a finished folder, so it is the sweep's to judge (the reaper's
            # teardown goes through here too, which is why abandoned sessions cannot
            # leave their audio behind forever).
            sweep_once(app_state)
        for t in entry.get("barge_tasks", ()):  # pending smart-barge timers
            t.cancel()
        if entry.get("vadtask"):
            await entry["vadtask"].stop()
        if entry.get("stt_task"):
            entry["stt_task"].cancel()
        if entry.get("speak"):
            await entry["speak"].stop()
        entry["sink"].unsubscribe(entry["vad_q"])
        pipeline = entry["holder"]["pipeline"]
        if pipeline:
            await pipeline.stop()


async def _stt_worker(app_state, session_id: str, q: asyncio.Queue, stt,
                      speak_ready: bool = False) -> None:
    """Transcribe VAD segments (BATCH segment STT — not streaming) and publish
    user.transcript.final. One worker per session keeps ordering and bounds CPU.

    The engine is captured at session start: switching the STT default while a
    call is live must not retarget the call mid-sentence.

    speak_ready: true only when the session can actually hear replies (an
    assistant voice is on AND a TTS engine runs) — only then does a heard
    sentence start an assistant turn by itself. With voice replies off, a
    transcript is informational (words appear, no answer is generated); typed
    turns remain the explicit path.
    """
    while True:
        ev = await q.get()
        session = app_state.sessions.get(session_id)
        if stt is None or session is None or session.status == "closed" or not ev.audio:
            continue
        gen = session.generation
        try:
            text = (await stt.transcribe(ev.audio)).strip()
        except Exception:
            log.warning("stt failed for session %s", session_id, exc_info=True)
            continue
        if not text:
            continue
        app_state.bus.publish(make_event(
            EventType.USER_TRANSCRIPT_FINAL, session_id, generation_id=gen,
            payload={
                "text": text,
                "engine": stt.name,
                "mode": "segment",  # honesty: segment finals, never claim streaming
                "start_ms": int(ev.start_sample * 1000 / SR),
                "end_ms": int(ev.end_sample * 1000 / SR),
            },
        ))
        if speak_ready and session.speak:
            # hands-free: a spoken sentence IS a turn once replies can be heard.
            # While a turn is still live (slow local models take seconds), the
            # newer sentence is QUEUED on the session and answered by the next
            # turn when the current one completes — killing a thinking turn on
            # every new utterance would silence long-model conversations.
            # Explicit barge-in (VAD/interrupt API) remains the way to stop an
            # answer mid-stream.
            if app_state.orchestrator.has_live_turn(session_id):
                session.pending_user = (f"{session.pending_user} {text}".strip())[:500]
                log.info("heard during live turn, queued for next answer (session %s)", session_id)
            else:
                text_full = f"{session.pending_user} {text}".strip()
                session.pending_user = ""
                app_state.orchestrator.start_turn(session, text_full)
                session.transcript_gen = session.generation


def schedule_webrtc_orphan_check(app_state, session_id: str, grace_seconds: float = 10.0) -> None:
    """After a control-WS disconnect, tear the PeerConnection down unless a WS
    reconnects within the grace window (tab closed => no orphan mic stream)."""

    async def check() -> None:
        await asyncio.sleep(grace_seconds)
        sess = app_state.sessions.get(session_id)
        if sess is None or sess.status == "disconnected":
            if session_id in app_state.webrtc:
                await close_webrtc(app_state, session_id)
                log.info("closed orphan webrtc for session %s (control ws gone)", session_id)

    asyncio.get_running_loop().create_task(check())


def schedule_smart_barge(app_state, session, vad, start_sample: int,
                         delay_ms: int, tasks: set) -> None:
    """Smart interruption: wait out the profile's smart_speech_ms, then
    interrupt only if the SAME VAD segment is still active (a short cough or
    the user pausing does not cut the assistant off). Segment identity is
    re-checked via vad.speech_start_sample so a *new* utterance cannot be
    blamed for the old timer. Cancelled by close_webrtc."""

    async def run() -> None:
        try:
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)
            if vad.speaking and vad.speech_start_sample == start_sample:
                live = app_state.sessions.get(session.id)
                if (live is session and live.status != "closed"
                        and app_state.orchestrator.has_live_turn(session.id)):
                    app_state.orchestrator.interrupt(session, reason="barge_in")
                    log.info("smart barge-in (session %s) after %d ms sustained speech",
                             session.id, delay_ms)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("smart barge-in failed for session %s", session.id, exc_info=True)
        finally:
            tasks.discard(t)

    t = asyncio.get_running_loop().create_task(run())
    tasks.add(t)


@router.post("/offer", response_model=AnswerBody)
async def offer(request: Request, body: OfferBody):
    sessions = request.app.state.sessions
    session = sessions.get(body.session_id)
    if session is None or session.status == "closed":
        raise HTTPException(404, "session not found or closed")

    settings = request.app.state.settings
    ice = []
    turn = getattr(settings, "ice_turn_url", None)
    if turn:
        ice.append(RTCIceServer(urls=turn, username=getattr(settings, "ice_turn_user", None),
                                credential=getattr(settings, "ice_turn_pass", None)))

    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice))
    pc.addTransceiver("audio", direction="recvonly")       # mic uplink
    outbuf = PcmOutBuffer()                               # assistant audio downlink
    out_track = AssistantAudioTrack(outbuf)               # silent until TTS writes PCM
    pc.addTransceiver(out_track, direction="sendonly")

    sink = PcmSink()
    holder: dict = {"pipeline": None}

    # VAD over the sink's live stream: user.speech_started/stopped events +
    # barge-in. These events describe USER audio (probabilities, not
    # transcripts); generation_id mirrors the live generation so consumers
    # can correlate them with the interrupted assistant turn.
    vad = SileroVad(**resolve_vad_cfg(request.app.state.vad_cfg,
                                      session.vad_override))
    stt_q: asyncio.Queue | None = None
    stt_task: asyncio.Task | None = None
    if getattr(request.app.state, "stt", None) is not None:
        stt_q = asyncio.Queue(maxsize=4)  # bound memory; drop oldest on backlog
        # hands-free only when replies would actually be HEARD (voice replies
        # need a TTS engine; the per-session 'speak' switch is checked live in the
        # worker): text-only sessions keep transcripts informational, not turn
        # triggers, so the typed-text path stays the explicit one.
        speak_on = getattr(request.app.state, "tts", None) is not None
        stt_task = asyncio.get_running_loop().create_task(
            _stt_worker(request.app.state, session.id, stt_q,
                        request.app.state.stt, speak_on))  # captured: a later swap cannot retarget this session

    speak = None
    if getattr(request.app.state, "tts", None) is not None:
        # Bus-driven: text deltas -> sentences -> TTS -> outbuf -> downlink.
        speak = SpeakPipeline(session.id, request.app.state.bus, sessions,
                              request.app.state.tts, outbuf)
        speak.start()

    barge_tasks: set[asyncio.Task] = set()  # pending smart-barge timers (cancelled on close)

    def on_vad(ev):
        bus = request.app.state.bus
        payload = {
            "start_ms": int(ev.start_sample * 1000 / SR),
            "end_ms": int(ev.end_sample * 1000 / SR),
            "prob": round(ev.prob, 3),
        }
        if ev.kind == "speech_start":
            if session.interruption_mode != "disabled" and \
                    request.app.state.orchestrator.has_live_turn(session.id):
                if session.interruption_mode == "aggressive":
                    request.app.state.orchestrator.interrupt(session, reason="barge_in")
                    payload["barge_in"] = True
                else:  # smart: only barge on sustained speech (see schedule_smart_barge)
                    schedule_smart_barge(request.app.state, session, vad,
                                         ev.start_sample, session.smart_speech_ms, barge_tasks)
            bus.publish(make_event(EventType.USER_SPEECH_STARTED, session.id,
                                   generation_id=session.generation, payload=payload))
        else:
            bus.publish(make_event(EventType.USER_SPEECH_STOPPED, session.id,
                                   generation_id=session.generation, payload=payload))
            if stt_q is not None and ev.audio:
                try:
                    stt_q.put_nowait(ev)
                except asyncio.QueueFull:  # drop oldest, keep newest segment
                    try:
                        stt_q.get_nowait()
                        stt_q.put_nowait(ev)
                    except asyncio.QueueEmpty:
                        pass

    vad_q = sink.subscribe()
    vadtask = VadTask(vad_q, vad, on_vad)
    vadtask.start()

    @pc.on("track")
    def on_track(track):
        if track.kind == "audio":
            pipeline = AudioInputPipeline(track, sink)
            pipeline.start()
            holder["pipeline"] = pipeline
            log.info("webrtc audio track attached for session %s", session.id)

    @pc.on("connectionstatechange")
    async def on_state():
        state = pc.connectionState
        log.info("webrtc %s: %s", session.id, state)
        if state in ("failed", "closed"):
            await close_webrtc(request.app.state, session.id)

    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=body.sdp, type="offer"))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
    except Exception as exc:
        try:
            await pc.close()
        except Exception:
            pass
        raise HTTPException(400, f"SDP negotiation failed: {exc}")

    existing = request.app.state.webrtc.get(session.id)
    if existing:  # one PC per session; replace cleanly
        await close_webrtc(request.app.state, session.id)
    request.app.state.webrtc[session.id] = {
        "pc": pc, "sink": sink, "holder": holder, "vad_q": vad_q, "vadtask": vadtask,
        "stt_task": stt_task, "speak": speak, "out_track": out_track, "outbuf": outbuf,
        "barge_tasks": barge_tasks,
    }
    return AnswerBody(sdp=pc.localDescription.sdp, session_id=session.id)


@router.get("/stats/{session_id}")
async def stats(request: Request, session_id: str):
    entry = request.app.state.webrtc.get(session_id)
    if not entry:
        raise HTTPException(404, "no webrtc connection for session")
    pipeline = entry["holder"]["pipeline"]
    track = entry["out_track"]
    return {
        "session_id": session_id,
        "connection_state": entry["pc"].connectionState,
        "audio_frames_in": pipeline.frames_in if pipeline else 0,
        "pcm_bytes_16k_mono_in": entry["sink"].total_bytes,
        "vad_speech_segments": entry["vadtask"].segments_seen,
        "audio_frames_out": track.frames_out,
        "audio_frames_out_silent": track.silent_frames,
        # assistant audio synthesized but not yet played:
        "out_buffered_seconds": round(entry["outbuf"].buffered_seconds, 3),
        # audio the downlink ceiling threw away (ADR-066 added producer-side
        # waiting, so this stays 0.0 in normal use — a long reply now waits for
        # the listener instead of skipping ahead). Non-zero means audio the
        # listener never heard was lost, and the number says how much.
        "out_dropped_seconds": round(entry["outbuf"].dropped_seconds, 3),
        # audio the listener interrupted away (barge-in): counted apart, because
        # interrupting on purpose is not the same as losing speech
        "out_flushed_seconds": round(entry["outbuf"].flushed_seconds, 3),
    }


# ---- Call recording (Phase 5): two honest mono WAV tracks per session ----

_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NAME_RE = re.compile(r"^(mic|assistant)\.wav$")


class RecordingBody(BaseModel):
    session_id: str
    on: bool


def _rec_base(app_state) -> Path:
    return Path(app_state.settings.data_dir) / "recordings"


def _rec_dir(app_state, session_id: str) -> Path:
    if not _SID_RE.fullmatch(session_id):
        raise HTTPException(422, "invalid session id")
    return _rec_base(app_state) / session_id


@router.post("/recording")
async def recording(request: Request, body: RecordingBody):
    """Attach/detach a recorder to the LIVE WebRTC connection for a session.

    The assistant track records exactly what was sent (silence included); the
    mic track records the same PCM VAD/STT see. Two files, no fake mixing.
    """
    root = _rec_base(request.app.state)
    if not _SID_RE.fullmatch(body.session_id):
        raise HTTPException(422, "invalid session id")
    entry = request.app.state.webrtc.get(body.session_id)
    if body.on:
        if entry is None:
            raise HTTPException(409, "no live WebRTC session to record (connect audio first)")
        rec = entry.get("recorder")
        if rec is not None and not rec.closed:
            return {"recording": True, "note": "already recording"}
        rec = SessionRecorder(root, body.session_id)
        await rec.start(entry["sink"], entry["out_track"])
        entry["recorder"] = rec
        log.info("recording started for session %s -> %s", body.session_id, rec.dir)
        return {"recording": True, "dir": f"recordings/{body.session_id}"}
    if entry is None or entry.get("recorder") is None:
        return {"recording": False, "note": "was not recording"}
    rec = entry.pop("recorder")
    await rec.stop()
    log.info("recording stopped for session %s (mic %d B, assistant %d B)",
             body.session_id, rec.mic_bytes, rec.assistant_bytes)
    # ADR-059: the cap is enforced the moment a call ends, not at the next restart —
    # the folder this just finalized is what may now be over the line.
    sweep_once(request.app.state)
    return {"recording": False, "files": rec.files()}


@router.get("/recordings/{session_id}")
async def recordings(request: Request, session_id: str):
    root = _rec_dir(request.app.state, session_id)
    entry = request.app.state.webrtc.get(session_id)
    if not root.exists():
        return {"files": [], "active": bool(entry and entry.get("recorder"))}
    files = [{"name": p.name, "bytes": p.stat().st_size} for p in sorted(root.glob("*.wav"))]
    return {"files": files, "active": bool(entry and entry.get("recorder"))}


@router.get("/recordings")
async def recordings_index(request: Request):
    """All recordings on disk, newest first, plus the retention policy that owns them.

    ADR-059 (2026-12-13) made retention a shipped policy: the newest
    LF_RECORDING_MAX_SESSIONS sessions keep their WAVs and older finished sessions are
    swept at start-up and whenever a recorder stops. This is still the surface to audit
    disk usage from — it prints the cap next to the list, and says so when the cap is
    off (0 = every session's audio stays until you delete it).
    """
    base = _rec_base(request.app.state)
    out = []
    if base.is_dir():
        for d in base.iterdir():
            if not d.is_dir() or not _SID_RE.fullmatch(d.name):
                continue
            files = [{"name": p.name, "bytes": p.stat().st_size}
                     for p in sorted(d.glob("*.wav"))]
            entry = request.app.state.webrtc.get(d.name)
            out.append({
                "session_id": d.name,
                "files": files,
                "bytes": sum(f["bytes"] for f in files),
                "mtime": d.stat().st_mtime,
                "active": bool(entry and entry.get("recorder")),
            })
    out.sort(key=lambda r: r["mtime"], reverse=True)
    keep = request.app.state.settings.recording_max_sessions
    return {
        "recordings": out,
        "total_bytes": sum(r["bytes"] for r in out),
        "retention": {
            "max_sessions": keep,
            "policy": "newest sessions keep their audio" if keep > 0
                      else "off: every session's audio stays until you delete it",
            "swept_at": "start-up and whenever a recording stops",
        },
    }


@router.delete("/recordings/{session_id}")
async def recordings_delete(request: Request, session_id: str):
    """Delete a session's whole recording directory. Explicit only — refuses
    while a recorder is still running for that session."""
    root = _rec_dir(request.app.state, session_id)
    entry = request.app.state.webrtc.get(session_id)
    if entry and entry.get("recorder") is not None and not entry["recorder"].closed:
        raise HTTPException(409, "recording is active — stop it before deleting")
    if not root.is_dir():
        raise HTTPException(404, "no recordings for that session")
    shutil.rmtree(root)
    log.info("recordings deleted for session %s", session_id)
    return {"deleted": session_id}


@router.get("/recordings/{session_id}/{name}")
async def recording_file(request: Request, session_id: str, name: str):
    root = _rec_dir(request.app.state, session_id)
    if not _NAME_RE.fullmatch(name):
        raise HTTPException(422, "invalid file name")
    path = root / name
    if not path.is_file():
        raise HTTPException(404, "no such recording")
    return FileResponse(path, media_type="audio/wav", filename=f"{session_id}-{name}")
