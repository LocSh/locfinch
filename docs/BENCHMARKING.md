# Benchmarking LocFinch honestly

A benchmark number is only worth writing down if, six months later, you can say
**what the machine was doing while it was measured**. That matters most for
language models: the card is shared, and if another model is loaded on it — an
assistant's own runtime, a game, a second inference server — the tokens/second
you recorded measured the fight for the card, not the model.

LocFinch ships a bench harness that carries that evidence with every run:

```
backend/tools/llm_bench.py    the measurement + the memory witness
backend/tools/gpuwatch.py     asks the card who is holding it, and remembers
```

Both are part of the development tooling; the numbers they produce are yours
either way, and nothing in the running app depends on them.

## The one-minute procedure

```powershell
# 1. free the card: unload anything that is not the model you are measuring.
#    In the app: the model-memory panel's Unload button. From a shell:
ollama stop <some-other-model>

# 2. measure, and let the tool refuse if the card is not actually clear
cd backend
.venv/Scripts/python.exe tools/llm_bench.py qwen3.5:latest --require-idle --reps 3

# 3. later, read the ledger
.venv/Scripts/python.exe tools/llm_bench.py --list
.venv/Scripts/python.exe tools/llm_bench.py --note lb-12ab34cd "unloaded the assistant model first"
```

`--require-idle` is the point of the whole tool: it checks the card **before
spending a single token**, and if a process outside the benchmark holds more
than `--max-foreign-mb` (100 MiB by default) it refuses and names the process
instead of producing a contaminated number. You do not have to remember what
you unloaded; the tool makes you prove it.

## What a run records

One JSON line per run in `data/bench/llm-bench-history.jsonl` (the same data
volume the app mounts, so the ledger survives container rebuilds):

- **identity**: timestamp, OS, Python, Ollama version, model as Ollama reports
  it (family, quantisation, parameter size) from `/api/show`;
- **the measurement**: cold first contact (model load included) kept separate
  from the warm samples; TTFT measured here; `gen_tokens_per_s` from **Ollama's
  own** `eval_count`/`eval_duration`, plus an end-to-end figure that includes
  prefill; prompt, options and `num_predict` fixed so runs are comparable;
- **the witness**: the card state at the start and end (`nvidia-smi
  --query-gpu`), every VRAM-holding process at both ends (`--query-compute-apps`),
  and which models Ollama reported resident (`/api/ps`);
- **a verdict**, so a later reader does not have to re-derive one:

  | flag | meaning |
  | --- | --- |
  | *(none)* | no process outside the benchmark held VRAM — a clean card |
  | `vram_occupied` | a named process did hold VRAM; the number measures contention |
  | `suspect_unnamed_holder` | something held VRAM whose name `nvidia-smi` could not read (common for other containers) — do **not** read the run as uncontended |
  | `vram_grew_mid_run` | card memory rose during the run: something arrived halfway |
  | `no_vram_evidence` | no `nvidia-smi` answered here, so the run asserts nothing about the card |

The last row is deliberate: on a machine whose card the tool cannot see, the
record says so loudly rather than leaving the field blank, and a blank field
must never be mistaken for "verified clean".

## When the card you want is not where you are

`nvidia-smi` is not always on `PATH` (a driver package, a container image). Point
the witness at a specific binary:

```
.venv/Scripts/python.exe tools/llm_bench.py <model> --smi "C:\path\to\nvidia-smi.exe"
```

Run the harness **where the card is visible**. If the model server lives elsewhere,
point the harness at it with `--base-url` and run the tool on the machine that
owns the GPU. A witness that cannot see the card is honest about it, but it is
a witness with its eyes shut.

Anything you expect to see on the card besides Ollama goes in the allow-list so
it is not mistaken for an intruder: `--allow ollama,whisper-server`.

## TTS numbers

Speech engines have their own harness, `tools/tts_bench.py` (first-audio time,
real-time factor, chunk shape, cold start, concurrency), and its measured
results are the only source for `docs/TTS_BENCHMARKS.md`. Speech on this
project runs on CPU or on a LAN server, so its witness problem is smaller —
but the same rule applies: a document only ever quotes numbers a harness
actually printed.
