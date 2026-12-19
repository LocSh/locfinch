"""One-click setup: the app writes its own compose file, starts ONE service, waits
until that service really answers, then creates and defaults the provider card.

Why this exists: the guided setup could tell the maintainer what to run but not run it,
so every missing service still meant reading a panel and typing docker commands
himself. The maintainer asked for a dropdown per category and an Install button. This
module makes that button real -- and keeps the honesty contract the rest of the app
already holds:

  * NOTHING IS CLAIMED UNTIL IT ANSWERS. After the compose start the service is
    re-probed on the very route discovery probes (GET /api/tags, GET /health), so
    "installed" means the service answered, not that docker exited 0. The wait
    reports the port and the detail of the answer.
  * TWO CLICKS, SHOWN FIRST. GET /providers/install/plans carries the exact
    command, the image, the port and which file will be written; the UI shows that
    card before it posts anything. The POST only runs with confirm=true, and a
    service the machine already runs is never started a second time.
  * ONLY WHAT A VETTED IMAGE EXISTS FOR IS AUTO-INSTALLED. Auto-install exists for
    the three services whose upstream images core/discover.py already names in its
    "get this tool" panels. The wheels that run inside this box (faster-whisper,
    piper-tts, flockspeech/Goldfinch) are labelled "nothing to install -- this box
    already runs it" and the button only writes the card. Things with no upstream
    image (Piper's HTTP server) stay manual and say so; nothing is invented.
  * THE COMPOSE FILE IS THE APP'S OWN. It is written deterministically. If the
    file on disk is not exactly what the app wrote (the maintainer edited it, or put
    foreign services in it) the app refuses to rewrite it and says so -- silent
    clobbering of someone's edits is not on offer.
  * HOST COMMANDS RUN WITHOUT A SHELL, OUTPUT TO A FILE (no pipes), inside a time
    box; the tail of that log is quoted back as "what the tool said", never
    reworded into a claim. The docker program is resolved the way the machine
    keeps it (PATH first, then Docker Desktop's own command folder) and the card
    names the exact path it will run.

Tunables are module constants, like core/discover.py's scan surface: they are not
settings, so the config/docs drift guards stay untouched.
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ..core.providercfg import ProviderConfigDoc
from ..providers.failures import scrub_secrets

log = logging.getLogger("locfinch.installs")

# ---------------------------------------------------------------------------
# Time boxes (constants, not settings -- see header note)
# ---------------------------------------------------------------------------
DOCKER_PROBE_S = 15.0        # `docker version` sanity probe
START_TIMEOUT_S = 900.0      # image pull + container start, the generous one
LISTEN_TIMEOUT_S = 90.0      # waiting for the service to answer after start
PROBE_S = 2.0                # one health probe while waiting
POLL_S = 2.0                 # gap between probes while waiting
TAIL_LINES = 14              # log lines quoted back to the UI
HOST = "127.0.0.1"

SERVICES_FILE = "docker-compose.services.yml"
FILE_HEADER = (
    "# Written by LocFinch when the Install button is used -- do not hand-edit\n"
    "# the stanzas below: if this file is edited, the app refuses to rewrite it\n"
    "# and says so. Start one service with:\n"
    "#   docker compose -f docker-compose.services.yml up -d <name>\n"
)
COMPOSE_NAME = "locfinch-services"

# compose stanza per service, in the style of this repo's own compose files; the
# images are the same ones core/discover.py's "get this tool" panels name.
STANZAS: dict[str, str] = {
    "kokoro": (
        "  kokoro:\n"
        "    image: ghcr.io/remsky/kokoro-fastapi-cpu:latest\n"
        "    ports: [\"8880:8880\"]\n"
    ),
    "ollama": (
        "  ollama:\n"
        "    image: ollama/ollama:latest\n"
        "    ports: [\"11434:11434\"]\n"
        "    volumes:\n"
        "      - ollama-models:/root/.ollama\n"
    ),
    "whisper": (
        "  whisper:\n"
        "    image: onerahmet/openai-whisper-asr-webservice:latest\n"
        "    ports: [\"9003:9000\"]   # upstream default is 9000\n"
        "    env:\n"
        "      ASR_ENGINE: faster_whisper\n"
        "      ASR_MODEL: base\n"
    ),
}
VOL_LINES: dict[str, str] = {"ollama": "  ollama-models:\n"}


def compose_document(names) -> str:
    """The whole file the app writes for those compose service names."""
    names = sorted(names)
    text = (FILE_HEADER
            + f"name: {COMPOSE_NAME}\n\nservices:\n"
            + "".join(STANZAS[n] for n in names))
    volumes = [VOL_LINES[n] for n in names if n in VOL_LINES]
    if volumes:
        text += "\nvolumes:\n" + "".join(volumes)
    return text


def _names_in(text: str) -> set[str]:
    """Compose service names a generated file already declares (top level only)."""
    out: set[str] = set()
    for line in text.splitlines():
        if line.startswith("  ") and not line.startswith("    ") and line.endswith(":"):
            name = line.strip()[:-1]
            if name in STANZAS:
                out.add(name)
    return out


def compose_path(data_dir: str) -> Path:
    """Next to the repo's own compose files when they are there (dev/host run);
    otherwise in the data dir, so the path the UI shows is the real one."""
    here = Path(__file__).resolve().parents[3]
    if (here / "docker-compose.yml").is_file():
        return here / SERVICES_FILE
    return Path(data_dir) / SERVICES_FILE


SERVICES: tuple[dict, ...] = (
    {
        "id": "ollama",
        "kind": "llm",
        "mode": "docker",
        "compose_name": "ollama",
        "label": "Ollama (local language-model server)",
        "port": 11434,
        "verify": "/api/tags",
        "image": "ollama/ollama:latest",
        "card": {"name": "Ollama (installed by the app)",
                 "provider_type": "ollama",
                 "fields": {"endpoint": f"http://{HOST}:11434"}},
    },
    {
        "id": "whisper-asr-webservice",
        "kind": "stt",
        "mode": "docker",
        "compose_name": "whisper",
        "label": "Whisper ASR web service (transcription server)",
        "port": 9003,
        "verify": "/health",
        "image": "onerahmet/openai-whisper-asr-webservice:latest",
        "card": {"name": "Whisper ASR web service (installed by the app)",
                 "provider_type": "openai_compat",
                 "fields": {"endpoint": f"http://{HOST}:9003", "model": "base"}},
    },
    {
        "id": "kokoro-fastapi",
        "kind": "tts",
        "mode": "docker",
        "compose_name": "kokoro",
        "label": "Kokoro-FastAPI (text-to-speech server)",
        "port": 8880,
        "verify": "/health",
        "image": "ghcr.io/remsky/kokoro-fastapi-cpu:latest",
        "card": {"name": "Kokoro-FastAPI (installed by the app)",
                 "provider_type": "kokoro",
                 "fields": {"endpoint": f"http://{HOST}:8880"}},
    },
    {
        "id": "faster-whisper",
        "kind": "stt",
        "mode": "in-box",
        "label": "Faster Whisper (runs inside this box, no server)",
        "card": {"name": "Faster Whisper (this machine)",
                 "provider_type": "faster_whisper",
                 "fields": {"model": "base.en"}},
    },
    {
        "id": "piper-tts",
        "kind": "tts",
        "mode": "in-box",
        "label": "Piper (runs inside this box, no server)",
        "card": {"name": "Piper (this machine)",
                 "provider_type": "piper",
                 "fields": {}},
    },
    {
        "id": "goldfinch",
        "kind": "tts",
        "mode": "in-box",
        "label": "Goldfinch (flockspeech, expressive, inside this box)",
        "card": {"name": "Goldfinch (this machine)",
                 "provider_type": "goldfinch",
                 "fields": {"voice": "goldfinch"}},
    },
    {
        "id": "piper-http-server",
        "kind": "tts",
        "mode": "manual",
        "label": "Piper HTTP server (no upstream image: manual steps)",
    },
    # The local language-model servers ADR-046 adds. All manual on purpose: a
    # one-click start is only offered where a model-less server answers the
    # probe, and every one of these needs a model file the app will not pick.
    {"id": "llama-cpp-server", "kind": "llm", "mode": "manual",
     "label": "llama.cpp llama-server (GGUF; an official image exists but needs a model file)"},
    {"id": "lm-studio", "kind": "llm", "mode": "manual",
     "label": "LM Studio (a desktop app you start yourself)"},
    {"id": "koboldcpp", "kind": "llm", "mode": "manual",
     "label": "KoboldCpp (one binary you start yourself)"},
    {"id": "gpt4all-server", "kind": "llm", "mode": "manual",
     "label": "GPT4All local API server (from the desktop app's setting)"},
    {"id": "vllm-server", "kind": "llm", "mode": "manual",
     "label": "vLLM server (Linux box with an accelerator)"},
    {"id": "localai", "kind": "llm", "mode": "manual",
     "label": "LocalAI (its own image, its own model layout)"},
    {
        "id": "openai-compat-chat",
        "kind": "llm",
        "mode": "manual",
        "label": "OpenAI-compatible chat server (bring your own URL)",
    },
)
SERVICE_BY_ID = {s["id"]: s for s in SERVICES}
WHEEL_OF = {"faster-whisper": "faster_whisper", "piper-tts": "piper_tts",
            "goldfinch": "flockspeech"}


def _wheel_present(pkg: str) -> bool:
    """Same importability check core/discover.py makes its wheel rows from."""
    return importlib.util.find_spec(pkg) is not None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tail(path: Path) -> str:
    """The tool's own last lines, quoted -- not reworded into a claim."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    keep = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    return " | ".join(keep[-TAIL_LINES:])[:700]


async def _run(argv: list[str], cwd: Path, timeout_s: float) -> tuple[int | None, str]:
    """Run argv with no shell; output goes to a file, never a pipe.

    Returns (exit code, or None when the program is not on this machine, log tail).
    """
    fd, name = tempfile.mkstemp(suffix=".log")
    path = Path(name)
    try:
        with path.open("w", encoding="utf-8", errors="replace") as out:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=str(cwd), stdout=out, stderr=asyncio.subprocess.STDOUT)
            except FileNotFoundError:
                return None, f"the {argv[0]!r} command is not on this machine"
            try:
                code = await asyncio.wait_for(proc.wait(), timeout=timeout_s)
            except asyncio.TimeoutError:
                proc.kill()
                code = await proc.wait()
        return code, _tail(path)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


# Where the docker command can come from. shutil.which only walks PATH, and on
# Windows Docker Desktop keeps its command shims in an application-data folder
# that is not always on PATH (it is added at install time and can go missing
# after an update). The plain PATH lookup is tried first; only then are the
# documented Docker Desktop layouts searched, so the app runs the program the
# machine really has -- and the plan card names that exact path.
DOCKER_SEARCH_DIRS: tuple[str, ...] = (
    r"C:\Program Files\Docker\Docker\resources\bin",
    str(Path.home() / "AppData/Local/Programs/DockerDesktop/resources/bin"),
    str(Path.home() / "AppData/Local/Programs/DockerDesktop/bin"),
)


def _docker_cli() -> tuple[str | None, str]:
    """Resolve the docker program, and say where it came from."""
    found = shutil.which("docker")
    if found:
        return found, "on PATH"
    extra = os.pathsep.join(DOCKER_SEARCH_DIRS)
    found = shutil.which("docker", path=extra)
    if found:
        return found, "found in Docker Desktop's own command folder"
    return None, "not on PATH and not in the Docker Desktop folders either"


async def docker_state() -> dict:
    """Is a docker daemon here at all, in the app's own words."""
    cli, where = _docker_cli()
    if cli is None:
        return {"ok": False, "cli": None, "detail": f"the docker command is not on this machine ({where})"}
    code, tail = await _run([cli, "version"], cwd=Path.cwd(), timeout_s=DOCKER_PROBE_S)
    if code is None:
        return {"ok": False, "cli": cli, "detail": tail}
    if code != 0:
        return {"ok": False, "cli": cli, "detail": f"docker said: {tail or 'no output'}"}
    return {"ok": True, "cli": cli,
            "detail": f"docker answered via {cli} ({where}) (tail: {tail})"}


async def _listening(port: int, path: str) -> dict:
    """One honest probe of the route discovery uses for this service."""
    base = f"http://{HOST}:{port}"
    try:
        async with httpx.AsyncClient(timeout=PROBE_S) as client:
            r = await client.get(f"{base}{path}")
        return {"detected": r.status_code == 200,
                "detail": f"{r.status_code} at GET {path} at {base}",
                "base_url": base}
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        return {"detected": False,
                "detail": f"nothing answered at {base}{path}: {exc.__class__.__name__}"}


class ServiceInstaller:
    """One service started, waited for, and wired to a card -- or it says why not."""

    def __init__(self, mgr, state, settings) -> None:
        self._mgr = mgr
        self._state = state
        self._settings = settings

    # -- the card the UI shows before anything runs ------------------------------
    async def plan(self, service_id: str, docker: dict | None = None) -> dict:
        svc = SERVICE_BY_ID.get(service_id)
        if svc is None:
            raise ValueError(f"unknown service id: {service_id}")
        plan = {"id": svc["id"], "kind": svc["kind"], "label": svc["label"],
                "mode": svc["mode"], "commands": [], "writes": [],
                "image": svc.get("image"), "port": svc.get("port"),
                "card": svc.get("card")}
        if svc["mode"] == "docker":
            path = compose_path(self._settings.data_dir)
            docker = docker if docker is not None else await docker_state()
            disk_text = path.read_text(encoding="utf-8", errors="replace") \
                if path.is_file() else ""
            names = _names_in(disk_text)
            if disk_text and disk_text != compose_document(names):
                plan["blocked"] = (
                    f"{path} carries text this app did not write (edited, or a "
                    "service this app does not know) -- nothing was rewritten; "
                    f"start it yourself with: docker compose -f {path.name} "
                    f"up -d {svc['compose_name']}")
            plan["docker"] = docker
            plan["writes"] = [str(path)]
            plan["commands"] = [f"docker compose -f {path.name} up -d "
                                f"{svc['compose_name']}"]
            plan["verify"] = f"GET {svc['verify']} at http://{HOST}:{svc['port']}"
            plan["listening"] = await _listening(svc["port"], svc["verify"])
        elif svc["mode"] == "in-box":
            wheel = WHEEL_OF[svc["id"]]
            here = _wheel_present(wheel)
            plan["in_box"] = {"wheel": wheel, "importable": here,
                              "detail": ("this box imports it already -- nothing to download"
                                         if here else
                                         f"the {wheel} wheel is not importable here yet")}
        return plan

    async def plans(self) -> dict:
        """Every honest option, grouped by category, one docker probe for all."""
        docker = await docker_state()
        out: dict[str, list[dict]] = {"stt": [], "llm": [], "tts": []}
        for svc in SERVICES:
            out[svc["kind"]].append(await self.plan(svc["id"], docker=docker))
        return {"docker": docker, "plans": out,
                "file": str(compose_path(self._settings.data_dir))}

    # -- the run itself ----------------------------------------------------------
    async def run(self, service_id: str, jobs: dict) -> dict:
        svc = SERVICE_BY_ID.get(service_id)
        if svc is None:
            raise ValueError(f"unknown service id: {service_id}")
        job = jobs[service_id]
        steps: list[dict] = []

        def step(name: str, ok: bool, detail: str) -> None:
            steps.append({"step": name, "ok": ok, "detail": detail})
            job["steps"] = steps
            log.info("install %s / %s: %s", service_id, name, detail)

        if svc["mode"] == "manual":
            step("no image to start", False,
                 "no upstream image ships for this one; the Providers page panel "
                 "shows the project's own commands -- nothing here was run")
            job.update(status="manual", detail=steps[-1]["detail"])
            return job

        if svc["mode"] == "in-box":
            wheel = WHEEL_OF[svc["id"]]
            here = _wheel_present(wheel)
            step("this box already runs it", here,
                 f"the {wheel} wheel imports here" if here else
                 f"the {wheel} wheel is not importable here")
            if not here:
                job.update(status="not_available", detail=steps[-1]["detail"])
                return job
            return await self._wire(job, svc, "nothing was downloaded or started", step)

        path = compose_path(self._settings.data_dir)
        want = svc["compose_name"]

        already = await _listening(svc["port"], svc["verify"])
        if already["detected"]:
            step("already answering", True, already["detail"])
            return await self._wire(job, svc, "reused what is already running", step)

        docker = await docker_state()
        step("docker daemon", docker["ok"], docker["detail"])
        if not docker["ok"]:
            job.update(status="no_docker", detail=steps[-1]["detail"])
            return job

        disk_text = path.read_text(encoding="utf-8", errors="replace") \
            if path.is_file() else ""
        names = _names_in(disk_text)
        if disk_text and disk_text != compose_document(names):
            step("compose file", False,
                 f"{path} carries text this app did not write -- nothing rewritten; "
                 f"start it yourself: docker compose -f {path.name} up -d {want}")
            job.update(status="compose_foreign", detail=steps[-1]["detail"])
            return job
        if want in names and path.is_file():
            step("compose file", True,
                 f"{want} is already declared in {path} -- not rewritten")
        else:
            path.write_text(compose_document(names | {want}), encoding="utf-8")
            step("compose file", True, f"wrote {path} (services: {', '.join(sorted(names | {want}))})")

        code, tail = await _run([docker["cli"], "compose", "-f", path.name, "up", "-d", want],
                                cwd=path.parent, timeout_s=START_TIMEOUT_S)
        step("compose start", code == 0,
             f"exit {code}; what docker said: {tail}" if tail else f"exit {code}; no output")
        if code != 0:
            job.update(status="failed", detail=steps[-1]["detail"])
            return job

        waited = 0.0
        probe = await _listening(svc["port"], svc["verify"])
        while not probe["detected"] and waited < LISTEN_TIMEOUT_S:
            await asyncio.sleep(POLL_S)
            waited += POLL_S
            probe = await _listening(svc["port"], svc["verify"])
        step("service answered", probe["detected"], probe["detail"])
        if not probe["detected"]:
            step("gave up waiting", True,
                 f"the container started but nothing answered within {waited:.0f}s; "
                 "nothing here is claimed as installed")
            job.update(status="not_listening", detail=steps[-1]["detail"])
            return job

        return await self._wire(job, svc,
                                f"started {want} on {svc['port']} and waited {waited:.0f}s",
                                step)

    async def _wire(self, job: dict, svc: dict, note: str, step) -> dict:
        """Card created, connection tested, category default set.

        ``step`` is the run's own step recorder, so the card steps show up in the
        same progress list the UI polls as the ones the service steps made.
        """
        mgr = self._mgr
        card = svc["card"]
        step("provider card", True, f"saved card {card['name']!r}")
        doc = ProviderConfigDoc(provider_type=card["provider_type"], **card["fields"])
        cfg = None
        try:
            cfg = await mgr.create(svc["kind"], card["provider_type"], card["name"], doc)
        except ValueError as exc:
            job["steps"][-1]["ok"] = False
            job["steps"][-1]["detail"] = str(exc)
            job.update(status="listening_only", detail=note,
                       card_detail=f"the service works; the card could not be saved: {exc}")
            return job
        await mgr.select(cfg)
        step("set as this category's default", True,
             f"the {svc['kind']} default is now {card['name']!r}")
        inst = await mgr._instance(cfg)
        if inst is None:
            step("connection test", False, "this card cannot be built")
            job.update(status="card_only", detail=steps[-1]["detail"])
            return job
        try:
            found = await inst.test()
            report = {"ok": found.ok, "detail": found.detail, "latency_ms": found.latency_ms}
        except Exception as exc:
            report = {"ok": False,
                      "detail": f"test failed: {exc.__class__.__name__}: "
                                f"{scrub_secrets(str(exc))}",
                      "latency_ms": None}
        await mgr.record_test(cfg, report)
        step("connection test", report["ok"], report["detail"])
        await mgr.resync(self._state)
        job.update(status="installed", detail=note, config_id=cfg.id, last_test=report)
        return job
