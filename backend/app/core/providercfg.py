"""First-class provider configuration (STT / LLM / TTS), owned by the user.

Why this exists: engines used to be environment-only knobs (LF_STT_ENGINE,
LF_TTS_ENGINE, LF_OLLAMA_BASE_URL...), exactly one instance per process built at
boot, and the Providers page could reach the LLM only. The maintainer asked for a real
configuration surface: several saved configurations per category, a per-category
default switchable without a rebuild, credentials entered in the app, and a
connection test that proves more than "the URL answered".

Grounding:
  * provider_configs and credentials already exist as tables (db/migrations.py)
    and nothing ever wrote them; this manager owns both. Credentials are Fernet-
    encrypted with the app SecretStore BEFORE storage, keyed credentials[kind:config-id],
    and never appear in a read/list response.
  * Only the SELECTED configuration of a category is built, cached per config id.
    An instance being replaced is shut down only while no session is live, so
    switching a default never pulls a provider out from under a running
    conversation (a session captures its providers at start: routes_webrtc).
  * Environment settings remain the bootstrap fallback: an existing .env setup
    keeps working untouched, and a saved configuration takes over once selected.
"""
from __future__ import annotations

import json
import logging
import platform
import re
import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from ..db.database import Database
from ..secrets import SecretStore
from ..providers.registry import ProviderRegistry
from ..providers.stt import build_stt
from ..providers.tts import build_tts
from ..providers.stt.faster_whisper import FasterWhisperSTT
from ..providers.stt.openai_compat import OpenAICompatSTT
from ..providers.tts.openai_compat import OpenAICompatTTS
from ..providers.tts.kokoro import KokoroTTS
from ..providers.llm.mock import MockLLM
from ..providers.llm.ollama import OllamaLLM
from ..providers.llm.anthropic import AnthropicLLM
from ..providers.llm.anthropic import DEFAULT_BASE_URL as ANTHROPIC_DEFAULT_BASE
from ..providers.llm.openai_compat import OpenAICompatLLM

log = logging.getLogger("locfinch.providercfg")

KINDS = ("stt", "llm", "tts")
DEFAULT_OLLAMA = "http://ollama:11434"
# Default addresses for the local servers whose port the upstream docs state
# (llama.cpp's --port default 9931, LM Studio's documented server port, GPT4All's
# "listens on port 4891 by default"). The other local options carry no default
# here because their default port is not documented upstream, so their cards ask.
LOCAL_LLM_DEFAULTS = {"llama_cpp": "http://127.0.0.1:9931",
                      "lm_studio": "http://127.0.0.1:1234",
                      "gpt4all": "http://127.0.0.1:4891"}
# provider types that speak the /v1/models + /v1/chat/completions surface, so one
# adapter serves them all (ADR-046); mock and ollama keep their own adapters
_LLM_COMPAT_TYPES = frozenset({"openai_compat", "llama_cpp", "lm_studio",
                               "gpt4all", "koboldcpp", "vllm", "local_ai"})
FIELDS = ("endpoint", "model", "voice", "voice_dir", "language", "speed",
          "compute_type", "tools",
          # faster-whisper tuning (ADR-038): the maintainer needs to dial the
          # transcript guard from the card, not by editing .env
          "vad_filter", "no_speech_threshold", "log_prob_threshold",
          "beam_size", "min_segment_duration_s", "cpu_threads",
          # goldfinch render dials (ADR-042): what flockspeech's stream() takes,
          # so a saved speech card can set the pacing of LIVE spoken turns
          "steps", "seed", "pause")

# What each category offers in the UI, and which fields a configuration of that
# provider type may carry. "endpoint" appears only where an endpoint genuinely
# drives the provider, so a local engine is never forced to fill one in.
# What each category offers in the UI, which fields a configuration of that
# provider type may carry, and the facts a card prints: what it is (desc), its
# own pages (docs), the address its own docs name (default_endpoint), the
# credential advice (credential_note) and which adapter serves it (adapter).
#
# The hosted names are not decoration (ADR-051): every endpoint path, base URL
# and model name below was read from that service's own reference pages on
# DOC_RETRIEVED, and an option whose documented chat path this build's adapter
# does not speak carries adapter="none" plus adapter_why, so the API refuses to
# save it and the card prints that reason instead of pretending it works.
DOC_RETRIEVED = "2026-12-12"
SPEC: dict[str, dict[str, dict]] = {
    "stt": {
        "mock": {"label": "Mock STT (offline, tones not speech)", "local": True,
                 "required": [], "optional": [],
                 "mark": "MO",
                 "desc": "the offline test engine in this build: it answers with a "
                         "fixed transcript so the pipeline can be exercised with no "
                         "speech model running"},
        "faster_whisper": {"label": "Faster Whisper (this machine, batch segments)",
                           "local": True, "required": [],
                           # the decoding knobs the transcript guard reads; unset
                           # ones keep the shipped defaults (ADR-038)
                           "optional": ["model", "compute_type", "vad_filter",
                                        "no_speech_threshold", "log_prob_threshold",
                                        "beam_size", "min_segment_duration_s",
                                         "cpu_threads"],
                           "mark": "FW",
                           "desc": "Whisper running through the faster-whisper wheel "
                                   "inside this box: no server to start, answers per "
                                   "recorded segment rather than as a live stream",
                           "docs": [{"label": "faster-whisper (github)",
                                     "url": "https://github.com/SYSTRAN/faster-whisper"}]},
        "openai_compat": {"label": "Whisper-compatible server (/v1/audio/transcriptions)",
                          "local": False, "portable": True, "required": ["endpoint"],
                          "optional": ["model", "language"],
                          "mark": "WS",
                          "desc": "any server that answers POST /v1/audio/transcriptions: "
                                  "point it at the address that server's own page names",
                          "adapter": "openai_compat_stt"},
        # OpenAI's own audio endpoint, named because the user asked for the paid
        # services by name; its model list is the one its endpoint reference prints
        # (ADR-052), including the names that page marks as deprecated.
        "openai": {"label": "OpenAI audio (api.openai.com, /v1/audio/transcriptions)",
                   "local": False, "required": ["endpoint"],
                   "optional": ["model", "language"],
                   "mark": "OA",
                   "default_endpoint": "https://api.openai.com/v1",
                   "desc": "the transcription endpoint on OpenAI's own API: metered "
                           "separately from any ChatGPT subscription, and its docs name "
                           "older model ids as scheduled for shutdown",
                   "credential_note": "an API key from the service's own dashboard, "
                                      "which bills the metered API separately from any "
                                      "chat subscription",
                   "docs": [{"label": "its transcription endpoint reference",
                             "url": "https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create.md"}],
                   "adapter": "openai_compat_stt"},
    },
    "llm": {
        "mock": {"label": "Mock LLM (offline test)", "local": True,
                 "required": [], "optional": [],
                 "mark": "MO",
                 "desc": "the offline test engine in this build: a canned answer, so a "
                         "conversation can be walked end to end with nothing running"},
        # Ollama answers on THIS machine by default (its endpoint may point at
        # a LAN box — still not "over the internet"): the wizard must offer it
        # in local mode, or Local AI mode shows only the mock (observed: an
        # empty-looking dropdown that hid the Ollama users actually have).
        "ollama": {"label": "Ollama", "local": True, "required": [],
                   "optional": ["endpoint", "model"],
                   "mark": "OL",
                   "desc": "models through Ollama on this machine (or a LAN box): the "
                           "wizard reads its model list straight from the server that "
                           "answers",
                   "docs": [{"label": "Ollama (ollama.com)", "url": "https://ollama.com"},
                            {"label": "Source (github)", "url": "https://github.com/ollama/ollama"}]},
        "openai_compat": {"label": "OpenAI-compatible chat server", "local": False,
                          "portable": True, "required": ["endpoint"], "optional": ["model", "tools"],
                          "mark": "OC",
                          "desc": "any server that answers GET /v1/models and POST "
                                  "/v1/chat/completions: the address comes from that "
                                  "server's own page",
                          "adapter": "openai_compat"},
        # Local servers beyond Ollama (ADR-046). All of them speak the one shape
        # providers/llm/openai_compat.py already implements, which is exactly why
        # they are options and not new adapters: GET /v1/models to list, POST
        # /v1/chat/completions with SSE "data:" chunks, and the connection test
        # that re-sends a tool schema to prove any declared tool calling.
        # "endpoint" stays optional only where the default port is documented
        # upstream; where it is not verified, the card asks for the address and
        # the scan still probes the usual port and reports what answered.
        "llama_cpp": {"label": "llama.cpp server (GGUF, llama-server)", "local": True,
                      "required": [], "optional": ["endpoint", "model", "tools"],
                      "mark": "LL",
                      "desc": "a GGUF model served by llama.cpp's own llama-server: "
                              "its README prints both a Unix and a Windows command line "
                              "and states the default port",
                      "docs": [{"label": "llama-server's README",
                                "url": "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md"}]},
        "lm_studio": {"label": "LM Studio (its local server)", "local": True,
                      "required": [], "optional": ["endpoint", "model", "tools"],
                      "mark": "LM",
                      "desc": "the desktop app's local server, started from its Developer "
                              "tab or with lms server start; its docs name the default "
                              "address (http://localhost:1234) and the /v1/models listing",
                      "docs": [{"label": "LM Studio developer docs",
                                "url": "https://lmstudio.ai/docs/developer"}]},
        "gpt4all": {"label": "GPT4All (its local API server)", "local": True,
                    "required": [], "optional": ["endpoint", "model", "tools"],
                    "mark": "G4",
                    "desc": "the desktop app's API server; the card asks for the address "
                            "because the app could not verify a documented default port",
                    "docs": [{"label": "GPT4All (github)",
                              "url": "https://github.com/nomic-ai/gpt4all"}]},
        "koboldcpp": {"label": "KoboldCpp", "local": True,
                      "required": ["endpoint"], "optional": ["model", "tools"],
                      "mark": "KB",
                      "desc": "the OpenAI-compatible server KoboldCpp offers; its site "
                              "states that apps written for the OpenAI API connect to it, "
                              "and the app could not verify a documented default port",
                      "docs": [{"label": "the KoboldCpp site",
                                "url": "https://koboldcpp.net/"}]},
        "vllm": {"label": "vLLM server (OpenAI-compatible API)", "local": True,
                 "required": ["endpoint"], "optional": ["model", "tools"],
                 "mark": "VL",
                 "desc": "the OpenAI-compatible server vLLM serves; its installation "
                         "pages name the platforms and hardware it supports, which is "
                         "what tells this machine whether it can host it",
                 "docs": [{"label": "vLLM's installation guide",
                           "url": "https://docs.vllm.ai/en/stable/getting_started/installation/index.html"}]},
        "local_ai": {"label": "LocalAI", "local": True,
                     "required": ["endpoint"], "optional": ["model", "tools"],
                     "mark": "LA",
                     "desc": "the LocalAI server, addressed by hand because the app "
                             "could not verify a documented default port",
                     "docs": [{"label": "LocalAI container docs",
                               "url": "https://localai.io/docs/start/install/containers/"}]},
        # -- the paid services named one by one (ADR-051). Each entry records the
        # base URL its own docs print, so the card pre-fills the endpoint instead
        # of asking the user to find it; adapter "none" means this build has no
        # adapter for that documented path and the card says so.
        "openai": {"label": "OpenAI (api.openai.com)", "local": False,
                   "required": ["endpoint"], "optional": ["model", "tools"],
                   "mark": "OA",
                   "default_endpoint": "https://api.openai.com/v1",
                   "desc": "the chat-completions endpoint on OpenAI's API: its reference "
                           "documents GET /v1/models and POST /v1/chat/completions with "
                           "data-only SSE, so this build's adapter speaks it directly",
                   "credential_note": "an API key from OpenAI's own dashboard: the metered "
                                      "API is billed there separately from any ChatGPT "
                                      "plan",
                   "docs": [{"label": "its chat-completions reference",
                             "url": "https://developers.openai.com/api/reference/resources/chat.md"},
                            {"label": "its model list",
                             "url": "https://developers.openai.com/api/docs/models.md"}],
                   "adapter": "openai_compat"},
        "mistral": {"label": "Mistral (api.mistral.ai)", "local": False,
                    "required": ["endpoint"], "optional": ["model", "tools"],
                    "mark": "MI",
                    "default_endpoint": "https://api.mistral.ai/v1",
                    "desc": "its endpoint reference names GET /v1/models and POST "
                            "/v1/chat/completions with a text/event-stream response",
                    "credential_note": "an API key from that service's own dashboard, "
                                       "which bills the metered API separately from any "
                                       "chat subscription",
                    "docs": [{"label": "its chat endpoint reference",
                              "url": "https://docs.mistral.ai/api/endpoint/chat/"},
                             {"label": "its model comparison page",
                              "url": "https://docs.mistral.ai/inference/model-selection/"}],
                    "adapter": "openai_compat"},
        "xai": {"label": "xAI Grok (api.x.ai)", "local": False,
                "required": ["endpoint"], "optional": ["model", "tools"],
                "mark": "XAI",
                "default_endpoint": "https://api.x.ai/v1",
                "desc": "its REST reference states the API is compatible with the OpenAI "
                        "one and names GET /v1/models plus POST /v1/chat/completions",
                "credential_note": "an API key from that service's own dashboard, "
                                   "which bills the metered API separately from any "
                                   "chat subscription",
                "docs": [{"label": "its chat-completions reference",
                          "url": "https://docs.grok.com/developers/rest-api-reference/inference/chat-completions"},
                         {"label": "its model list",
                          "url": "https://docs.grok.com/developers/models"}],
                "adapter": "openai_compat"},
        "together": {"label": "Together AI (api.together.ai)", "local": False,
                     "required": ["endpoint"], "optional": ["model", "tools"],
                     "mark": "TG",
                     "default_endpoint": "https://api.together.ai/v1",
                     "desc": "its OpenAI-compatibility page names GET /v1/models and "
                             "POST /v1/chat/completions, both streams ending data: [DONE]",
                     "credential_note": "an API key from that service's own dashboard, "
                                        "which bills the metered API separately from any "
                                        "chat subscription",
                     "docs": [{"label": "its OpenAI-compatibility page",
                               "url": "https://docs.together.ai/docs/inference/openai-compatibility"},
                              {"label": "its recommended models",
                               "url": "https://docs.together.ai/docs/inference/recommended-models"}],
                     "adapter": "openai_compat"},
        # Groq's and OpenRouter's OpenAI surfaces sit behind a path prefix their
        # docs print (…/openai/v1, …/api/v1); the adapters trim one trailing /v1
        # off what the user pastes, so pasting the documented base URL works.
        "groq": {"label": "Groq (api.groq.com/openai/v1)", "local": False,
                 "required": ["endpoint"], "optional": ["model", "tools"],
                 "mark": "GQ",
                 "default_endpoint": "https://api.groq.com/openai/v1",
                 "desc": "its docs tell users to set the base URL to "
                         "https://api.groq.com/openai/v1 and document the model listing "
                         "and chat-completions paths under that prefix",
                 "credential_note": "an API key from that service's own dashboard, "
                                    "which bills the metered API separately from any "
                                    "chat subscription",
                 "docs": [{"label": "its OpenAI-compatibility page",
                           "url": "https://console.groq.com/docs/openai"},
                          {"label": "its model list",
                           "url": "https://console.groq.com/docs/models"}],
                 "adapter": "openai_compat"},
        "openrouter": {"label": "OpenRouter (openrouter.ai/api/v1)", "local": False,
                       "required": ["endpoint"], "optional": ["model", "tools"],
                       "mark": "OR",
                       "default_endpoint": "https://openrouter.ai/api/v1",
                       "desc": "one metered key for many models: its reference names GET "
                               "/api/v1/models and POST /api/v1/chat/completions, and its "
                               "own examples put Claude model ids in that OpenAI-format "
                               "request, which is how a Claude model can be reached here",
                       "credential_note": "one metered API key from that service's own "
                                          "dashboard, billed separately from any "
                                          "subscription to the services it routes to",
                       "docs": [{"label": "its chat-completions reference",
                                 "url": "https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion"},
                                {"label": "its model listing",
                                 "url": "https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties"}],
                       "adapter": "openai_compat"},
        # Documented, but not on this build's adapter: DeepSeek's reference posts the
        # chat path straight under the bare host (no /v1) and Anthropic's native chat
        # shape is POST /v1/messages with its own SSE event names, so the /v1/chat/
        # completions path this adapter speaks is not what those pages document — the
        # card prints this reason and the API refuses to save the configuration.
        "deepseek": {"label": "DeepSeek (api.deepseek.com)", "local": False,
                     "required": ["endpoint"], "optional": ["model"],
                     "mark": "DS",
                     "default_endpoint": "https://api.deepseek.com",
                     "desc": "its reference documents GET /models and POST /chat/completions "
                             "against the bare host, with no /v1 in the path",
                     "docs": [{"label": "its chat-completions reference",
                               "url": "https://api-docs.deepseek.com/api/create-chat-completion/"}],
                     "adapter": "none",
                     "adapter_why": "its own reference posts the chat path without the /v1 "
                                    "prefix this build's adapter speaks, so nothing here "
                                    "would answer it yet"},
        "anthropic": {"label": "Anthropic Claude (api.anthropic.com)", "local": False,
                      "required": ["endpoint"], "optional": ["model", "tools"],
                      "mark": "CL",
                      "default_endpoint": "https://api.anthropic.com",
                      "desc": "this app speaks this service's own API rather than the "
                              "OpenAI shape: POST /v1/messages with its named SSE events "
                              "(message_start, content_block_delta, message_stop) and GET "
                              "/v1/models for the model list. Its versioning page states "
                              "that on API version 2026-10-21 the temperature, top_p and "
                              "top_k parameters are removed and sending one returns a 400, "
                              "so this app sends none of them",
                      "credential_note": "a key from that service's own dashboard, billed "
                                         "apart from any Claude subscription",
                      "docs": [{"label": "its Messages API reference",
                                "url": "https://platform.claude.com/docs/en/api/messages/create"},
                               {"label": "its streaming events",
                                "url": "https://platform.claude.com/docs/en/build-with-claude/streaming"},
                               {"label": "its parameter versioning page",
                                "url": "https://platform.claude.com/docs/en/api/versioning"}],
                      "adapter": "anthropic"},
    },
    "tts": {
        "mock": {"label": "Mock TTS (tones, not speech)", "local": True,
                 "required": [], "optional": [],
                 "mark": "MO",
                 "desc": "this build's offline test voice: a tone where speech would go, "
                         "so a spoken turn can be followed with no voice model running"},
        "piper": {"label": "Piper (voices on this machine)", "local": True,
                  "required": [], "optional": ["voice", "voice_dir"],
                  "mark": "PP",
                  "desc": "a local ONNX voice read from a voice folder: the CPU-only "
                          "fallback, no server involved",
                  "docs": [{"label": "the Piper project page",
                            "url": "https://github.com/OHF-Voice/piper1-gpl"}]},
        "kokoro": {"label": "Kokoro-FastAPI server", "local": True,
                   "required": ["endpoint"],
                   "optional": ["model", "voice", "speed"],
                   "mark": "KC",
                   "desc": "Kokoro served as an OpenAI-shaped audio endpoint over a "
                           "LAN address: local to the house, not over the internet",
                   "docs": [{"label": "the Kokoro-FastAPI project page",
                             "url": "https://github.com/remsky/Kokoro-FastAPI"}]},
        "goldfinch": {"label": "GoldfinchTTS (flockspeech, expressive, local CPU)",
                      "local": True, "required": [],
                      # the dials flockspeech's Voice.stream() really takes
                      # (signature measured on the installed wheel:
                      # speed=1.0, steps=None, seed=0, pause=0.25); unset ones
                      # keep the engine's own values (ADR-042)
                      "optional": ["voice", "speed", "steps", "seed", "pause"],
                      "mark": "GF",
                      "desc": "the expressive local voice this box imports: no server, and "
                              "the card's dials are the ones its own stream() accepts",
                      "docs": [{"label": "the flockspeech project page",
                                "url": "https://github.com/flockspeech/flockspeech"}]},
        "openai_compat": {"label": "OpenAI-compatible speech server", "local": False,
                          "portable": True, "required": ["endpoint"], "optional": ["model", "voice", "speed"],
                          "mark": "SP",
                          "desc": "any server answering POST /v1/audio/speech: address it "
                                  "with the URL that server's page names",
                          "adapter": "openai_compat_tts"},
        "openai": {"label": "OpenAI audio (api.openai.com, /v1/audio/speech)",
                   "local": False, "required": ["endpoint", "model"],
                   "optional": ["voice", "speed"],
                   "mark": "OA",
                   "default_endpoint": "https://api.openai.com/v1",
                   "desc": "the speech endpoint on OpenAI's own API. The model has to be "
                           "chosen rather than defaulted: every name its endpoint "
                           "reference lists is marked deprecated there, scheduled to shut "
                           "down, so the app will not pick one silently",
                   "credential_note": "an API key from the service's own dashboard, "
                                      "which bills the metered API separately from any "
                                      "chat subscription",
                   "docs": [{"label": "its speech endpoint reference",
                             "url": "https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create.md"}],
                   "adapter": "openai_compat_tts"},
    },
}
_NAME_RE = re.compile(r"[A-Za-z0-9()][A-Za-z0-9 ()._-]{0,62}")
_URL_RE = re.compile(r"https?://[^/\s][^\s]*")

# ---------------------------------------------------------------------------
# Could THIS machine host that option? (ADR-053)
# ---------------------------------------------------------------------------
# A local option carries `os_support` — the operating systems that project's own
# installation page names, reduced to the tokens below, plus `os_docs`, the page
# that says so. Nothing here reads a forum, a package index or a memory of the
# product: an option with no `os_support` was not read this round, and the answer
# is then "not verified" — an explicit null, never a quiet `false` and never a
# reassuring `true`. The verdict is computed on the server so a card cannot
# invent one and the wizard cannot disagree with the API.
OS_TOKENS = ("windows", "linux", "macos")


def platform_token() -> str:
    """This machine's operating system as an os_support token ('' if unnamed)."""
    return {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(
        platform.system(), "")


def hostability(entry: dict, token: str | None = None) -> tuple[bool | None, str]:
    """(can this machine host it, the sentence saying why) for one spec entry."""
    listed = list(entry.get("os_support") or [])
    named = [t for t in listed if t in OS_TOKENS]
    extra = [t for t in listed if t not in OS_TOKENS]
    here = platform_token() if token is None else token
    page = entry.get("os_docs") or {}
    where = f" — its page: {page.get('label', 'its installation page')}" if page else ""
    if not listed:
        return None, ("its installation page has not been read by this build, so it "
                      "cannot be claimed hostable or impossible here")
    if not here:
        return None, (f"this machine reported no nameable operating system "
                      f"({platform.system() or 'unknown'})")
    if "any" in listed:
        return True, f"its own page names no operating-system limit{where}"
    if here in named:
        return True, f"its own page names {here}{where}"
    if "wsl" in extra and here == "windows":
        return False, (f"its own page runs it on Linux, on Windows only through a "
                       f"Windows Subsystem for Linux VM{where}; this machine reports "
                       "Windows and this app does not set that VM up")
    if "docker" in extra:
        return None, (f"its own page offers a container image{where}, and this app "
                      f"did not check for a container runtime on this machine")
    return False, (f"its own page names {', '.join(named)}{where}, and this machine "
                   f"reports {here}")


def spec_payload() -> dict:
    """SPEC as the app sees it, with each local option's hostability attached.

    Hosted options get no verdict: their whole point is that they answer
    somewhere else, so "can this machine host it" is not their question.
    """
    here = platform_token()
    out: dict[str, dict[str, dict]] = {}
    for kind, types in SPEC.items():
        out[kind] = {}
        for pt, entry in types.items():
            e = dict(entry)
            if entry.get("local"):
                verdict, why = hostability(entry, here)
                e["hostable_here"] = verdict
                e["hostable_why"] = why
            out[kind][pt] = e
    return out


class ProviderConfigDoc(BaseModel):
    provider_type: str
    endpoint: str | None = None
    model: str | None = None
    voice: str | None = None
    voice_dir: str | None = None
    language: str | None = None
    speed: float | None = None
    compute_type: str | None = None
    tools: bool | None = None
    # faster-whisper decoding/guard knobs (ADR-038). Bounded so the card cannot
    # store a value that silently turns the hallucination guard off: leave a
    # field unset to keep the shipped default inside the provider.
    vad_filter: bool | None = None
    no_speech_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    log_prob_threshold: float | None = Field(default=None, ge=-1.0, le=0.0)
    beam_size: int | None = Field(default=None, ge=1, le=10)
    min_segment_duration_s: float | None = Field(default=None, ge=0.05, le=5.0)
    # decode thread budget (docs/VOICE_AUDIT_2026-12.md sec 3): unset keeps the
    # library default; set it on loaded boxes so one decode does not grab every core
    cpu_threads: int | None = Field(default=None, ge=1, le=32)
    # goldfinch render dials (ADR-042): only flockspeech's spec lists them, so
    # no card can store a knob its engine ignores. Bounds match the Speech Lab.
    steps: int | None = Field(default=None, ge=1, le=50)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    pause: float | None = Field(default=None, ge=0.0, le=1.0)

    def usable(self) -> dict:
        return {k: v for k, v in self.model_dump(exclude_none=True).items() if k in FIELDS}


class ProviderConfig(BaseModel):
    id: str
    kind: str
    name: str
    doc: ProviderConfigDoc
    selected: bool = False
    has_credentials: bool = False
    last_test: dict | None = None
    created_at: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProviderConfigManager:
    def __init__(self, db: Database, secrets: SecretStore,
                 registry: ProviderRegistry, sessions, settings) -> None:
        self._db = db
        self._secrets = secrets
        self._registry = registry
        self._sessions = sessions
        self._settings = settings
        self._instances: dict[str, object] = {}
        self._keepalive: list[object] = []

    # -- reading -----------------------------------------------------------------
    async def list(self, kind: str | None = None) -> list[ProviderConfig]:
        sql, args = "SELECT * FROM provider_configs", ()
        if kind:
            sql, args = "SELECT * FROM provider_configs WHERE kind = ?", (kind,)
        rows = await self._db.fetchall(sql, args)
        out = [self._row(r) for r in rows]
        out.sort(key=lambda c: c.created_at or c.id)
        return out

    @staticmethod
    def _row(row) -> ProviderConfig:
        blob = json.loads(row["settings"])
        return ProviderConfig(
            id=row["id"], kind=row["kind"], name=row["name"],
            doc=ProviderConfigDoc.model_validate(blob["doc"]),
            selected=bool(blob.get("selected")),
            has_credentials=bool(blob.get("has_credentials")),
            last_test=blob.get("last_test"),
            created_at=blob.get("created_at", ""),
        )

    async def get(self, kind: str, config_id: str) -> ProviderConfig | None:
        row = await self._db.fetchone(
            "SELECT * FROM provider_configs WHERE id = ? AND kind = ?", (config_id, kind))
        return self._row(row) if row else None

    async def get_any(self, config_id: str) -> ProviderConfig | None:
        row = await self._db.fetchone("SELECT * FROM provider_configs WHERE id = ?", (config_id,))
        return self._row(row) if row else None

    async def store(self, cfg: ProviderConfig) -> None:
        blob = {"doc": cfg.doc.model_dump(exclude_none=True),
                "selected": cfg.selected, "has_credentials": cfg.has_credentials,
                "last_test": cfg.last_test, "created_at": cfg.created_at or _now()}
        await self._db.execute("UPDATE provider_configs SET settings = ? WHERE id = ?",
                               (json.dumps(blob), cfg.id))

    # -- validation --------------------------------------------------------------
    @staticmethod
    def _why_usable(kind: str, provider_type: str, doc: ProviderConfigDoc,
                    name: str, has_key: bool) -> str:
        """'' when the configuration can be saved, else the reason (402-style text)."""
        if kind not in KINDS:
            return f"unknown provider category {kind!r} (stt|llm|tts)"
        table = SPEC[kind]
        if provider_type not in table:
            return (f"unknown provider type {provider_type!r} for {kind}; "
                    f"known: {', '.join(sorted(table))}")
        if not _NAME_RE.fullmatch(name):
            return "name must start with a letter, digit or ( and may use letters/digits/space/( )._- up to 63 characters"
        spec = table[provider_type]
        # An option whose documented API this build has no adapter for is refused
        # here as well as on its card (ADR-051), so the card's "no adapter yet"
        # sentence is the same sentence the API answers with.
        if spec.get("adapter") == "none":
            return (f"{provider_type} has no adapter in this build yet: "
                    f"{spec.get('adapter_why') or 'nothing here speaks that documented API'}")
        fields = doc.usable()
        allowed = set(spec["required"]) | set(spec["optional"])
        for req in spec["required"]:
            if not fields.get(req):
                return f"{provider_type} needs a value for {req}"
        for k in sorted(fields):
            if k not in allowed:
                return f"{provider_type} has no field {k!r} (allowed: {', '.join(sorted(allowed)) or 'none'})"
            if fields[k] == "" and k in set(spec["required"]) | set(spec["optional"]):
                return f"{k} must have a value, or remove the field instead of blanking it"
        url = fields.get("endpoint")
        if url and not _URL_RE.fullmatch(url):
            return f"endpoint {url!r} is not a usable http(s) URL"
        if url and url.lower().startswith("https://") and not has_key:
            return ("a https endpoint is treated as hosted and needs an API key "
                    "(use the credential field, or point at the local http:// endpoint)")
        speed = fields.get("speed")
        if speed is not None and not 0.25 <= float(speed) <= 4.0:
            return "speed must be between 0.25 and 4.0"
        return ""

    # -- CRUD --------------------------------------------------------------------
    async def create(self, kind: str, provider_type: str, name: str,
                     doc: ProviderConfigDoc, api_key: str | None = None) -> ProviderConfig:
        doc = doc.model_copy(update={"provider_type": provider_type})
        why = self._why_usable(kind, provider_type, doc, name, bool(api_key))
        if why:
            raise ValueError(why)
        cid = f"pcfg-{uuid.uuid4().hex[:12]}"
        # The first setup saved in a category becomes its default, so the product
        # surface never shows "no default" for a category the user has configured.
        first = not any(c.selected for c in await self.list(kind))
        blob = {"doc": doc.model_dump(exclude_none=True), "selected": first,
                "has_credentials": bool(api_key), "last_test": None,
                "created_at": _now()}
        try:
            await self._db.execute(
                "INSERT INTO provider_configs (id, kind, name, settings) VALUES (?,?,?,?)",
                (cid, kind, name, json.dumps(blob)))
        except Exception as exc:  # UNIQUE(kind, name) collision
            raise ValueError(f"a {kind} configuration is already named {name!r}") from exc
        if api_key:
            await self._put_secret(cid, kind, api_key)
        return await self.get(kind, cid) or ProviderConfig(
            id=cid, kind=kind, name=name, doc=doc, has_credentials=bool(api_key),
            created_at=blob["created_at"])

    async def update(self, cfg: ProviderConfig, doc: ProviderConfigDoc,
                     name: str | None = None) -> ProviderConfig | None:
        merged = cfg.doc.model_copy(update={k: v for k, v in doc.usable().items()})
        new_name = name or cfg.name
        why = self._why_usable(cfg.kind, merged.provider_type, merged, new_name,
                               cfg.has_credentials)
        if why:
            raise ValueError(why)
        if new_name != cfg.name:
            try:
                await self._db.execute(
                    "UPDATE provider_configs SET name = ? WHERE id = ?", (new_name, cfg.id))
            except Exception as exc:
                raise ValueError(f"another configuration already uses the name {new_name!r}") from exc
        updated = cfg.model_copy(update={"doc": merged, "name": new_name, "last_test": None})
        await self.store(updated)
        await self._retire(cfg.id)
        return await self.get_any(cfg.id)

    async def remove(self, cfg: ProviderConfig) -> bool:
        await self._drop_secret(cfg.id, cfg.kind)
        await self._retire(cfg.id)
        cur = await self._db.execute("DELETE FROM provider_configs WHERE id = ?", (cfg.id,))
        return cur.rowcount > 0

    async def duplicate(self, cfg: ProviderConfig) -> ProviderConfig | None:
        blob = {"doc": cfg.doc.model_dump(exclude_none=True), "selected": False,
                "has_credentials": False, "last_test": None, "created_at": _now()}
        cid = f"pcfg-{uuid.uuid4().hex[:12]}"
        try:
            await self._db.execute(
                "INSERT INTO provider_configs (id, kind, name, settings) VALUES (?,?,?,?)",
                (cid, cfg.kind, f"{cfg.name} (copy)", json.dumps(blob)))
        except Exception:
            return None  # name collision: caller offers to rename
        return await self.get_any(cid)

    async def select(self, cfg: ProviderConfig) -> ProviderConfig | None:
        """This configuration becomes the category default."""
        if not await self.get(cfg.kind, cfg.id):
            return None
        for other in await self.list(cfg.kind):
            if other.selected and other.id != cfg.id:
                await self.store(other.model_copy(update={"selected": False}))
                await self._retire(other.id)
        await self.store(cfg.model_copy(update={"selected": True}))
        return await self.get_any(cfg.id)

    async def record_test(self, cfg: ProviderConfig, report: dict) -> ProviderConfig | None:
        if not await self.get(cfg.kind, cfg.id):
            return None
        return await self._save_report(cfg, report)

    async def _save_report(self, cfg: ProviderConfig, report: dict) -> ProviderConfig | None:
        await self.store(cfg.model_copy(update={
            "last_test": {**report, "at": _now()}, "created_at": cfg.created_at or _now()}))
        return await self.get_any(cfg.id)

    # -- credentials -------------------------------------------------------------
    async def _put_secret(self, cid: str, kind: str, api_key: str) -> None:
        blob = self._secrets.encrypt(json.dumps({"api_key": api_key}))
        await self._db.execute(
            "INSERT OR REPLACE INTO credentials (provider_ref, enc_blob, updated_at) VALUES (?,?,?)",
            (f"{kind}:{cid}", blob, _now()))

    async def _drop_secret(self, cid: str, kind: str) -> None:
        await self._db.execute("DELETE FROM credentials WHERE provider_ref = ?", (f"{kind}:{cid}",))

    async def _api_key(self, cfg: ProviderConfig) -> str:
        row = await self._db.fetchone(
            "SELECT enc_blob FROM credentials WHERE provider_ref = ?", (f"{cfg.kind}:{cfg.id}",))
        if not row:
            return ""
        try:
            return json.loads(self._secrets.decrypt(row["enc_blob"])).get("api_key", "")
        except (ValueError, json.JSONDecodeError) as exc:
            log.warning("credential for %s could not be decrypted: %s", cfg.id, exc.__class__.__name__)
            return ""

    async def _reveal(self, config_id: str, kind: str) -> str | None:
        """The credential itself, for the one explicit reveal route.

        Callers must confirm; nothing else in the app reads this back.
        """
        row = await self._db.fetchone(
            "SELECT enc_blob FROM credentials WHERE provider_ref = ?", (f"{kind}:{config_id}",))
        if not row:
            return None
        try:
            return json.loads(self._secrets.decrypt(row["enc_blob"])).get("api_key")
        except (ValueError, json.JSONDecodeError) as exc:
            log.warning("credential for %s could not be decrypted: %s",
                        config_id, exc.__class__.__name__)
            return None

    # -- live instances ----------------------------------------------------------
    def _build(self, cfg: ProviderConfig, api_key: str = ""):
        """Build the provider instance behind a saved configuration (no secrets leak)."""
        f = cfg.doc.usable()
        pt = cfg.doc.provider_type
        if cfg.kind == "stt":
            if pt == "mock":
                return build_stt("mock")
            if pt == "faster_whisper":
                # unset tuning fields keep the provider's shipped defaults
                # (ADR-038), so a plain card still gets the tightened guard
                fw = {"model_id": f.get("model", "base.en"),
                      "compute_type": f.get("compute_type", "int8")}
                for k in ("vad_filter", "no_speech_threshold", "log_prob_threshold",
                          "beam_size", "min_segment_duration_s", "cpu_threads"):
                    if f.get(k) is not None:
                        fw[k] = f[k]
                return FasterWhisperSTT(**fw)
            if pt == "openai_compat":
                return OpenAICompatSTT(f["endpoint"], api_key=api_key,
                                       model=f.get("model") or "whisper",
                                       language=f.get("language") or "")
        if cfg.kind == "tts":
            if pt == "mock":
                return build_tts("mock")
            if pt == "piper":
                return build_tts("piper", voice=f.get("voice", ""),
                                 voice_dir=f.get("voice_dir", ""))
            if pt == "kokoro":
                return KokoroTTS(f["endpoint"], voice=f.get("voice", ""),
                                 model=f.get("model") or "kokoro",
                                 speed=float(f.get("speed", 1.0)))
            if pt == "goldfinch":
                # the card's render dials become the instance's defaults, so a
                # live spoken turn gets the same pacing the Speech Lab offers;
                # a per-request setting still wins over them (adapter merge)
                gf = {k: f[k] for k in ("speed", "steps", "seed", "pause")
                      if f.get(k) is not None}
                return build_tts("goldfinch", voice=f.get("voice", ""),
                                 defaults=gf or None)
            if pt == "openai_compat":
                return OpenAICompatTTS(f["endpoint"], api_key=api_key,
                                       model=f.get("model") or "tts-1",
                                       voice=f.get("voice", ""),
                                       speed=float(f.get("speed", 1.0)))
        if cfg.kind == "llm":
            if pt == "mock":
                return MockLLM()
            if pt == "ollama":
                return OllamaLLM(f.get("endpoint") or DEFAULT_OLLAMA)
            if pt == "anthropic":
                # its own API shape (providers/llm/anthropic.py), reached with a
                # key from that service's dashboard; the adapter raises if the
                # key is missing rather than sending an anonymous call
                return AnthropicLLM(f.get("endpoint") or ANTHROPIC_DEFAULT_BASE,
                                    api_key=api_key, model=f.get("model") or "",
                                    tools=bool(f.get("tools")), name=pt)
            if pt == "openai_compat":
                return OpenAICompatLLM(f["endpoint"], api_key=api_key,
                                       model=f.get("model") or "",
                                       tools=bool(f.get("tools")))
            # one adapter, many servers: every local option above answers the same
            # /v1/models + /v1/chat/completions surface openai_compat.py speaks
            if pt in _LLM_COMPAT_TYPES:
                endpoint = f.get("endpoint") or LOCAL_LLM_DEFAULTS.get(pt, "")
                if not endpoint:
                    # the card was saved without an address and this type has no
                    # documented default: nothing sensible can be built
                    raise ValueError(f"{pt} needs an endpoint before it can be used")
                return OpenAICompatLLM(endpoint, api_key=api_key,
                                       model=f.get("model") or "",
                                       tools=bool(f.get("tools")),
                                       name=pt)
        raise ValueError(f"no builder for {cfg.kind}/{pt}")

    async def _instance(self, cfg: ProviderConfig):
        live = self._instances.get(cfg.id)
        if live:
            return live
        api_key = await self._api_key(cfg)
        try:
            inst = self._build(cfg, api_key)
        except ValueError as exc:
            log.error("configuration %s cannot be built: %s", cfg.id, exc)
            return None
        self._instances[cfg.id] = inst
        return inst

    async def resolve(self, kind: str) -> object | None:
        """Instance for the category default, or None (meaning: keep the fallback)."""
        for cfg in await self.list(kind):
            if cfg.selected:
                return await self._instance(cfg)
        return None

    async def resync(self, state) -> None:
        """Point app.state.stt / app.state.tts (and the LLM registry) at the defaults.

        A replaced engine is shut down only while no session is open: a session
        captured its engines at start, so one mid-conversation still needs it.
        """
        for kind in KINDS:
            cfgs = await self.list(kind)
            if cfgs and not any(c.selected for c in cfgs):
                # A category the user configured must always have one default: an
                # older database can hold configs saved before the first-add rule, so
                # the oldest one is adopted and the choice is written to disk.
                oldest = min(cfgs, key=lambda c: c.created_at)
                await self.select(oldest)
        for kind, attr in (("stt", "stt"), ("tts", "tts")):
            if not await self.list(kind):
                continue  # nothing configured in-app: the environment bootstrap stands
            wanted = await self.resolve(kind)
            current = getattr(state, attr, None)
            if wanted is current:
                continue
            if current is not None:
                await self._retire_ref(current)
            setattr(state, attr, wanted)
        selected_inst = None
        for cfg in await self.list("llm"):
            if not cfg.selected:
                self._registry.unregister_llm(cfg.id)
                continue
            inst = await self._instance(cfg)
            if inst is None:
                continue
            self._registry.register_llm(inst, key=cfg.id)
            selected_inst = inst
            named = cfg.doc.usable().get("model")
            if named:
                inst.default_model = named  # resolver precedence: card model > listing-order guess
        # The LLM category default, exposed the same way app.state.stt/tts are:
        # the orchestrator uses it when a profile still names a bootstrap
        # provider ('ollama'/'mock_llm') — the card's address AND model answer.
        setattr(state, "selected_llm", selected_inst)

    async def _retire(self, config_id: str) -> None:
        self._registry.unregister_llm(config_id)
        await self._retire_ref(self._instances.pop(config_id, None))

    async def _retire_ref(self, inst) -> None:
        if inst is None:
            return
        if not self._sessions.live_ids():
            try:
                await inst.shutdown()
            except Exception as exc:
                log.warning("provider shutdown failed: %s", exc.__class__.__name__)
        else:
            self._keepalive.append(inst)

    async def shutdown_all(self) -> None:
        for inst in list(self._instances.values()) + self._keepalive:
            try:
                await inst.shutdown()
            except Exception as exc:
                log.warning("provider shutdown failed: %s", exc.__class__.__name__)
        self._instances.clear()
        self._keepalive.clear()
