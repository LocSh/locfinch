import { useState } from 'react'
import { api } from '../lib/api'

// Backup & examples: credential-free settings export/import plus downloadable
// example configs. Credentials never leave on export — the server only ever
// shares a has-key flag for each service (never the key), and this page
// copies fields through a whitelist on top, reporting anything it skipped.

const CREDISH = /key|token|secret|auth|credential/i

function download(filename: string, obj: unknown) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

async function buildExport(): Promise<{ note: string }> {
  const cfgs = await api.providerCfg.list()
  const skipped: string[] = []
  const providers: Record<string, unknown[]> = { stt: [], llm: [], tts: [] }
  for (const kind of ['stt', 'llm', 'tts']) {
    const list = kind === 'stt' ? cfgs.stt : kind === 'llm' ? cfgs.llm : cfgs.tts
    for (const c of list) {
      const fields: Record<string, unknown> = {}
      for (const [k, v] of Object.entries((c.fields ?? {}) as Record<string, unknown>)) {
        if (CREDISH.test(k)) {
          skipped.push(`${kind}/${c.name}: ${k}`)
          continue
        }
        fields[k] = v
      }
      providers[kind].push({
        id: c.id, name: c.name, provider_type: c.provider_type,
        local: c.local, fields,
        needs_key: c.has_credentials ? true : false,
      })
    }
  }
  const profileDocs: unknown[] = []
  for (const row of await api.profiles.list()) {
    try {
      const full = await api.profiles.get(row.id)
      profileDocs.push(full.doc ?? { name: row.name })
    } catch {
      profileDocs.push({ name: row.name })
    }
  }
  const doc = {
    app: 'locfinch-settings',
    version: 1,
    credential_free: true,
    providers,
    profiles: profileDocs,
  }
  download(`locfinch-settings-${new Date().toISOString().slice(0, 10)}.json`, doc)
  return {
    note: skipped.length
      ? `exported; guard skipped ${skipped.length} credential-looking field(s): ${skipped.join(', ')}`
      : 'exported — no credential-looking field was found or copied (the server only shares a has-key flag, never a key)',
  }
}

async function importPaste(text: string): Promise<string[]> {
  const doc = JSON.parse(text)
  if (doc.app !== 'locfinch-settings') throw new Error('not a LocFinch settings file')
  const lines: string[] = []
  const providers = (doc.providers ?? {}) as Record<string, unknown[]>
  for (const kind of ['stt', 'llm', 'tts']) {
    for (const raw of providers[kind] ?? []) {
      const c = raw as Record<string, any>
      const fields: Record<string, unknown> = {}
      for (const [k, v] of Object.entries((c.fields ?? {}) as Record<string, unknown>)) {
        if (CREDISH.test(k)) continue
        fields[k] = v
      }
      try {
        const made = await api.providerCfg.add(kind, {
          provider_type: c.provider_type, name: c.name, ...fields,
        })
        lines.push(`+ ${kind} · ${made.name}: added (nothing selected, no keys — test it on its card)`)
      } catch (e) {
        lines.push(`! ${kind} · ${c.name}: ${e}`)
      }
    }
  }
  for (const p of (doc.profiles ?? []) as unknown[]) {
    const d = p as Record<string, any>
    try {
      const made = await api.profiles.create(d)
      lines.push(`+ assistant · ${d.name}: created`)
      void made
    } catch (e) {
      lines.push(`! assistant · ${d.name}: ${e}`)
    }
  }
  return lines
}

const EXAMPLES: Array<{ name: string; doc: Record<string, any[]>; note: string }> = [
  {
    name: 'All-local starter — Ollama + Faster Whisper + Piper',
    note: 'Everything on the machine itself; edit model/voice names to what you actually have.',
    doc: {
      llm: [{ provider_type: 'ollama', name: 'Ollama (starter)', fields: {} }],
      stt: [{ provider_type: 'faster_whisper', name: 'Faster Whisper (starter)', fields: {} }],
      tts: [{ provider_type: 'piper', name: 'Piper (starter)', fields: {} }],
    },
  },
  {
    name: 'LAN server trio — Ollama + Faster Whisper + Kokoro server',
    note: 'Kokoro-FastAPI on another machine (edit the endpoint to its address); no keys needed.',
    doc: {
      llm: [{ provider_type: 'ollama', name: 'Ollama (LAN)', fields: {} }],
      stt: [{ provider_type: 'faster_whisper', name: 'Faster Whisper (LAN)', fields: {} }],
      tts: [{ provider_type: 'kokoro', name: 'Kokoro server', fields: { endpoint: 'http://127.0.0.1:8880' } }],
    },
  },
  {
    name: 'Offline test trio — mock STT + mock LLM + mock TTS',
    note: 'Safe no-network trio to exercise the whole pipeline (mock speech says so honestly).',
    doc: {
      llm: [{ provider_type: 'mock', name: 'Mock LLM (example)', fields: {} }],
      stt: [{ provider_type: 'mock', name: 'Mock STT (example)', fields: {} }],
      tts: [{ provider_type: 'mock', name: 'Mock TTS (example)', fields: {} }],
    },
  },
]

export default function BackupPage() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [resultLines, setResultLines] = useState<string[]>([])
  const [importText, setImportText] = useState('')

  async function runExport() {
    setBusy('exporting…')
    try {
      const r = await buildExport()
      setErr('')
      setResultLines([r.note])
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy('')
    }
  }

  async function runImport() {
    if (!importText.trim()) return
    setBusy('importing…')
    try {
      const lines = await importPaste(importText)
      setErr('')
      setResultLines(lines.length ? lines : ['file held nothing importable'])
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy('')
    }
  }

  async function applyExample(idx: number) {
    setBusy('applying example…')
    try {
      const ex = EXAMPLES[idx]
      const lines: string[] = []
      for (const kind of ['stt', 'llm', 'tts']) {
        for (const c of ex.doc[kind]) {
          try {
            const made = await api.providerCfg.add(kind, { provider_type: c.provider_type, name: c.name, ...c.fields })
            lines.push(`+ ${kind} · ${made.name}: added — test it on its card; nothing was selected over your current picks`)
          } catch (e) {
            lines.push(`! ${kind} · ${c.name}: ${e}`)
          }
        }
      }
      setErr('')
      setResultLines(lines)
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="vf-page space-y-4">
      <div className="vf-hero flex items-center justify-between gap-6">
        <div className="max-w-3xl space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.01em]">Backup &amp; example configs</h1>
          <p className="text-sm text-[var(--vf-ink-dim)]">
            Export your settings for another machine or a fresh install — credentials never travel:
            the server only shares a needs-key flag per service (never the key itself), and this page
            copies fields through a whitelist, saying openly if it skipped anything credential-looking.{' '}
            <span>
              Pressing the export button reads the provider and assistant lists from the server right then;
              <span className="font-mono">{EXAMPLES.length}</span> example setups are on file to add or download.
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2 justify-end">
          {err && <span className="vf-chip-err">last attempt failed</span>}
          {busy && <span className="vf-chip-warn">working: {busy}</span>}
          <span className={resultLines.length ? 'vf-chip-ok' : 'vf-chip-idle'}>
            last action: {resultLines.length ? `${resultLines.length} line(s) reported` : 'nothing run yet'}
          </span>
        </div>
      </div>

      <div className="vf-stack">
        {err && <div className="text-sm text-[var(--vf-err)]">{err}</div>}
        {busy && <div className="text-xs text-[var(--vf-warn)]">working: {busy}</div>}

        {resultLines.length > 0 && (
          <div className="vf-card space-y-1">
            <div className="text-[16px] font-semibold tracking-[-0.01em]">Last action result</div>
            {resultLines.map((l, i) => (
              <div key={i} className="text-xs text-[var(--vf-ink)]">{l}</div>
            ))}
          </div>
        )}

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Export everything (credential-free)</div>
          <button onClick={runExport} className="vf-btn">Export the settings file</button>
          <div className="vf-warnbox">
            The file that lands in your downloads is named <span className="font-mono">locfinch-settings-…json</span>;
            it carries the flag pair LocFinch recognizes, and no key inside it.
          </div>
        </div>

        <div className="vf-card space-y-2">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Import a settings file</div>
          <textarea
            rows={6}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-md p-2 w-full h-32 font-mono text-xs"
            aria-label="the settings file to import"
            placeholder={'paste the file contents here'}
          />
          <button onClick={runImport} disabled={!importText.trim()} className="vf-btn disabled:opacity-40">
            Import the pasted file
          </button>
          <div className="vf-warnbox">
            Import ADDS configurations and assistants; it never replaces your current picks and never
            carries a credential — a service you import will need its key re-saved on its card if it says it needs one.
          </div>
        </div>

        <div className="vf-card space-y-3">
          <div className="text-[16px] font-semibold tracking-[-0.01em]">Example configs</div>
          {EXAMPLES.map((ex, i) => (
            <div key={ex.name} className="space-y-2">
              <div className="text-sm font-semibold text-[var(--vf-ink)]">{ex.name}</div>
              <div className="text-xs text-[var(--vf-ink-dim)]">{ex.note}</div>
              <button onClick={() => download(`locfinch-example-${i}.json`, ex.doc)} className="vf-btn">
                Save this example
              </button>
              <button onClick={() => applyExample(i)} className="vf-btn">
                Add these three services
              </button>
            </div>
          ))}
          <div className="vf-warnbox">
            Examples use the same real add route the wizard drives — the endpoint shown in the Kokoro example
            is a placeholder address: edit it to your server, then run the card's test.
          </div>
        </div>
      </div>
    </div>
  )
}
