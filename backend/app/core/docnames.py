"""Model and voice names each provider's OWN documentation prints.

The setup screen asks for a model name and a voice name. Most people do not
know what to type there, and this app must not answer that question out of its
own head — so every name below was copied from the provider's own page, with
that page kept next to the name so a reader can check it. Nothing here is a
claim that a name still works tomorrow: the tables are a dated snapshot
(``as_of``), and wherever the provider has a live list endpoint the app queries
it and the live answer wins (see the ``/v1/models`` probes in
``providers/llm/*`` and ``core/discover.py``).

Two honesty rules the guard test in ``tests/test_docnames.py`` enforces:

1. every table carries ``source`` — one label and one URL of the page the names
   came from — and every name is a string the provider prints, not a
   reconstruction (no lower-casing, no renaming, no invented aliases);
2. a name marked ``deprecated`` carries the reason in its ``note``, and a table
   whose page never named a default says so in ``note`` rather than leaving one
   entry unmarked so it looks like the default.

The date each table was last read is the module-level ``DOC_AS_OF``; bump it
when the tables are refreshed, since that is the only thing telling a reader
how stale a snapshot may be.
"""
from __future__ import annotations

# when these pages were last read — the snapshot's only expiry marker
DOC_AS_OF = "2026-12-13"

# provider types whose address is a server anyone can run, so their model list
# comes from that server (GET /v1/models) rather than from a page on the web
LIVE_LIST_TYPES = frozenset({"openai_compat", "llama_cpp", "lm_studio", "gpt4all",
                             "koboldcpp", "vllm", "local_ai"})

# llm: the model ids each service's own model page prints. Kept to the ids that
# page shows for chat; the page URL is printed on the card so the reader can see
# the whole list, which for most of these is far longer than any app should ship.
MODEL_NAMES: dict[str, dict] = {
    "openai": {
        "source": {"label": "its model catalog",
                   "url": "https://developers.openai.com/api/docs/models"},
        "note": "the catalog recommends GPT-6.3 Astra as its flagship and GPT-6.2 Sol "
                "for most API work; it names no default for the model field",
        "ids": [
            {"id": "gpt-6.3-astra", "note": "catalog: flagship, 1,050,000 context"},
            {"id": "gpt-6.2-sol", "note": "catalog: go-to model; rejects reasoning_effort none"},
            {"id": "gpt-6.1-terra", "note": "catalog: fast; tool calling on the Responses API"},
            {"id": "gpt-6-luna", "note": "catalog: efficient; Chat Completions needs "
                                         "reasoning_effort none for function calling"},
            {"id": "gpt-oss-120b", "note": "catalog: open-weight, Apache 2.0"},
            {"id": "gpt-oss-20b", "note": "catalog: open-weight, low latency"},
            {"id": "gpt-4o", "note": "catalog: deprecated; its deprecations page gives "
                                     "Jan 14, 2027 as the shutdown date", "deprecated": True},
            {"id": "gpt-4o-mini", "note": "catalog: deprecated; shutdown Jan 14, 2027",
             "deprecated": True},
        ],
    },
    "anthropic": {
        "source": {"label": "its models overview",
                   "url": "https://platform.claude.com/docs/en/models/overview"},
        "note": "the page prints these four ID strings and says to start with Claude "
                "Opus 5.5 for most workloads; it names no default for the model field. "
                "Older models appear there by name only, with no ID printed, so they "
                "are not listed",
        "ids": [
            {"id": "claude-opus-5-5", "note": "overview: start here for most workloads; "
                                              "1M context"},
            {"id": "claude-sonnet-5-5", "note": "overview: best combination of speed and "
                                                "intelligence"},
            {"id": "claude-haiku-5-5", "note": "overview: fastest, for high-volume tasks"},
            {"id": "claude-fable-5-2", "note": "overview: demanding reasoning and "
                                               "long-horizon agentic work"},
        ],
    },
    "mistral": {
        "source": {"label": "its model overview",
                   "url": "https://docs.mistral.ai/models/"},
        "note": "its chat reference defers to this page for the model field and prints "
                "mistral-large-latest as the example; no default is stated",
        "ids": [
            {"id": "mistral-large-latest", "note": "the example its chat reference prints"},
            {"id": "mistral-large-4", "note": "overview: Large 4, 1M context"},
            {"id": "mistral-small-latest", "note": "overview: Small 4 alias, 256K context"},
            {"id": "ministral-8b-latest", "note": "overview: Ministral 3 (8B) alias"},
            {"id": "ministral-3b-latest", "note": "overview: Ministral 3 (3B) alias"},
            {"id": "mistral-large-2512", "note": "overview: deprecated, retired "
                                                 "2027-04-30, alternative Mistral Large 4",
             "deprecated": True},
        ],
    },
    "groq": {
        "source": {"label": "its supported-models page",
                   "url": "https://console.groq.com/docs/models"},
        "note": "ids exactly as that page prints them (many carry an owner prefix). The "
                "live list sits behind GET https://api.groq.com/openai/v1/models with a "
                "key, and that is what the test button reads",
        "ids": [
            {"id": "openai/gpt-oss-120b", "note": "page: featured production model, 131K context"},
            {"id": "openai/gpt-oss-20b", "note": "page: production model"},
            {"id": "llama-3.1-8b-instant", "note": "page: production; its own deprecations "
                                                   "page announced shutdown 08/16/26 for the "
                                                   "free and developer tiers", "deprecated": True},
            {"id": "llama-3.3-70b-versatile", "note": "page: production; the same shutdown "
                                                      "notice applies", "deprecated": True},
            {"id": "qwen/qwen3.8-27b", "note": "page: preview model"},
        ],
    },
    "xai": {
        "source": {"label": "its models page", "url": "https://docs.grok.com/developers/models"},
        "note": "from the Text API Pricing table; the page calls no model the default and "
                "prints no retirement date. Its Speech-to-Speech voice id grok-voice-2.0 "
                "is marked deprecated there, which is a voice, not a chat model",
        "ids": [
            {"id": "grok-4.7", "note": "page: newest, for code and chat, 500k context"},
            {"id": "grok-4.6", "note": "page: text API, 500k context"},
            {"id": "grok-4.5", "note": "page: text API, 500k context"},
            {"id": "grok-4.3", "note": "page: text API, 1M context"},
            {"id": "grok-4.20-0309-reasoning", "note": "page: dated release, so it will not "
                                                       "be updated"},
        ],
    },
    "together": {
        "source": {"label": "its recommended-models page",
                   "url": "https://docs.together.ai/docs/inference/recommended-models"},
        "note": "this page recommends models rather than listing its whole catalog; the "
                "full serverless list is on a page the reader has to open, so only the "
                "ids printed here ship",
        "ids": [
            {"id": "moonshotai/Kimi-K3.1-Pro", "note": "page: recommended for chat, "
                                                       "reasoning and vision"},
            {"id": "zai-org/GLM-5.3", "note": "page: recommended for coding agents"},
            {"id": "zai-org/GLM-5.3-Flash", "note": "page: recommended for function calling"},
            {"id": "deepseek-ai/DeepSeek-V4.1-Flash-1017", "note": "page: recommended "
                                                                   "mid-size general model"},
            {"id": "Qwen/Qwen3.5-9B", "note": "page: recommended small and fast"},
        ],
    },
    "openrouter": {
        "source": {"label": "its models API guide",
                   "url": "https://openrouter.ai/docs/api_reference/models"},
        "note": "the field takes any slug in its live catalog — the guide reports "
                "hundreds of them and prints only a handful as examples, so the list "
                "below is examples, not a menu. Its GET /api/v1/models answers the real "
                "list, and that is what this app reads when the address is tested",
        "ids": [
            {"id": "openai/gpt-5.4", "note": "printed in its own example URLs"},
            {"id": "anthropic/claude-sonnet-4.5", "note": "printed as an alias target — the "
                                                          "route to a Claude model here"},
            {"id": "anthropic/claude-3.5-sonnet", "note": "printed as the example request id"},
            {"id": "meta-llama/llama-3.3-70b-instruct", "note": "printed in its endpoints example"},
            {"id": "openrouter/auto", "note": "its dynamic router; the page shows price "
                                              "fields as -1 because cost depends on the "
                                              "provider it lands on"},
        ],
    },
    "ollama": {
        "source": {"label": "its model library", "url": "https://ollama.com/library"},
        "note": "the library prints bare names plus size tags, so pull a tag like "
                "llama3.1:8b; the app lists what the running server actually has "
                "(GET /api/tags) and that list wins. Entries tagged cloud on the page "
                "are its hosted models rather than something this machine can run",
        "ids": [
            {"id": "llama3.1", "note": "library: tools tag; 8b / 70b / 405b size tags"},
            {"id": "llama3.2", "note": "library: tools tag; 1b / 3b tags"},
            {"id": "qwen3", "note": "library: tools and thinking tags; 0.6b up to 235b"},
            {"id": "gemma3", "note": "library: vision tag; the page calls it a single-GPU model"},
            {"id": "deepseek-r1", "note": "library: tools and thinking tags; 1.5b up to 671b"},
            {"id": "qwen2.5-coder", "note": "library: tools tag; code-specific"},
            {"id": "mistral", "note": "library: tools tag; 7b"},
            {"id": "gpt-oss", "note": "library: carries the page's cloud tag (20b / 120b)"},
        ],
    },
}

# stt: the model names the transcription reference names
STT_MODEL_NAMES: dict[str, dict] = {
    "openai": {
        "source": {"label": "its transcription reference",
                   "url": "https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create"},
        "note": "the model parameter's own option list. Its deprecations page gives "
                "Feb 26, 2027 as the shutdown date for whisper-1 and the gpt-4o-transcribe "
                "family",
        "ids": [
            {"id": "gpt-transcribe", "note": "reference: supports keywords and languages"},
            {"id": "gpt-4o-transcribe", "note": "reference: response_format json only"},
            {"id": "gpt-4o-mini-transcribe", "note": "reference: response_format json only"},
            {"id": "whisper-1", "note": "reference: streaming not supported and ignored; "
                                        "shutdown date Feb 26, 2027 on its deprecations page",
             "deprecated": True},
            {"id": "gpt-4o-transcribe-diarize", "note": "reference: needs chunking_strategy "
                                                        "past 30 seconds; diarized_json for "
                                                        "speakers"},
        ],
    },
}

# tts / stt voices, filled from each project's own page; the piper, kokoro and
# goldfinch lists already live in core/voicepresets.py and are merged with these
VOICE_NAMES: dict[str, dict] = {}


def names_payload() -> dict:
    """The tables as one JSON shape for the setup screen. Each name table is
    flattened to what the Model/Voice dropdowns offer: one entry per name, the
    per-name ``note`` saying where it came from (``deprecated`` flags names the
    page marks for shutdown). The table-level source/note stays off the wire —
    the service's card already links that exact page (ADR-051), so the
    dropdown can afford the shorter shape."""
    flat = {ptype: [dict(e) for e in entry["ids"]]
            for ptype, entry in MODEL_NAMES.items()}
    stt = {ptype: [dict(e) for e in entry["ids"]]
           for ptype, entry in STT_MODEL_NAMES.items()}
    voices = {ptype: [dict(e) for e in entry["ids"]]
              for ptype, entry in VOICE_NAMES.items()}
    return {
        "as_of": DOC_AS_OF,
        "live_list_types": sorted(LIVE_LIST_TYPES),
        "models": flat,
        "stt_models": stt,
        "voices": voices,
    }
