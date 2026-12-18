# syntax=docker/dockerfile:1
# LocFinch single image: built frontend served by the FastAPI backend (ADR-013).

FROM node:22-alpine AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
# Built and booted on this machine (measured live on the maintainer's box): the image's own frontend
# build runs here, GET /api/v1/healthz answers 200 from the host and from the HEALTHCHECK
# below, and the vendored VAD model loads on the image's python 3.12.16 (aiortc 1.17.2 +
# av 19.0.2 + onnxruntime 1.32.0 install and import there). Still unproven inside the
# container: TURN, and a real Home Assistant (the HA side has only met a fake one).
ENV PYTHONUNBUFFERED=1 \
    LF_DATA_DIR=/app/data \
    LF_STATIC_DIR=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt ./
# pip stays in this image on purpose: the one-click provider installs (ADR-043) run it at
# runtime, so it cannot just be deleted. The slim base's own pip (25.0.1 when this was
# written) carried published advisories — the first dependency scan of the running
# container found 12 of them in that one package and nothing else ). Upgrading it is the fix; the version is pinned so a rebuild is reproducible
# rather than "whatever pip is today", and the same scan is a release step now
# (SECURITY.md, dependency scanning).
RUN python -m pip install --no-cache-dir --upgrade "pip==26.3.1"
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
# The Silero VAD model is vendored in the repo (models/README.md, sha256) and core/vad.py
# loads it from <app-root>/models/silero_vad.onnx — without this COPY the image has no
# VAD and every call fails at runtime.
COPY backend/models/silero_vad.onnx ./models/silero_vad.onnx
# The shipped default engines (ADR-058, the maintainer's pick 2026-12-13) are installed
# HERE, because the config defaults in app/config.py name them: the default image
# comes up able to listen (faster-whisper) and speak (flockspeech Goldfinch), with
# Piper present as the neutral fallback the docs name. flockspeech bundles its two
# voices in the wheel (no weight download at run time); it needs phonemizer +
# espeakng-loader, and that GPL-3.0 dependency chain is already flagged in
# the maintainer's known-issues list for the licensing review.
# To ship a leaner image, override the build arg — the app then reports the engine
# it was asked for as NOT INSTALLED (its own connection test says so), never a fake
# one:   docker compose build --arg OPTIONAL_ENGINES=""
# Pin what you install, e.g. "faster-whisper==1.2.1 piper-tts==1.9.0".
ARG OPTIONAL_ENGINES="faster-whisper==1.2.1 piper-tts==1.9.0 flockspeech==0.2.3 phonemizer==3.6.0 espeakng-loader"
RUN if [ -n "${OPTIONAL_ENGINES}" ]; then pip install --no-cache-dir ${OPTIONAL_ENGINES}; fi
COPY --from=frontend /fe/dist ./frontend/dist
EXPOSE 8000
VOLUME ["/app/data"]
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/healthz',timeout=3).status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
