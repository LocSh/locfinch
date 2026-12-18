# HARDWARE.md — what this dev machine can run

Detected: AMD Ryzen 7 9800X3D (8 cores / 16 threads), 61.6 GB system memory, AMD Radeon RX 7900 XTX (24 GB graphics memory) + integrated Radeon graphics. Ollama 0.40.21 installed, models already present (listed below).

## Verdict
- **LLMs (comfortable):** the 24 GB graphics memory fits models up to roughly 20–30B parameters at typical 4-bit quality without slowing down. Already pulled: qwen3.5 (9.7B, 6.1 GB), gemma4:12b (7.5 GB), gpt-oss:20b (12.8 GB), gemma3:27b (16.2 GB), qwen3-coder:30b (17.3 GB). For voice conversation we recommend the smaller/faster ones (qwen3.5-class) so replies start quickly.
- **STT (comfortable):** Whisper large runs locally with heavy headroom on this GPU; CPU-only also fine for real-time sizes.
- **TTS (easy):** Piper and similar local TTS use very little memory; completely comfortable.
- **MetaHuman / Pixel Streaming (Phase 8): feasible.** 24 GB graphics memory is enough to run Unreal + Pixel Streaming on this box alongside an 8–12B LLM. (Not tested yet — capability only.)
- **Docker:** installed on this box (Docker Desktop) — the compose image was built and the container booted, with evidence recorded in CHANGELOG.md.

## What this note is
A note about ONE machine: the dev box this project was built and verified on. It is not a
requirement and not a claim about your hardware. The app reads whatever machine it runs on: the
setup wizard's "what this machine can run" card asks the operating system for the processor,
memory and graphics memory, answers in plain words, and prints the arithmetic behind every size
call (the route behind it is `GET /api/v1/system/hardware`).

## Notes
- Ollama /api/show on this version reports a `capabilities` list (e.g. completion, vision, tools, thinking) — LocFinch reads it instead of guessing. Verified live 2026-12-09.
- qwen3.5:latest details: qwen35 family, 9.7B params, Q4_K_M quant, 262144 ctx (served ctx 65536), capabilities: completion, vision, tools, thinking.
