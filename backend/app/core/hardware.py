"""What this machine can actually run — detected facts first, advice second (ADR-045).

Why this exists: the maintainer wants the app to look at the box it runs on and say, in
plain words, which model classes fit and which options suit this hardware, so the
configuration offered out of the box works with the machine rather than being
guessed. Two rules keep that honest:

  * DETECTION ONLY FROM WHAT ANSWERS. Every number names the source that produced
    it — the report Windows' own dxdiag writes, /proc/meminfo, an NVIDIA query. A
    number nothing produced is reported as unknown; it is never guessed and never
    shown as zero.
  * ADVICE IS ARITHMETIC ON THOSE NUMBERS, LABELLED AN ESTIMATE. Weight sizes come
    from the quantisation bits a GGUF block carries (Q4_K_M ~4.8 bits per weight,
    Q8_0 ~8.5, fp16 16); llama.cpp's own server docs say a context cache sits on
    top of the weights and that llama-server sizes it with --fit (default on).
    Nothing in this module times anything, so no speed is ever claimed here.

External probes respect the sandbox boundary core/installs.py already keeps: a
program's output goes to a FILE, never through a captured pipe.
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import platform
import re
import shutil
import tempfile
from datetime import datetime, timezone

log = logging.getLogger("locfinch.hardware")

# Probe time-boxes are module constants, like core/discover.py's scan surface: the
# hardware surface is deliberately not a settings knob, so the config/docs drift
# guards stay untouched.
PROBE_TIMEOUT_S = 25.0        # dxdiag writes its report and exits; keep the box out
GPU_QUERY_TIMEOUT_S = 10.0    # nvidia-smi answers in well under a second

# Bytes a quantised weight costs, per parameter. Derived from the GGUF block sizes
# llama.cpp documents (Q4_K_M 4.85 bpw, Q8_0 8.5 bpw, F16 16 bpw); rounded up, and
# every answer that uses them is labelled an estimate.
WEIGHT_BYTES_PER_PARAM = {"q4_k_m": 0.6, "q8_0": 1.1, "fp16": 2.0}

# Model classes named by parameter count only: no vendor claim, no assertion that
# a given box ships them.
MODEL_CLASSES = (
    {"id": "tiny", "label": "1-2 B parameters", "params_b": 1.5},
    {"id": "small", "label": "3-4 B parameters", "params_b": 4.0},
    {"id": "mid", "label": "7-9 B parameters", "params_b": 9.0},
    {"id": "large", "label": "12-14 B parameters", "params_b": 14.0},
    {"id": "big", "label": "27-32 B parameters", "params_b": 32.0},
)

# Headroom the runtime needs beyond the weights: the process itself plus the KV and
# prompt caches. Deliberately generous, and said so in the answer.
OVERHEAD_GB = 3.0

_MB_RE = re.compile(r"(\d[\d\s,]*)\s*MB", re.IGNORECASE)


def _parse_mb(text: str) -> float | None:
    """'65536MB RAM' / '24536 MB' -> gigabytes; None when there is no number."""
    m = _MB_RE.search(text)
    if not m:
        return None
    digits = m.group(1).replace(" ", "").replace(",", "")
    return float(digits) / 1024.0 if digits else None


def _meminfo_gb() -> float | None:
    """Linux: the 'Mem:' line of /proc/meminfo, kB -> GB. None on other systems."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"Mem:\s+(\d+)\s+kB", line)
                if m:
                    return int(m.group(1)) / 1024.0 / 1024.0
    except OSError:
        return None
    return None


async def _dxdiag_report() -> dict:
    """Run Windows' DirectX report writer into a file and read the lines back.

    dxdiag is the diagnostic that ships with Windows; /t writes the report to the
    file named on the command line and exits. The output goes to that FILE, not
    through a captured pipe.
    """
    out: dict = {}
    if os.name != "nt":
        return out
    exe = r"C:\Windows\System32\dxdiag.exe"
    if not os.path.exists(exe):
        return {"unavailable": "this Windows build has no dxdiag.exe"}
    fd, target = tempfile.mkstemp(prefix="locfinch-hw-", suffix=".txt")
    os.close(fd)
    code = await _dxdiag_run(exe, target)
    text = ""
    try:
        with open(target, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        pass
    finally:
        try:
            os.remove(target)
        except OSError:
            pass
    if code == -1:
        return {"unavailable": "dxdiag timed out past "
                f"{PROBE_TIMEOUT_S:.0f} s; its report was not read"}
    if not text:
        return {"unavailable": f"dxdiag exited {code} and wrote no report"}
    for line in text.splitlines():
        low = line.strip().lower()
        if low.startswith("memory:") and "ram" in low:
            out["system_memory_gb"] = _parse_mb(line)
        elif low.startswith("available os memory"):
            out["available_os_memory_gb"] = _parse_mb(line)
        elif low.startswith("processor:"):
            out["cpu_label"] = line.split(":", 1)[1].strip()
        elif low.startswith("card name:"):
            out.setdefault("gpu_names", []).append(line.split(":", 1)[1].strip())
        elif low.startswith("dedicated memory:"):
            gb = _parse_mb(line)
            if gb:
                # several devices can be listed; the biggest dedicated pool is the
                # one a model could load layers onto.
                out["gpu_dedicated_gb"] = max(gb, out.get("gpu_dedicated_gb", 0.0))
    return out


async def _dxdiag_run(exe: str, target: str) -> int:
    """Subprocess with the report going to a FILE (no captured pipe)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, "/t", target,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    except (FileNotFoundError, PermissionError, OSError):
        return -1
    try:
        await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT_S)
    except asyncio.TimeoutError:
        proc.kill()
        return -1
    return proc.returncode


async def _nvidia() -> dict:
    """NVIDIA accelerator numbers, when nvidia-smi is on this machine."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    with tempfile.TemporaryFile() as fh:
        code = await asyncio.wait_for(_nvidia_run(exe, fh), GPU_QUERY_TIMEOUT_S)
        raw = fh.read().decode("utf-8", "replace")
    if code != 0 or not raw.strip():
        return {"unavailable": "nvidia-smi did not answer"}
    names, sizes = [], []
    for line in raw.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1].isdigit():
            names.append(parts[0])
            sizes.append(int(parts[1]) / 1024.0)
    if not names:
        return {"unavailable": "nvidia-smi answered without a usable row"}
    return {"gpu_names": names, "gpu_dedicated_gb": max(sizes)}


async def _nvidia_run(exe: str, fh) -> int:
    proc = await asyncio.create_subprocess_exec(
        exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits",
        stdout=fh, stderr=asyncio.subprocess.DEVNULL)
    await proc.wait()
    return proc.returncode


def _wheels() -> dict[str, bool]:
    """Which in-process engines this Python environment can already run."""
    return {module: importlib.util.find_spec(module) is not None
            for module in ("faster_whisper", "piper_tts", "flockspeech")}


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
async def _facts() -> dict:
    """Raw detected facts, each naming the source it came from (or absent)."""
    facts: dict = {"detected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   # one string straight from the interpreter: os, machine, python
                   "platform": f"{platform.platform()} / python {platform.python_version()}",
                   "logical_cpus": os.cpu_count(),
                   "unknown": []}
    label = platform.processor()
    if label and label != "None":
        facts["cpu_label"] = label
        facts["cpu_label_source"] = "the interpreter's own processor name"
    report = await _dxdiag_report()
    if report.get("unavailable"):
        facts["unknown"].append(report["unavailable"])
    if report.get("cpu_label"):
        facts["cpu_label"] = report["cpu_label"]
        facts["cpu_label_source"] = "the Windows DirectX report"
    mem = src = None
    if report.get("available_os_memory_gb"):
        mem, src = report["available_os_memory_gb"], "the Windows DirectX report"
    elif report.get("system_memory_gb"):
        mem, src = report["system_memory_gb"], "the Windows DirectX report"
    else:
        linux = _meminfo_gb()
        if linux:
            mem, src = linux, "/proc/meminfo"
    if mem:
        facts["memory_gb"] = round(mem, 1)
        facts["memory_source"] = src
        if report.get("system_memory_gb") and report["system_memory_gb"] > mem:
            facts["memory_total_gb"] = round(report["system_memory_gb"], 1)
    gpu = {k: v for k, v in report.items() if k.startswith("gpu_")}
    if gpu:
        gpu["gpu_source"] = "the Windows DirectX report"
    else:
        nv = await _nvidia()
        if nv.get("unavailable"):
            facts["gpu_query_note"] = nv["unavailable"]
        gpu = {k: v for k, v in nv.items() if k != "unavailable"}
        if gpu:
            gpu["gpu_source"] = "nvidia-smi"
    facts.update(gpu)
    if not gpu:
        facts["unknown"].append(
            "no accelerator number answered here; a card these queries cannot see "
            "(an AMD GPU on a machine without the DirectX report, for example) still "
            "leaves the CPU and memory numbers valid")
    facts["wheels"] = _wheels()
    return facts


# ---------------------------------------------------------------------------
# Advice: arithmetic on the facts, never a measured speed
# ---------------------------------------------------------------------------
def _headroom(facts: dict) -> dict:
    """How much a model may weigh here, and what the accelerator can hold."""
    mem = facts.get("memory_gb")
    gpu_gb = facts.get("gpu_dedicated_gb")
    out: dict = {"cpu_only": gpu_gb is None}
    if mem:
        out["in_ram_gb"] = round(mem - OVERHEAD_GB, 1)
    if gpu_gb:
        out["on_accelerator_gb"] = round(gpu_gb - 1.0, 1)
    return out


def _fit_rows(facts: dict) -> list[dict]:
    """Per model class: does a Q4_K_M copy fit in RAM / on the accelerator?"""
    room = _headroom(facts)
    rows = []
    if room["cpu_only"]:
        budget = room.get("in_ram_gb")
        where = "in RAM"
    else:
        ram, gpu = room.get("in_ram_gb"), room.get("on_accelerator_gb")
        budget = max(v for v in (ram, gpu) if v)
        where = (f"in RAM ({ram:.0f} GB free) or across the accelerator's "
                 f"{gpu:.0f} GB of dedicated graphics memory"
                 if ram and gpu else "in RAM")
    for cls in MODEL_CLASSES:
        weights = cls["params_b"] * WEIGHT_BYTES_PER_PARAM["q4_k_m"]
        row = {"id": cls["id"], "label": cls["label"],
               "weights_gb_q4_k_m": round(weights, 1),
               "headroom_gb": round(budget, 1) if budget else None}
        if budget is None:
            row.update({"verdict": "unknown",
                        "why": "no memory number answered here, so nothing can be sized"})
        elif weights + 1.0 <= budget:
            row.update({"verdict": "fits",
                        "why": f"its Q4_K_M copy weighs about {weights:.1f} GB and this "
                               f"machine has about {budget:.1f} GB of headroom ({where})"})
        elif weights <= budget:
            row.update({"verdict": "tight",
                        "why": f"the weights alone are about {weights:.1f} GB of the "
                               f"{budget:.1f} GB available; the context cache may not fit"})
        else:
            row.update({"verdict": "will not fit",
                        "why": f"a Q4_K_M copy is about {weights:.1f} GB against about "
                               f"{budget:.1f} GB of headroom"})
        rows.append(row)
    return rows


def _advice(facts: dict) -> list[str]:
    """Plain-language lines the UI can print as they are."""
    room = _headroom(facts)
    lines = []
    fits = [r for r in _fit_rows(facts) if r["verdict"] == "fits"]
    if fits:
        best = fits[-1]
        lines.append(
            f"biggest model class that fits with room to spare here: {best['label']} at a "
            f"Q4_K_M quantisation, about {best['weights_gb_q4_k_m']} GB of weights")
    if room["cpu_only"]:
        lines.append("no accelerator number answered, so choose an option whose CPU path "
                     "you can live with: a GGUF server (llama.cpp, KoboldCpp) or Ollama "
                     "all run on the CPU alone")
    else:
        lines.append(
            f"an accelerator answered with about {facts['gpu_dedicated_gb']:.0f} GB of "
            f"dedicated graphics memory, which is where a GGUF server keeps its layers")
    if facts.get("logical_cpus"):
        lines.append(f"{facts['logical_cpus']} logical CPUs here; llama.cpp's own default "
                     "picks the thread count, so leave --threads unset unless you want to "
                     "cap it")
    if facts["wheels"].get("faster_whisper"):
        lines.append("Whisper already runs inside this box (faster-whisper), so speech "
                     "recognition needs no server; the compute type to pick is float16 "
                     "when the model sits on the accelerator and int8 when it runs on the "
                     "CPU alone")
    if facts["wheels"].get("flockspeech"):
        lines.append("the Goldfinch voice is importable here too, so a spoken turn "
                     "needs no extra server either")
    if facts["wheels"].get("piper_tts"):
        lines.append("Piper is importable here as well - the CPU-only fallback voice")
    return lines


async def report() -> dict:
    """Everything the hardware surface returns: facts, sizing math, advice, unknowns."""
    facts = await _facts()
    return {"hardware": facts,
            "sizing": {"bytes_per_param": WEIGHT_BYTES_PER_PARAM,
                       "overhead_gb": OVERHEAD_GB,
                       "estimate": True,
                       "why_estimate": "weight sizes come from the quantisation bits per "
                                       "parameter; the runtime's context cache sits on top "
                                       "and llama-server sizes it itself with --fit"},
            "fits": _fit_rows(facts),
            "advice": _advice(facts),
            "not_measured": ["throughput and latency: nothing here times anything; "
                             "figures quoted in the documentation were measured on the "
                             "maintainer's machine, and the measurement notes are not "
                             "part of this repository"]}
