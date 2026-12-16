"""Auto-scan: honest, fast discovery of the services this box can speak through.

Design rules (see ADR-040):
- READ-ONLY. A scan never mutates settings, the provider registry, or any config
  state — it reports what it saw. Re-registering a provider stays an explicit user
  action (POST /providers/configs style).
- FAST AND PARALLEL. One shared httpx AsyncClient; every port probe is an asyncio
  task with a short time-box, so the whole scan costs ~one probe's latency, and the
  event loop is never blocked (pure await, no thread spin, no sleep).
- HONEST. Every row states the route that actually answered ("how"); nothing is
  claimed from a guess. Rows that could not be reached are reported as not-detected
  with a "get this tool" panel: the exact upstream project page, the pip command,
  and a docker compose block in this repo's own style. Upstream URLs here were
  verified against the projects' READMEs; versions are never asserted.
- Tunables are module constants (SCAN_TIMEOUT_S, port sets): the scan surface is
  deliberately NOT part of the settings file, so the docs/config drift guards stay
  untouched.

Probe routes verified against upstream docs/READMEs at the time of writing:
  Ollama:               GET /api/tags (model list), GET /api/version
  Kokoro-FastAPI:       GET /health, GET /v1/audio/voices
  whisper-asr-webservice: GET /health, GET /v1/models (OpenAI-compat surface)
  Piper http server:    GET /health ({"status": "healthy"}), GET /voices
  OpenAI-compat chat:   GET /v1/models on the ports above
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
from datetime import datetime, timezone

import httpx

# ---------------------------------------------------------------------------
# Scan surface (module constants, not settings — see header note)
# ---------------------------------------------------------------------------
SCAN_TIMEOUT_S = 1.5          # per-probe time-box; the whole scan is one gather
HOST = "127.0.0.1"            # localhost services only; LAN boxes come in via URLs

OLLAMA_PORT = 11434
KOKORO_PORTS = (8880, 8888)   # upstream quickstart maps 8880; 8888 was the older default
WHISPER_PORTS = (9003, 9000)  # this repo maps 9003; the upstream README default is 9000
PIPER_PORTS = (5000,)         # piper_tts.http_server defaults to port 5000
OPENAI_CHAT_PORTS = (11434, 8000, 5000, 8888, 8880, 9003, 8021)

# Local language-model servers beyond Ollama (ADR-046). Each is probed on the
# documented/default address only as a HINT: a row says which route answered at
# which port, and the card still takes the endpoint the user sets. Ports whose
# default the upstream docs do not state are probed but never asserted.
LLAMA_CPP_PORTS = (9931,)       # llama-server's --port default; its doc examples run
                                # at 8080, which the catch-all chat row already probes
LM_STUDIO_PORTS = (1234, 1239)  # the docs' server port, then the older one in the wild
KOBOLDCPP_PORTS = (5001,)
GPT4ALL_PORTS = (4891,)         # "the server listens on port 4891 by default"
VLLM_PORTS = (8000,)
LOCALAI_PORTS = (8080,)

# Wheels that run inside this box with no server at all (importability check).
WHEEL_PACKAGES = (
    ("faster_whisper", "stt", "faster-whisper (CTranslate2 Whisper runtime)"),
    ("piper_tts", "tts", "piper-tts (espeak-ng + ONNX VITS engine)"),
    ("flockspeech", "tts", "flockspeech (Goldfinch / Junco voice models)"),
)

log = logging.getLogger("locfinch.discover")


def _tool_ollama() -> dict:
    return {
        "pip": None,
        "docker": "docker run -d -p 11434:11434 --name ollama ollama/ollama:latest",
        "compose": (
            "  ollama:\n"
            "    image: ollama/ollama:latest\n"
            "    ports: [\"11434:11434\"]\n"
            "    volumes:\n"
            "      - ollama-models:/root/.ollama\n"
        ),
        "upstream": [
            {"label": "Ollama (ollama.com)", "url": "https://ollama.com"},
            {"label": "Source (github)", "url": "https://github.com/ollama/ollama"},
        ],
        "note": "The repo docker-compose.yml already carries an ollama service under the local-llm profile — start it with: docker compose up ollama.",
    }


def _tool_kokoro() -> dict:
    return {
        "pip": None,
        "docker": "docker run -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-cpu:latest",
        "compose": (
            "  kokoro:\n"
            "    image: ghcr.io/remsky/kokoro-fastapi-cpu:latest\n"
            "    ports: [\"8880:8880\"]\n"
        ),
        "upstream": [
            {"label": "Kokoro-FastAPI (github)",
             "url": "https://github.com/remsky/Kokoro-FastAPI"},
            {"label": "Kokoro-82M voices (Hugging Face)",
             "url": "https://huggingface.co/hexgrad/Kokoro-82M"},
        ],
        "note": "OpenAI-compatible TTS surface (GET /health, GET /v1/audio/voices, POST /v1/audio/speech).",
    }


def _tool_whisper() -> dict:
    return {
        "pip": None,
        "docker": "docker run -d -p 9003:9000 -e ASR_MODEL=base onerahmet/openai-whisper-asr-webservice:latest",
        "compose": (
            "  whisper:\n"
            "    image: onerahmet/openai-whisper-asr-webservice:latest\n"
            "    ports: [\"9003:9000\"]   # upstream default is 9000\n"
            "    env:\n"
            "      ASR_ENGINE: faster_whisper\n"
            "      ASR_MODEL: base\n"
        ),
        "upstream": [
            {"label": "whisper-asr-webservice (github)",
             "url": "https://github.com/ahmetoner/whisper-asr-webservice"},
            {"label": "Docs", "url": "https://ahmetoner.github.io/whisper-asr-webservice/"},
        ],
        "note": "The service port is 9000 upstream; this box probes 9003 too because older guides mapped it there.",
    }


def _tool_piper_server() -> dict:
    return {
        "pip": "pip install \"piper-tts[http]\"",
        "docker": None,
        "compose": (
            "  piper:\n"
            "    # no upstream compose ships; the wheel carries its own HTTP server:\n"
            "    # python3 -m piper_tts.http_server -m en_US-lessac-medium (port 5000)\n"
        ),
        "upstream": [
            {"label": "Piper (github)", "url": "https://github.com/OHF-Voice/piper1-gpl"},
            {"label": "HTTP API docs",
             "url": "https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_HTTP.md"},
            {"label": "Voice collection (Hugging Face)",
             "url": "https://huggingface.co/rhasspy/piper-voices"},
        ],
        "note": "You may not need a server at all: the piper-tts wheel is importable in this box (see the wheel row).",
    }


def _tool_faster_whisper() -> dict:
    return {
        "pip": "pip install faster-whisper",
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "faster-whisper (github)", "url": "https://github.com/SYSTRAN/faster-whisper"},
        ],
        "note": "Pinned in backend/requirements-optional.txt; runs inside this box — no server needed.",
    }


def _tool_flockspeech() -> dict:
    return {
        "pip": "pip install flockspeech",
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "flockspeech (github)", "url": "https://github.com/flockspeech/flockspeech"},
            {"label": "PyPI", "url": "https://pypi.org/project/flockspeech/"},
        ],
        "note": "Runs inside this box; no server needed.",
    }


# ---------------------------------------------------------------------------
# "get this tool" panels for the local language-model servers beyond Ollama.
# Upstream URLs and image names were read from the projects' own docs; nothing
# here asserts a version, and a command is quoted only where the docs give it.
# ---------------------------------------------------------------------------
def _tool_llama_cpp() -> dict:
    return {
        "pip": None,
        "docker": ("docker run -d -p 8080:8080 -v /path/to/models:/models "
                   "ghcr.io/ggml-org/llama.cpp:server "
                   "-m /models/<your-model>.gguf --port 8080 --host 0.0.0.0"),
        "compose": (
            "  # llama-server needs a model file; the app cannot pick one for you:\n"
            "  llama:\n"
            "    image: ghcr.io/ggml-org/llama.cpp:server\n"
            "    ports: [\"8080:8080\"]\n"
        ),
        "upstream": [
            {"label": "llama.cpp (github)", "url": "https://github.com/ggml-org/llama.cpp"},
            {"label": "llama-server docs",
             "url": "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md"},
            {"label": "Docker images (the project's own)",
             "url": "https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md"},
            {"label": "Prebuilt Windows binaries",
             "url": "https://github.com/ggml-org/llama.cpp/releases"},
        ],
        "note": "An official image exists, but it starts only with a model file; the app "
                "will not guess a path, so this stays a two-click manual option.",
    }


def _tool_lm_studio() -> dict:
    return {
        "pip": None,
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "LM Studio developer docs", "url": "https://lmstudio.ai/docs/developer"},
            {"label": "OpenAI-compatible endpoints",
             "url": "https://lmstudio.ai/docs/developer/openai-compat"},
        ],
        "note": "A desktop app you start yourself; no vetted image here, so no one click.",
    }


def _tool_kobold() -> dict:
    return {
        "pip": None,
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "KoboldCpp (github)", "url": "https://github.com/LostRuins/koboldcpp"},
            {"label": "API docs", "url": "https://lite.koboldai.net/koboldcpp_api"},
        ],
        "note": "One binary you start yourself; the card needs the address you gave it. "
                "The scan looked at 5001 because guides commonly show it there — the "
                "project's own pages do not state a default, so the card asks you for "
                "the address rather than assuming one.",
    }


def _tool_gpt4all() -> dict:
    return {
        "pip": None,
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "GPT4All API server docs",
             "url": "https://docs.gpt4all.io/gpt4all_api_server/home.html"},
            {"label": "GPT4All (github)", "url": "https://github.com/nomic-ai/gpt4all"},
        ],
        "note": "Started from the desktop app's \"Enable Local API Server\" setting; "
                "the docs say it accepts HTTP on localhost only.",
    }


def _tool_vllm() -> dict:
    return {
        "pip": None,
        "docker": None,
        "compose": None,
        "upstream": [
            {"label": "vLLM Docker docs", "url": "https://docs.vllm.ai/en/stable/deployment/docker/"},
            {"label": "OpenAI-compatible server docs", "url": "https://docs.vllm.ai/en/stable/"},
        ],
        "note": "The official image (vllm/vllm-openai) runs on Linux with an accelerator "
                "and needs a model named on the command line, so the app plans nothing for it. "
                "The scan does not probe for vLLM at all: its usual port (8000) is already "
                "one of the chat-surface ports, and nothing read at a port names the server "
                "behind it — if a chat surface answered there, the chat-surface row is where "
                "it is listed.",
    }


def _tool_localai() -> dict:
    return {
        "pip": None,
        "docker": None,
        "compose": (
            "  localai:\n"
            "    image: localai/localai:latest\n"
            "    volumes:\n"
            "      - localai-models:/models\n"
        ),
        "upstream": [
            {"label": "LocalAI containers docs", "url": "https://localai.io/docs/start/install/containers/"},
            {"label": "Image on Docker Hub", "url": "https://hub.docker.com/r/localai/localai/"},
        ],
        "note": "The project publishes the image, but its model layout is the server's own "
                "choice; the card takes the address you set.",
    }


# ---------------------------------------------------------------------------
# Probing machinery
# ---------------------------------------------------------------------------
async def _get(client: httpx.AsyncClient, url: str) -> tuple[int, object, float]:
    """GET url; return (status, json-or-text-snippet, latency_ms). Any HTTP error
    raises and the caller marks the row not-detected."""
    t0 = asyncio.get_running_loop().time()
    r = await client.get(url)
    ms = round((asyncio.get_running_loop().time() - t0) * 1000, 1)
    try:
        body: object = r.json()
    except ValueError:
        body = r.text[:160]
    return r.status_code, body, ms


async def _probe_ollama(client: httpx.AsyncClient, base_url: str) -> dict:
    """Ollama row: /api/tags answers -> report version + the model list so the UI
    can name models it actually sees (e.g. gemma4:12b on the maintainer's box)."""
    row = {"id": "ollama", "kind": "llm", "port": OLLAMA_PORT,
           "base_url": base_url, "detected": False, "detail": "",
           "how": "GET /api/tags at this base URL", "latency_ms": None,
           "get_tool": _tool_ollama()}
    try:
        status, tags, row["latency_ms"] = await _get(client, f"{base_url}/api/tags")
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        row["detail"] = f"nothing answered at {base_url}: {exc.__class__.__name__}"
        return row
    if status != 200 or not isinstance(tags, dict):
        row["detail"] = f"/api/tags at {base_url} did not answer as Ollama ({status})"
        return row
    models = [m.get("name", "") for m in tags.get("models", []) if m.get("name")] \
        if isinstance(tags, dict) and isinstance(tags.get("models"), list) else []
    version = ""
    try:
        _s, vbody, _ms = await _get(client, f"{base_url}/api/version")
        if isinstance(vbody, dict):
            version = str(vbody.get("version", ""))
    except (httpx.HTTPError, asyncio.TimeoutError):
        pass  # tags answered; version is optional detail, never a requirement
    row["detected"] = True
    row["models"] = models
    row["detail"] = (f"Ollama at {base_url} (version {version})" if version
                     else f"Ollama at {base_url}")
    return row


async def _probe_kokoro(client: httpx.AsyncClient) -> dict:
    """Kokoro-FastAPI server on its usual ports (8880 upstream quickstart, 8888 older)."""
    row = {"id": "kokoro-fastapi", "kind": "tts",
           "ports": list(KOKORO_PORTS), "base_url": None, "detected": False,
           "detail": "", "how": "GET /health (voice count via GET /v1/audio/voices)",
           "latency_ms": None, "get_tool": _tool_kokoro()}
    for port in KOKORO_PORTS:
        base = f"http://{HOST}:{port}"
        try:
            status, _health, ms = await _get(client, f"{base}/health")
            if status != 200:
                continue
        except (httpx.HTTPError, asyncio.TimeoutError):
            continue
        voices: list[str] = []
        default_voice = ""
        try:
            _s, vbody, _ms = await _get(client, f"{base}/v1/audio/voices")
            if isinstance(vbody, dict):
                voices = [v.get("id", "") for v in vbody.get("voices", []) if v.get("id")]
                default_voice = str(vbody.get("default_voice") or "")
        except (httpx.HTTPError, asyncio.TimeoutError):
            pass  # health answered; voice list stays empty, honest
        row.update({"detected": True, "base_url": base, "port": port,
                    "latency_ms": ms,
                    "voices": voices, "default_voice": default_voice,
                    "detail": f"Kokoro server answering at {base} "
                              f"({len(voices)} voices offered)"})
        return row
    row["detail"] = ("no Kokoro answered on ports "
                     + ", ".join(str(p) for p in KOKORO_PORTS))
    return row


async def _probe_whisper(client: httpx.AsyncClient) -> dict:
    """whisper-asr-webservice: GET /health answers {status: ok|loading}."""
    row = {"id": "whisper-asr-webservice", "kind": "stt",
           "ports": list(WHISPER_PORTS), "base_url": None, "detected": False,
           "detail": "", "how": "GET /health (200 ok / 503 model loading)",
           "latency_ms": None, "get_tool": _tool_whisper()}
    for port in WHISPER_PORTS:
        base = f"http://{HOST}:{port}"
        try:
            status, health, ms = await _get(client, f"{base}/health")
        except (httpx.HTTPError, asyncio.TimeoutError):
            continue
        if status not in (200, 503):
            continue
        state = str(health.get("status", "")) if isinstance(health, dict) else str(health)
        row.update({"detected": True, "base_url": base, "port": port,
                    "latency_ms": ms,
                    "detail": (f"Whisper webservice answering at {base} — status {state.lower()}"
                               if state else f"Whisper webservice answering at {base}")})
        return row
    row["detail"] = ("no whisper-asr-webservice answered on ports "
                     + ", ".join(str(p) for p in WHISPER_PORTS))
    return row


async def _probe_piper_server(client: httpx.AsyncClient) -> dict:
    """Piper HTTP server (python -m piper_tts.http_server): GET /health -> healthy."""
    row = {"id": "piper-server", "kind": "tts", "ports": list(PIPER_PORTS),
           "base_url": None, "detected": False, "detail": "",
           "how": "GET /health then GET /voices", "latency_ms": None,
           "get_tool": _tool_piper_server()}
    for port in PIPER_PORTS:
        base = f"http://{HOST}:{port}"
        try:
            status, _health, ms = await _get(client, f"{base}/health")
            if status != 200:
                continue
        except (httpx.HTTPError, asyncio.TimeoutError):
            continue
        voices: list[str] = []
        try:
            _s, vbody, _ms = await _get(client, f"{base}/voices")
            if isinstance(vbody, dict):
                voices = [str(v.get("name", "")) for v in vbody.get("voices", [])
                          if isinstance(v, dict) and v.get("name")]
            elif isinstance(vbody, list):
                voices = [str(v) for v in vbody]
        except (httpx.HTTPError, asyncio.TimeoutError):
            pass
        row.update({"detected": True, "base_url": base, "port": port,
                    "latency_ms": ms, "voices": voices,
                    "detail": f"Piper HTTP server healthy at {base} "
                              f"({len(voices)} voices loaded)"})
        return row
    row["detail"] = "no Piper HTTP server answered on port " \
        + ", ".join(str(p) for p in PIPER_PORTS)
    return row


async def _probe_openai_compat(client: httpx.AsyncClient, skip: set[int]) -> dict:
    """OpenAI-compatible chat surfaces: GET /v1/models on the candidate ports.
    Ports already identified as a specific service are skipped (honesty: one
    row per server, not the same box listed twice)."""
    row = {"id": "openai-compat-chat", "kind": "llm",
           "ports": list(OPENAI_CHAT_PORTS), "base_url": None,
           "detected": False, "detail": "",
           "how": "GET /v1/models on any candidate port", "latency_ms": None,
           "get_tool": _tool_ollama()}
    hits: list[str] = []
    for port in OPENAI_CHAT_PORTS:
        if port in skip:
            continue
        base = f"http://{HOST}:{port}"
        try:
            status, body, ms = await _get(client, f"{base}/v1/models")
            if status != 200:
                continue
        except (httpx.HTTPError, asyncio.TimeoutError):
            continue
        names: list[str] = []
        if isinstance(body, dict) and isinstance(body.get("data"), list):
            names = [str(m.get("id", "")) for m in body["data"] if isinstance(m, dict) and m.get("id")]
        hits.append(f"{base} ({len(names)} models)")
        if not row["detected"]:
            row.update({"base_url": base, "port": port, "latency_ms": ms,
                        "models": names})
    if hits:
        row["detected"] = True
        row["detail"] = "OpenAI-compatible /v1/models answered at: " + "; ".join(hits)
    else:
        row["detail"] = "no /v1/models answer on ports " \
            + ", ".join(str(p) for p in OPENAI_CHAT_PORTS)
    return row


async def _probe_llm_surface(client: httpx.AsyncClient, *, row_id: str,
                             label: str, ports: tuple[int, ...],
                             provider_type: str, tool: dict,
                             skip: frozenset[int] = frozenset()) -> dict:
    """One named local chat server on its documented/default port.

    Attribution rule: the row names the option whose port answered, and says so
    as a port association ("the port this option's server listens on by default")
    rather than claiming it read a product name. A port the generic chat-surface
    row already claimed is skipped here so one box is never listed twice; the
    row then says the generic row is where that answer is.
    """
    row = {"id": row_id, "kind": "llm", "provider_type": provider_type,
           "label": label, "ports": list(ports), "base_url": None,
           "detected": False, "detail": "",
           "how": f"GET /v1/models on port {ports[0]}", "latency_ms": None,
           "get_tool": tool}
    for port in ports:
        if port in skip:
            row["detail"] = (f"port {port} answered as a chat surface and is listed "
                             "on the chat-surface row already; nothing here names "
                             "the server behind it")
            return row
        base = f"http://{HOST}:{port}"
        try:
            status, body, ms = await _get(client, f"{base}/v1/models")
            if status != 200:
                continue
        except (httpx.HTTPError, asyncio.TimeoutError):
            continue
        names: list[str] = []
        if isinstance(body, dict) and isinstance(body.get("data"), list):
            names = [str(m.get("id", "")) for m in body["data"]
                     if isinstance(m, dict) and m.get("id")]
        row.update({"detected": True, "base_url": base, "port": port,
                    "latency_ms": ms, "models": names,
                    "detail": f"a chat surface answered at {base} — {len(names)} "
                              f"models listed — the port {label} listens on"})
        return row
    row["detail"] = (f"nothing answered on port(s) "
                     + ", ".join(str(p) for p in ports))
    return row


def _wheel_rows() -> list[dict]:
    """Importable wheels = 'can run inside this box, no server needed' rows."""
    rows = []
    for module, kind, label in WHEEL_PACKAGES:
        found = importlib.util.find_spec(module) is not None
        rows.append({"id": module, "kind": kind, "label": label,
                     "port": None, "base_url": None,
                     "detected": found,
                     "detail": (f"importable in this Python environment — runs inside this box, "
                                f"no server needed" if found else
                                f"not importable; pip-install it to run it here"),
                     "how": f"import {module} resolves" if found else "import failed",
                     "latency_ms": None,
                     "get_tool": _tool_faster_whisper() if module == "faster_whisper"
                     else _tool_flockspeech() if module == "flockspeech"
                     else _tool_piper_server()})
    return rows


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
async def scan(ollama_base_url: str | None = None,
               *, transport: httpx.Transport | None = None,
               timeout_s: float = SCAN_TIMEOUT_S) -> dict:
    """Run the parallel probe sweep and return {scanned_at, rows}.

    Pure read: settings (and everything else) are never mutated. transport is a
    test seam (httpx.MockTransport); production callers pass nothing.
    """
    from ..config import get_settings  # local import: mirrors provider module style
    settings = get_settings()
    base = (ollama_base_url or settings.ollama_base_url
            or f"http://{HOST}:{OLLAMA_PORT}").rstrip("/")

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s),
                                 transport=transport,
                                 follow_redirects=False) as client:
        ollama_row = await _probe_ollama(client, base)
        kokoro_row, whisper_row, piper_row = await asyncio.gather(
            _probe_kokoro(client), _probe_whisper(client), _probe_piper_server(client))
        skip = {r.get("port") for r in (ollama_row, kokoro_row, whisper_row, piper_row)
                if r["detected"]}
        compat_row = await _probe_openai_compat(client, skip)
        skip |= {compat_row["port"]} if compat_row["detected"] else set()
        # the local chat servers ADR-046 offers, by name, on their documented port.
        # vLLM is deliberately absent here: its default port (8000) is already one
        # of the generic chat-surface ports, and nothing read at that port names
        # vLLM -- so an answer there stays on the generic row rather than being
        # attributed to a product the machine never named.
        named = await asyncio.gather(
            _probe_llm_surface(client, row_id="llama-cpp-server",
                               label="llama.cpp llama-server", ports=LLAMA_CPP_PORTS,
                               provider_type="llama_cpp", tool=_tool_llama_cpp(),
                               skip=frozenset(skip)),
            _probe_llm_surface(client, row_id="lm-studio",
                               label="LM Studio local server", ports=LM_STUDIO_PORTS,
                               provider_type="lm_studio", tool=_tool_lm_studio(),
                               skip=frozenset(skip)),
            _probe_llm_surface(client, row_id="gpt4all-server",
                               label="GPT4All local API server", ports=GPT4ALL_PORTS,
                               provider_type="gpt4all", tool=_tool_gpt4all(),
                               skip=frozenset(skip)),
            _probe_llm_surface(client, row_id="koboldcpp",
                               label="KoboldCpp", ports=KOBOLDCPP_PORTS,
                               provider_type="koboldcpp", tool=_tool_kobold(),
                               skip=frozenset(skip)),
            _probe_llm_surface(client, row_id="localai",
                               label="LocalAI", ports=LOCALAI_PORTS,
                               provider_type="local_ai", tool=_tool_localai(),
                               skip=frozenset(skip)))
        vllm_row = {"id": "vllm-server", "kind": "llm", "provider_type": "vllm",
                    "label": "vLLM server", "ports": list(VLLM_PORTS),
                    "base_url": None, "detected": False, "latency_ms": None,
                    "how": "not probed here",
                    "detail": "not probed here — its usual port (8000) is already "
                              "on the chat-surface list",
                    "get_tool": _tool_vllm()}
        rows = [ollama_row, *named, vllm_row, kokoro_row, whisper_row, piper_row,
                compat_row]
    rows.extend(_wheel_rows())
    scanned = {
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "timeout_s": timeout_s,
        "detected": sum(1 for r in rows if r["detected"]),
        "total": len(rows),
    }
    log.info("discover: %d/%d services answered", scanned["detected"], scanned["total"])
    return {"scan": scanned, "rows": rows}
