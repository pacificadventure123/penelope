import {
  ArrowLeft,
  ArrowRight,
  Cpu,
  Globe,
  GlobeLock,
  Home,
  Mail,
  RefreshCw,
  Sparkles,
  Trash,
} from 'lucide-react'
import type { SystemStatus } from '../types'

interface TopBarProps {
  status: SystemStatus | null
  routeMode: string
  canGoBack: boolean
  canGoForward: boolean
  isHome: boolean
  onBack: () => void
  onForward: () => void
  onHome: () => void
  onRouteModeChange: (mode: string) => void
  onToggleWeb: (enabled: boolean) => void
  onFreeVram: () => void
  onRefreshStatus: () => void
  onOpenGoogleSettings: () => void
  busyVram: boolean
}

export function TopBar({
  status,
  routeMode,
  canGoBack,
  canGoForward,
  isHome,
  onBack,
  onForward,
  onHome,
  onRouteModeChange,
  onToggleWeb,
  onFreeVram,
  onRefreshStatus,
  onOpenGoogleSettings,
  busyVram,
}: TopBarProps) {
  const llms = (status?.lmstudio.installed_models || []).filter((m) => m.type === 'llm')
  const loadedLLMs = (status?.lmstudio.loaded_models || []).filter((m) => m.type !== 'embedding')
  const vramUsed = status?.lmstudio.estimated_vram_gb ?? 0
  const vramBudget = status?.lmstudio.vram_budget_gb ?? 16
  const vramPct = Math.min(100, Math.round((vramUsed / vramBudget) * 100))
  const webOn = Boolean(status?.web_access_enabled)

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-white/8 bg-[#0e111b]/95 px-4 backdrop-blur">
      {/* Left: Global Back / Forward / Home + Model Router */}
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-0.5 rounded-xl border border-white/10 bg-[#141826] p-0.5">
          <button
            disabled={!canGoBack}
            onClick={onBack}
            title="Go Back"
            className="rounded-lg p-1.5 text-slate-200 transition hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button
            disabled={!canGoForward}
            onClick={onForward}
            title="Go Forward"
            className="rounded-lg p-1.5 text-slate-200 transition hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={onHome}
            title="Home Dashboard"
            className={`flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium transition ${
              isHome
                ? 'bg-indigo-500/25 text-indigo-200'
                : 'text-slate-300 hover:bg-white/10 hover:text-white'
            }`}
          >
            <Home className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Home</span>
          </button>
        </div>

        <span className="hidden h-5 w-px bg-white/10 sm:inline-block" />

        <div className="hidden items-center gap-1.5 text-xs font-medium text-slate-400 md:flex">
          <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
          <span>Model</span>
        </div>
        <select
          value={routeMode}
          onChange={(e) => onRouteModeChange(e.target.value)}
          className="max-w-[205px] shrink-0 truncate rounded-lg border border-white/10 bg-[#151929] px-2.5 py-1.5 text-xs font-medium text-slate-100 outline-none focus:border-indigo-400/50"
        >
          <option value="auto">Auto (Smart Local Switch)</option>
          <option value="fast">Fast · Qwen 3.5 9B</option>
          <option value="smart">Deep Think · GPT-OSS 20B</option>
          <option value="vision">Vision · Gemma 4 12B</option>
          {llms.length > 0 && <option disabled>──────────</option>}
          {llms.map((m) => (
            <option key={m.model_key} value={m.model_key}>
              {m.display_name} ({m.size_gb} GB{m.vision ? ' · Vision' : ''})
            </option>
          ))}
        </select>

        {loadedLLMs.length > 0 && (
          <span className="hidden shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-indigo-500/12 px-2.5 py-1 text-[11px] text-indigo-300 ring-1 ring-indigo-400/20 2xl:inline-flex">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            Loaded: {loadedLLMs[0].model_key}
          </span>
        )}
      </div>

      {/* Right: VRAM Meter, Free VRAM, & Offline/Web Toggle */}
      <div className="flex shrink-0 items-center gap-2 whitespace-nowrap">
        {/* VRAM Gauge */}
        <div
          title={
            status?.lmstudio.server.running
              ? `LM Studio server online on port ${status.lmstudio.server.port}`
              : 'LM Studio server idle (starts automatically on first message)'
          }
          className="hidden shrink-0 items-center gap-2 rounded-lg border border-white/8 bg-[#141826] px-2.5 py-1.5 sm:flex"
        >
          <Cpu className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <div className="flex flex-col gap-0.5">
            <div className="flex items-center justify-between gap-2 whitespace-nowrap text-[10px] leading-none text-slate-300">
              <span>VRAM</span>
              <span>
                {vramUsed.toFixed(1)} / {vramBudget.toFixed(0)} GB
              </span>
            </div>
            <div className="h-1 w-20 overflow-hidden rounded-full bg-white/10">
              <div
                className={`h-full transition-all ${
                  vramPct > 85 ? 'bg-amber-400' : 'bg-indigo-400'
                }`}
                style={{ width: `${vramPct}%` }}
              />
            </div>
          </div>
          <button
            onClick={onRefreshStatus}
            title="Refresh LM Studio status"
            className="rounded p-0.5 text-slate-500 hover:bg-white/10 hover:text-slate-200"
          >
            <RefreshCw className="h-3 w-3" />
          </button>
        </div>

        {/* Free VRAM Button */}
        <button
          onClick={onFreeVram}
          disabled={busyVram}
          title="Unload all local models from RX 7800 XT VRAM"
          className="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-white/10 bg-[#151929] px-2.5 py-1.5 text-xs font-medium text-slate-300 transition hover:border-rose-400/40 hover:bg-rose-500/10 hover:text-rose-200 disabled:opacity-50"
        >
          <Trash className="h-3.5 w-3.5 shrink-0" />
          <span className="hidden lg:inline">{busyVram ? 'Freeing...' : 'Free VRAM'}</span>
        </button>

        {/* Google Account Pill */}
        <button
          onClick={onOpenGoogleSettings}
          title={
            status?.google?.signed_in
              ? `Connected to Google (${status.google.email}) — Gmail, Drive & Calendar ready`
              : 'Connect your Gmail / Google Drive / Calendar account locally'
          }
          className={`flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
            status?.google?.signed_in
              ? 'bg-sky-500/15 text-sky-200 ring-1 ring-sky-400/30 hover:bg-sky-500/22'
              : 'border border-white/10 bg-[#151929] text-slate-300 hover:border-sky-400/40 hover:text-sky-200'
          }`}
        >
          <Mail className="h-3.5 w-3.5 shrink-0" />
          <span className="hidden max-w-28 truncate 2xl:inline">
            {status?.google?.signed_in
              ? status.google.email || 'Google Connected'
              : 'Connect Google'}
          </span>
        </button>

        {/* Offline-First / Opt-in Web Access Toggle */}
        <button
          onClick={() => onToggleWeb(!webOn)}
          title={
            webOn
              ? 'Web search/fetch tools are ENABLED (LLM inference remains 100% local)'
              : 'Strictly offline — zero external requests. Click to allow local web search/fetch.'
          }
          className={`flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
            webOn
              ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-400/40 hover:bg-amber-500/25'
              : 'bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30 hover:bg-emerald-500/20'
          }`}
        >
          {webOn ? <Globe className="h-3.5 w-3.5" /> : <GlobeLock className="h-3.5 w-3.5" />}
          <span>{webOn ? 'Web: ON' : 'Offline'}</span>
        </button>
      </div>
    </header>
  )
}
