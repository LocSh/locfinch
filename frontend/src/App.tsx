import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { SessionProvider, useSession } from './lib/session'
import VoicePage from './pages/VoicePage'
import SetupPage from './pages/SetupPage'
import HomePage from './pages/HomePage'
import InspectorPage from './pages/InspectorPage'
import PersonalityPage from './pages/PersonalityPage'
import TroublesPage from './pages/TroublesPage'
import BackupPage from './pages/BackupPage'
import AccessPage from './pages/AccessPage'
import ConversationsPage from './pages/ConversationsPage'
import ProfilesPage from './pages/ProfilesPage'
import ProvidersPage from './pages/ProvidersPage'
import AudioPage from './pages/AudioPage'
import IntegrationsPage from './pages/IntegrationsPage'
import DiagnosticsPage from './pages/DiagnosticsPage'
import LogsPage from './pages/LogsPage'
import GeneralSettingsPage from './pages/GeneralSettingsPage'
import SpeechPage from './pages/SpeechPage'
import LabPage from './pages/LabPage'

// Navigation reads as plain words for the person using the app, not as the
// internal page names. The five clusters are what a reader expects to find:
// how to begin, what to do once it works, how to wire it up, the knobs for
// people who want control, and help. Each entry points at the same route as
// before, so a bookmark from an older build still lands somewhere.
const GROUPS = [
  {
    title: 'Start',
    items: [
      { to: '/', label: 'Start here' },
      { to: '/overview', label: 'Where things stand' },
    ],
  },
  {
    title: 'Use it',
    items: [
      { to: '/voice', label: 'Talk to the assistant' },
      { to: '/conversations', label: 'Conversations & recordings' },
      { to: '/inspector', label: 'How a conversation went' },
      { to: '/assistants', label: 'Choose an assistant' },
    ],
  },
  {
    title: 'Set it up',
    items: [
      { to: '/providers', label: 'The AI services it calls' },
      { to: '/audio', label: 'Microphone & speakers' },
      { to: '/speech', label: 'Voice & expressiveness' },
      { to: '/integrations', label: 'Home & devices' },
    ],
  },
  {
    title: 'Expert controls',
    items: [
      { to: '/lab', label: 'Try a voice' },
      { to: '/personality', label: 'How it answers' },
      { to: '/backup', label: 'Saved examples' },
      { to: '/diagnostics', label: 'Is it working?' },
      { to: '/logs', label: 'What happened, in order' },
      { to: '/settings', label: 'General settings' },
    ],
  },
  {
    title: 'Help',
    items: [
      { to: '/troubles', label: 'When something goes wrong' },
      { to: '/access', label: 'Accessibility' },
    ],
  },
]

// The page you are on is the only loud thing in the menu: a filled accent
// pill. Everything else is quiet text that lifts on hover or keyboard focus.
function navClass({ isActive }: { isActive: boolean }): string {
  return isActive ? 'vf-nav-active' : 'vf-nav-item'
}

function Shell() {
  const { status, sessionId, audioElRef } = useSession()
  return (
    <div className="min-h-screen bg-[var(--vf-bg)] text-[var(--vf-ink)]">
      {/* WCAG 2.4.1 bypass blocks. The menu is eighteen links long, so every
          page currently asks a keyboard user to walk the whole menu before it
          answers anything. The first thing in the document is now a link that is
          off-screen until it takes focus, and it moves focus to the main region.
          (ADR-089) */}
      <a className="vf-skip" href="#main">Skip to the page content</a>
      <header className="px-4 pb-4 mb-2 border-b border-[var(--vf-line)] space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <img src="/brand/mark-96.png" alt="the LocFinch mark: a finch at a microphone" className="vf-brand" />
            <span className="text-lg font-semibold tracking-[-0.01em] text-[var(--vf-ink)]">LocFinch</span>
            <span className="text-xs text-[var(--vf-ink-dim)]">talk to an AI, hands-free</span>
          </div>
          {status === 'connected' && sessionId
            ? (
              <div role="status" aria-live="polite" className="flex items-center gap-2">
                <span className="vf-chip-ok">session live</span>
                <span className="text-xs font-mono text-[var(--vf-ink-dim)]">{sessionId}</span>
              </div>
            )
            : (
              <span role="status" aria-live="polite" className="text-xs text-[var(--vf-ink-dim)]">
                no session open — the Talk page starts one
              </span>
            )}
        </div>
        <nav className="vf-nav">
          {GROUPS.map((g) => (
            <div key={g.title} className="vf-nav-group">
              <span className="vf-nav-title">{g.title}</span>
              <div className="vf-nav-items">
                {g.items.map((n) => (
                  <NavLink key={n.to} to={n.to} className={navClass}>
                    {n.label}
                  </NavLink>
                ))}
              </div>
            </div>
          ))}
        </nav>
      </header>
      {/* downlink audio element lives at app level so replies keep playing on any page */}
      <audio ref={audioElRef} autoPlay className="hidden" />
      <main id="main" tabIndex={-1} className="flex-1 px-4 py-2">
        <Routes>
          {/* the page a first-time visitor opens is the set-up wizard itself */}
          <Route path="/" element={<SetupPage />} />
          <Route path="/setup" element={<Navigate to="/" replace />} />
          <Route path="/overview" element={<HomePage />} />
          <Route path="/voice" element={<VoicePage />} />
          <Route path="/inspector" element={<InspectorPage />} />
          <Route path="/personality" element={<PersonalityPage />} />
          <Route path="/troubles" element={<TroublesPage />} />
          <Route path="/backup" element={<BackupPage />} />
          <Route path="/access" element={<AccessPage />} />
          <Route path="/conversations" element={<ConversationsPage />} />
          <Route path="/assistants" element={<ProfilesPage />} />
          <Route path="/providers" element={<ProvidersPage />} />
          <Route path="/profiles" element={<ProfilesPage />} />
          <Route path="/audio" element={<AudioPage />} />
          <Route path="/integrations" element={<IntegrationsPage />} />
          <Route path="/home-assistant" element={<Navigate to="/integrations" replace />} />
          <Route path="/avatar" element={<Navigate to="/integrations" replace />} />
          <Route path="/diagnostics" element={<DiagnosticsPage />} />
          <Route path="/logs" element={<LogsPage />} />
          <Route path="/settings" element={<GeneralSettingsPage />} />
          <Route path="/speech" element={<SpeechPage />} />
          <Route path="/lab" element={<LabPage />} />
        </Routes>
      </main>
    </div>
  )
}

function App() {
  return (
    <SessionProvider>
      <Shell />
    </SessionProvider>
  )
}

export default App
