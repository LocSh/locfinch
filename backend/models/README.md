# models/

## silero_vad.onnx
- Source: official `silero-vad` 6.3 Python wheel (`silero_vad/data/silero_vad.onnx`), MIT license (upstream: https://github.com/snakers4/silero-vad)
- Pulled: 2026-12-09 (pip download silero-vad==6.3 --no-deps)
- SHA256: F6F4407B41E05E277E7F5CFD9B9AE957B1DFE763C6076A934734C0B448E09B31 (2,204,103 bytes)
- Usage: CPU voice-activity detection in app/core/vad.py (16 kHz input; v6 model — expects
  64-sample context prepended to each 512-sample window, plus [2,1,128] float state).
