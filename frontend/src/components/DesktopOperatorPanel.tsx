import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Cpu,
  Crosshair,
  Download,
  Eye,
  Layers,
  Mic,
  MicOff,
  Monitor,
  Play,
  RefreshCw,
  Shield,
  ShieldAlert,
  SkipForward,
  Sparkles,
  Square,
  Terminal,
} from 'lucide-react'
import { api } from '../api'
import type { OperatorInspectElement, OperatorStatus } from '../types'

const QUICK_GOALS = [
  'Open Paint and draw a toy car with wheels and headlights',
  'Open Calculator and compute 1847 * 39',
  'Open Notepad and write a 3-bullet daily plan',
  'Open File Explorer and show Downloads',
]

interface SpeechRecognitionLike {
  lang: string
  interimResults: boolean
  continuous: boolean
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: (() => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}

export function DesktopOperatorPanel() {
  const [status, setStatus] = useState<OperatorStatus | null>(null)
  const [goal, setGoal] = useState('')
  const [brain, setBrain] = useState<'hybrid' | 'ui_tars'>('hybrid')
  const [modelKey, setModelKey] = useState('')
  const [confirmMode, setConfirmMode] = useState<'sensitive' | 'every_step' | 'auto'>('sensitive')
  const [showOverlay, setShowOverlay] = useState(true)
  const [dryRun, setDryRun] = useState(false)
  const [maxSteps, setMaxSteps] = useState(12)
  const [monitorIndex, setMonitorIndex] = useState(1)
  const [annotatedView, setAnnotatedView] = useState(true)
  const [rightTab, setRightTab] = useState<'timeline' | 'uia'>('timeline')

  const [inspecting, setInspecting] = useState(false)
  const [elements, setElements] = useState<OperatorInspectElement[]>([])
  const [frameNonce, setFrameNonce] = useState(Date.now())
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [listening, setListening] = useState(false)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)

  // Live Paint Studio & Human Paint Speed Slider state
  const [paintSpeed, setPaintSpeed] = useState(1.0)
  const [paintInstant, setPaintInstant] = useState(false)
  const [studioOpen, setStudioOpen] = useState(false)
  const [portraitPrompt, setPortraitPrompt] = useState(
    'Weathered elderly sea captain in Rembrandt chiaroscuro lighting with expressive blue eyes and silver beard',
  )
  const [portraitMode, setPortraitMode] = useState<'turbo' | 'studio' | 'gallery'>('studio')
  const [portraitLighting, setPortraitLighting] = useState('rembrandt')
  const [paintingPortrait, setPaintingPortrait] = useState(false)
  const [portraitStatus, setPortraitStatus] = useState<string | null>(null)

  const isRunning = status?.status === 'running' || status?.status === 'waiting_approval'

  const fetchStatus = async () => {
    try {
      const st = await api.getOperatorStatus()
      setStatus(st)
      if (!modelKey) {
        if (brain === 'ui_tars' && st.models.default_uitars_model) {
          setModelKey(st.models.default_uitars_model)
        } else if (brain === 'hybrid' && st.models.default_hybrid_model) {
          setModelKey(st.models.default_hybrid_model)
        }
      }
      if (st.frame_ts > 0) {
        setFrameNonce(Math.floor(st.frame_ts * 1000))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not fetch Pilot status')
    }
  }

  useEffect(() => {
    fetchStatus()
    api
      .getPaintSpeed()
      .then((cfg) => {
        setPaintSpeed(cfg.speed)
        setPaintInstant(cfg.instant)
        setStudioOpen(cfg.studio_window_open)
      })
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const describePaintSpeed = (sp: number, inst: boolean) => {
    if (inst || sp >= 9.9) return 'Instant Reveal'
    if (sp <= 0.35) return `${sp.toFixed(1)}x — Slow Atelier Study`
    if (sp <= 0.75) return `${sp.toFixed(1)}x — Careful Human Brush`
    if (sp <= 1.35) return `${sp.toFixed(1)}x — Natural Human Pace`
    if (sp <= 3.0) return `${sp.toFixed(1)}x — Brisk Studio Pace`
    return `${sp.toFixed(1)}x — Fast Timelapse`
  }

  const handlePaintSpeedChange = async (nextSpeed: number, nextInstant = paintInstant) => {
    setPaintSpeed(nextSpeed)
    setPaintInstant(nextInstant)
    try {
      const cfg = await api.setPaintSpeed(nextSpeed, nextInstant)
      setStudioOpen(cfg.studio_window_open)
    } catch {
      // ignore transient errors while dragging
    }
  }

  const handleOpenPaintStudio = async () => {
    setError(null)
    try {
      const res = await api.openLivePaintStudio()
      setStudioOpen(res.ok)
      setPortraitStatus('Live Paint Studio opened on Monitor 2 (Zero Clipboard · Zero Focus Steal).')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not open Live Paint Studio')
    }
  }

  const handlePaintPortrait = async () => {
    if (!portraitPrompt.trim()) return
    setPaintingPortrait(true)
    setError(null)
    setPortraitStatus('Painting on RX 7800 XT Vulkan & streaming brushstrokes to Monitor 2...')
    try {
      const res = await api.paintPortraitLive({
        subject: portraitPrompt.trim(),
        mode: portraitMode,
        lighting: portraitLighting,
        show_in_paint: true,
        paint_speed: paintSpeed,
        instant: paintInstant,
      })
      setStudioOpen(Boolean(res.shown_in_paint))
      const sec = Number((res.meta as { total_s?: number })?.total_s || 0)
      setPortraitStatus(
        `Painted in ${sec.toFixed(2)}s (${portraitMode}) — playing live on Monitor 2 at ${describePaintSpeed(paintSpeed, paintInstant)}.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Portrait painting failed')
      setPortraitStatus(null)
    } finally {
      setPaintingPortrait(false)
    }
  }

  // Poll rapidly while task or UI-TARS install is running
  useEffect(() => {
    const active = isRunning || Boolean(status?.uitars_install?.running)
    const ms = active ? 900 : 4000
    const timer = window.setInterval(() => {
      fetchStatus()
    }, ms)
    return () => window.clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isRunning, status?.uitars_install?.running, brain])

  // Update default model when switching between Hybrid and UI-TARS
  const handleSwitchBrain = (nextBrain: 'hybrid' | 'ui_tars') => {
    setBrain(nextBrain)
    setError(null)
    if (!status) return
    if (nextBrain === 'ui_tars') {
      setModelKey(status.models.default_uitars_model || '')
    } else {
      setModelKey(status.models.default_hybrid_model || '')
    }
  }

  const handleInspectScreen = async () => {
    setInspecting(true)
    setError(null)
    try {
      const res = await api.inspectDesktop(monitorIndex, true)
      setElements(res.elements)
      setRightTab('uia')
      setFrameNonce(Date.now())
      await fetchStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Screen inspection failed')
    } finally {
      setInspecting(false)
    }
  }

  const handleClearTimeline = async () => {
    try {
      await api.clearOperatorHistory()
      await fetchStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not clear timeline')
    }
  }

  const handleStart = async (overrideGoal?: string) => {
    const targetGoal = (overrideGoal ?? goal).trim()
    if (!targetGoal) return
    setStarting(true)
    setError(null)
    try {
      const st = await api.startOperator({
        goal: targetGoal,
        brain,
        model_key: modelKey,
        confirm_mode: confirmMode,
        show_overlay: showOverlay,
        dry_run: dryRun,
        max_steps: maxSteps,
        monitor_index: monitorIndex,
      })
      setStatus(st)
      setRightTab('timeline')
      setFrameNonce(Date.now())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start Penelope Pilot')
    } finally {
      setStarting(false)
    }
  }

  const handleStop = async () => {
    try {
      await api.stopOperator()
      await fetchStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to stop Pilot')
    }
  }

  const handleApproval = async (decision: 'approve' | 'skip' | 'abort') => {
    try {
      await api.approveOperator(decision)
      await fetchStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval action failed')
    }
  }

  const handleInstallUiTars = async () => {
    setError(null)
    try {
      await api.installUiTars()
      await fetchStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start UI-TARS download')
    }
  }

  const toggleVoice = () => {
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop()
      setListening(false)
      return
    }
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike
      webkitSpeechRecognition?: new () => SpeechRecognitionLike
    }
    const SpeechRec = w.SpeechRecognition || w.webkitSpeechRecognition
    if (!SpeechRec) {
      setError('Voice dictation is not supported in this browser; type your command instead.')
      return
    }
    const rec = new SpeechRec()
    rec.lang = 'en-US'
    rec.interimResults = true
    rec.continuous = false
    rec.onresult = (ev) => {
      const parts: string[] = []
      for (let i = 0; i < ev.results.length; i++) {
        parts.push(ev.results[i][0].transcript)
      }
      setGoal(parts.join(' ').trim())
    }
    rec.onerror = () => setListening(false)
    rec.onend = () => setListening(false)
    recognitionRef.current = rec
    setListening(true)
    rec.start()
  }

  const uitarsInstalled = Boolean(status?.models?.uitars_installed)
  const uitarsInstalling = Boolean(status?.uitars_install?.running)
  const selectableModels =
    brain === 'ui_tars'
      ? status?.models?.uitars_models || []
      : status?.models?.vision_models || []

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-[#0b0e17] text-slate-100">
      {/* Header Bar */}
      <div className="shrink-0 border-b border-white/8 bg-[#0f1320] px-5 py-3">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 via-indigo-500 to-purple-600 shadow-lg shadow-indigo-500/25">
              <Crosshair className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold tracking-tight text-slate-100">
                  Penelope Pilot
                </h1>
                <span className="rounded-full border border-sky-400/35 bg-sky-500/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-sky-200">
                  Local Skydive Mode
                </span>
                <span className="rounded-full border border-emerald-400/30 bg-emerald-500/12 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                  100% Local · RX 7800 XT
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Real-time Windows desktop operator with Hybrid UI Automation + Vision (Gemma 4) &amp;
                UI-TARS-1.5-7B. Double-tap <kbd className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">Esc</kbd> anytime to take over.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {status?.monitors && status.monitors.length > 1 && (
              <select
                aria-label="Target Monitor"
                value={monitorIndex}
                disabled={isRunning}
                onChange={(e) => setMonitorIndex(Number(e.target.value) || 1)}
                className="rounded-lg border border-white/12 bg-[#161c2e] px-2.5 py-1.5 text-xs font-medium text-slate-200 outline-none focus:border-sky-400/45 disabled:opacity-50"
              >
                {status.monitors.map((m) => (
                  <option key={m.index} value={m.index}>
                    Monitor {m.index} ({m.width}×{m.height}){m.primary ? ' · Primary' : ''}
                  </option>
                ))}
              </select>
            )}
            <button
              onClick={handleInspectScreen}
              disabled={inspecting || isRunning}
              className="flex items-center gap-1.5 rounded-lg border border-white/12 bg-[#161c2e] px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-400/45 hover:bg-[#1c243b] disabled:opacity-50"
            >
              <Camera className={`h-3.5 w-3.5 text-sky-300 ${inspecting ? 'animate-pulse' : ''}`} />
              {inspecting ? 'Scanning Desktop...' : 'Inspect Screen'}
            </button>
            {isRunning && (
              <button
                onClick={handleStop}
                className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-bold text-white shadow-lg shadow-rose-600/30 transition hover:bg-rose-500"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
                STOP (Esc × 2)
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Main Content */}
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto max-w-7xl space-y-4">
          {error && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-500/35 bg-rose-500/12 px-3.5 py-2.5 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-300" />
              <span>{error}</span>
            </div>
          )}

          {/* Brain Selector + Command Deck */}
          <section className="rounded-2xl border border-white/10 bg-[#111625] p-4 shadow-xl shadow-black/25">
            {/* Dual Brain Switcher */}
            <div className="mb-3 grid gap-2.5 md:grid-cols-2">
              <button
                type="button"
                disabled={isRunning}
                onClick={() => handleSwitchBrain('hybrid')}
                className={`flex items-start gap-3 rounded-xl border p-3 text-left transition ${
                  brain === 'hybrid'
                    ? 'border-indigo-400/60 bg-indigo-500/15 ring-1 ring-indigo-400/35'
                    : 'border-white/8 bg-[#0d111d] hover:border-white/20'
                }`}
              >
                <div className="mt-0.5 rounded-lg bg-indigo-500/20 p-2 text-indigo-300">
                  <Layers className="h-4 w-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-slate-100">
                      Option 1 · Hybrid Windows UIA + Gemma 4 Vision
                    </span>
                    <span className="rounded-full bg-emerald-500/18 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                      Ready
                    </span>
                  </div>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    Combines exact Windows UI Automation Set-of-Mark boxes [1][2][3] with local
                    vision{' '}
                    <code className="rounded bg-white/8 px-1.5 py-0.5 font-mono text-[10px] text-indigo-200">
                      {status?.models?.default_hybrid_model || 'gemma4-12b'}
                    </code>
                    .
                  </p>
                </div>
              </button>

              <div
                onClick={() => !isRunning && handleSwitchBrain('ui_tars')}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if ((e.key === 'Enter' || e.key === ' ') && !isRunning) handleSwitchBrain('ui_tars')
                }}
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 text-left transition ${
                  brain === 'ui_tars'
                    ? 'border-sky-400/60 bg-sky-500/15 ring-1 ring-sky-400/35'
                    : 'border-white/8 bg-[#0d111d] hover:border-white/20'
                }`}
              >
                <div className="mt-0.5 rounded-lg bg-sky-500/20 p-2 text-sky-300">
                  <Eye className="h-4 w-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-slate-100">
                      Option 2 · UI-TARS-1.5-7B (Pure Pixel GUI)
                    </span>
                    {uitarsInstalled ? (
                      <span className="rounded-full bg-emerald-500/18 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                        Installed
                      </span>
                    ) : uitarsInstalling ? (
                      <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-200">
                        Downloading...
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          handleInstallUiTars()
                        }}
                        className="flex items-center gap-1 rounded-full bg-sky-500 px-2.5 py-0.5 text-[10px] font-bold text-slate-950 transition hover:bg-sky-400"
                      >
                        <Download className="h-3 w-3" />
                        Install (6 GB)
                      </button>
                    )}
                  </div>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    ByteDance open-weight GUI agent trained end-to-end for direct pixel-to-action
                    clicking on any desktop or web app.
                  </p>
                </div>
              </div>
            </div>

            {status?.uitars_install?.running && (
              <div className="mb-3 rounded-xl border border-sky-400/25 bg-sky-500/10 p-3 text-[11px] text-sky-200">
                <div className="mb-1 flex items-center gap-2 font-semibold">
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                  Downloading UI-TARS-1.5-7B GGUF + Vision Projector into LM Studio...
                </div>
                <pre className="max-h-24 overflow-y-auto whitespace-pre-wrap font-mono text-[10px] text-sky-100/80">
                  {status.uitars_install.log}
                </pre>
              </div>
            )}

            {/* Command Input + Voice Mic + Run Button */}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleStart()
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <div className="relative min-w-[260px] flex-1">
                <Sparkles className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-indigo-400" />
                <input
                  type="text"
                  value={goal}
                  disabled={isRunning}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder='Tell Penelope what to do on your PC (e.g. "Open Calculator and compute 1847 * 39")...'
                  className="w-full rounded-xl border border-white/12 bg-[#0b0f1b] py-2.5 pl-9 pr-11 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/60"
                />
                <button
                  type="button"
                  onClick={toggleVoice}
                  title={listening ? 'Stop voice dictation' : 'Speak command'}
                  className={`absolute right-2 top-1.5 rounded-lg p-1.5 transition ${
                    listening
                      ? 'bg-rose-500 text-white animate-pulse'
                      : 'text-slate-400 hover:bg-white/10 hover:text-slate-200'
                  }`}
                >
                  {listening ? <MicOff className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
                </button>
              </div>

              {!isRunning ? (
                <button
                  type="submit"
                  disabled={starting || !goal.trim()}
                  className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-sky-500 to-indigo-500 px-4 py-2.5 text-xs font-bold text-white shadow-lg shadow-indigo-500/25 transition hover:from-sky-400 hover:to-indigo-400 disabled:opacity-45"
                >
                  <Play className="h-3.5 w-3.5 fill-current" />
                  {starting ? 'Launching...' : dryRun ? 'Run Dry Highlight' : 'Run Pilot'}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={handleStop}
                  className="flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2.5 text-xs font-bold text-white hover:bg-rose-500"
                >
                  <Square className="h-3.5 w-3.5 fill-current" />
                  Stop Now
                </button>
              )}
            </form>

            {/* Quick Presets + Safety Controls */}
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                  Quick Tasks:
                </span>
                {QUICK_GOALS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={isRunning}
                    onClick={() => setGoal(q)}
                    className="rounded-full border border-white/10 bg-[#151b2d] px-2.5 py-0.5 text-[10.5px] text-slate-300 transition hover:border-indigo-400/45 hover:text-white disabled:opacity-40"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>

            {/* Settings Row */}
            <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-white/8 pt-3 text-[11px] text-slate-300">
              <div className="flex items-center gap-1.5">
                <Cpu className="h-3.5 w-3.5 text-indigo-400" />
                <span className="text-slate-400">Model:</span>
                <select
                  value={modelKey}
                  disabled={isRunning}
                  onChange={(e) => setModelKey(e.target.value)}
                  className="rounded-lg border border-white/10 bg-[#0d111d] px-2 py-1 text-[11px] text-slate-100 outline-none"
                >
                  {selectableModels.length === 0 ? (
                    <option value="">
                      {brain === 'ui_tars'
                        ? 'UI-TARS not installed yet — click Install'
                        : 'No vision model found'}
                    </option>
                  ) : (
                    selectableModels.map((m) => (
                      <option key={m.model_key} value={m.model_key}>
                        {m.model_key} ({m.size_gb} GB)
                      </option>
                    ))
                  )}
                </select>
              </div>

              <div className="flex items-center gap-1.5">
                <Shield className="h-3.5 w-3.5 text-emerald-400" />
                <span className="text-slate-400">Safety:</span>
                <select
                  value={confirmMode}
                  disabled={isRunning}
                  onChange={(e) => setConfirmMode(e.target.value as typeof confirmMode)}
                  className="rounded-lg border border-white/10 bg-[#0d111d] px-2 py-1 text-[11px] text-slate-100 outline-none"
                >
                  <option value="sensitive">Pause on Sensitive Actions</option>
                  <option value="every_step">Confirm Every Step</option>
                  <option value="auto">Autonomous (Esc × 2 Abort)</option>
                </select>
              </div>

              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={showOverlay}
                  disabled={isRunning}
                  onChange={(e) => setShowOverlay(e.target.checked)}
                  className="accent-sky-500"
                />
                <span>On-Screen HUD Overlay</span>
              </label>

              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={dryRun}
                  disabled={isRunning}
                  onChange={(e) => setDryRun(e.target.checked)}
                  className="accent-amber-500"
                />
                <span className="text-amber-200">Dry Run (Highlight Only)</span>
              </label>

              <div className="ml-auto flex items-center gap-1.5">
                <span className="text-slate-400">Max Steps:</span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={maxSteps}
                  disabled={isRunning}
                  onChange={(e) => setMaxSteps(Number(e.target.value) || 12)}
                  className="w-14 rounded-lg border border-white/10 bg-[#0d111d] px-2 py-0.5 text-center text-[11px] text-slate-100 outline-none"
                />
              </div>
            </div>
          </section>

          {/* Live Paint Studio & Human Paint Speed Slider */}
          <section className="rounded-2xl border border-indigo-400/20 bg-[#111625] p-4 shadow-lg shadow-black/20">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-sky-400" />
                <h2 className="text-xs font-bold tracking-wide text-slate-100">
                  Live Paint Studio · Human Speed Playback
                </h2>
                <span className="rounded-full border border-emerald-400/30 bg-emerald-500/12 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                  Zero Clipboard · Zero Focus Steal
                </span>
              </div>
              <button
                onClick={handleOpenPaintStudio}
                className="flex items-center gap-1.5 rounded-lg border border-sky-400/35 bg-sky-500/15 px-3 py-1 text-[11px] font-semibold text-sky-200 transition hover:bg-sky-500/25"
              >
                <Monitor className="h-3.5 w-3.5" />
                {studioOpen ? 'Monitor 2 Studio Active' : 'Open Studio on Monitor 2'}
              </button>
            </div>

            {/* Paint Speed Slider */}
            <div className="mt-3 flex flex-wrap items-center gap-3 rounded-xl border border-white/8 bg-[#0d111d] px-3.5 py-2.5">
              <span className="text-xs font-semibold text-slate-200">Paint Speed</span>
              <input
                type="range"
                min={0.2}
                max={10}
                step={0.1}
                value={paintSpeed}
                onChange={(e) => handlePaintSpeedChange(Number(e.target.value), false)}
                className="h-1.5 flex-1 cursor-pointer accent-sky-400"
              />
              <span className="min-w-[185px] font-mono text-[11px] font-semibold text-sky-300">
                {describePaintSpeed(paintSpeed, paintInstant)}
              </span>
              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={paintInstant}
                  onChange={(e) => handlePaintSpeedChange(paintSpeed, e.target.checked)}
                  className="rounded border-white/20 bg-slate-900 accent-sky-400"
                />
                Instant
              </label>
            </div>

            {/* Quick Live Portrait Painter */}
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={portraitPrompt}
                onChange={(e) => setPortraitPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !paintingPortrait) handlePaintPortrait()
                }}
                placeholder="Describe a portrait to watch Penelope paint live at human speed..."
                className="min-w-[260px] flex-1 rounded-xl border border-white/10 bg-[#0d111d] px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-sky-400/50"
              />
              <select
                value={portraitMode}
                onChange={(e) => setPortraitMode(e.target.value as 'turbo' | 'studio' | 'gallery')}
                className="rounded-xl border border-white/10 bg-[#0d111d] px-2.5 py-2 text-xs text-slate-200 outline-none"
              >
                <option value="turbo">Turbo (~2.6s)</option>
                <option value="studio">Studio (~3.4s)</option>
                <option value="gallery">Gallery 2-Pass</option>
              </select>
              <select
                value={portraitLighting}
                onChange={(e) => setPortraitLighting(e.target.value)}
                className="rounded-xl border border-white/10 bg-[#0d111d] px-2.5 py-2 text-xs text-slate-200 outline-none"
              >
                <option value="rembrandt">Rembrandt</option>
                <option value="golden_hour">Golden Hour</option>
                <option value="north_window">Baroque Window</option>
                <option value="split_noir">Cyber Noir</option>
                <option value="stage_spotlight">Stage Spotlight</option>
              </select>
              <button
                onClick={handlePaintPortrait}
                disabled={paintingPortrait || !portraitPrompt.trim()}
                className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-sky-500 to-indigo-500 px-3.5 py-2 text-xs font-bold text-white shadow-md shadow-sky-500/20 transition hover:from-sky-400 hover:to-indigo-400 disabled:opacity-50"
              >
                <Play className={`h-3.5 w-3.5 ${paintingPortrait ? 'animate-spin' : ''}`} />
                {paintingPortrait ? 'Painting...' : 'Paint Live'}
              </button>
            </div>
            {portraitStatus && (
              <p className="mt-2 text-[11px] text-emerald-300/90">{portraitStatus}</p>
            )}
          </section>

          {/* Pending Safety Confirmation Banner */}
          {status?.pending_approval && (
            <section className="rounded-2xl border border-amber-400/50 bg-amber-500/12 p-4 shadow-lg">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
                  <div>
                    <div className="text-xs font-bold text-amber-200">
                      Approval Required · Step {status.pending_approval.step}:{' '}
                      {status.pending_approval.action.toUpperCase()}
                      {status.pending_approval.target ? ` → ${status.pending_approval.target}` : ''}
                    </div>
                    <p className="mt-0.5 text-xs text-amber-100/90">
                      {status.pending_approval.thought || status.pending_approval.reason}
                    </p>
                    <p className="mt-1 text-[11px] text-amber-200/80">
                      Reason: {status.pending_approval.reason}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => handleApproval('approve')}
                    className="flex items-center gap-1 rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Approve &amp; Execute
                  </button>
                  <button
                    onClick={() => handleApproval('skip')}
                    className="flex items-center gap-1 rounded-lg border border-white/15 bg-white/10 px-3 py-1.5 text-xs font-semibold text-slate-100 hover:bg-white/15"
                  >
                    <SkipForward className="h-3.5 w-3.5" />
                    Skip
                  </button>
                  <button
                    onClick={() => handleApproval('abort')}
                    className="rounded-lg bg-rose-600/90 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500"
                  >
                    Abort
                  </button>
                </div>
              </div>
            </section>
          )}

          {/* Split Workspace: Live Desktop Viewport + Step Timeline */}
          <div className="grid gap-4 lg:grid-cols-3">
            {/* Left 2 cols: Live Desktop Preview */}
            <section className="flex flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#111625] lg:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/8 px-4 py-2.5 text-xs">
                <div className="flex items-center gap-2">
                  <Monitor className="h-4 w-4 text-sky-400" />
                  <span className="font-semibold text-slate-100">
                    Desktop Vision Feed
                  </span>
                  {status?.active_window && (
                    <span className="max-w-[260px] truncate rounded-md bg-white/8 px-2 py-0.5 text-[10.5px] text-slate-300">
                      {status.active_window}
                    </span>
                  )}
                  {status && status.detected_elements > 0 && (
                    <span className="rounded-full bg-indigo-500/20 px-2 py-0.5 text-[10px] font-semibold text-indigo-200">
                      {status.detected_elements} UIA Elements
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-1.5 text-[11px]">
                  <button
                    onClick={() => setAnnotatedView(true)}
                    className={`rounded-md px-2 py-0.5 font-medium transition ${
                      annotatedView
                        ? 'bg-indigo-500 text-white'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    UIA Set-of-Mark
                  </button>
                  <button
                    onClick={() => setAnnotatedView(false)}
                    className={`rounded-md px-2 py-0.5 font-medium transition ${
                      !annotatedView
                        ? 'bg-indigo-500 text-white'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Raw Screen
                  </button>
                </div>
              </div>

              <div className="relative flex min-h-[320px] flex-1 items-center justify-center bg-[#070910] p-2">
                {status?.has_frame ? (
                  <img
                    src={`/api/operator/screenshot?annotated=${annotatedView ? 'true' : 'false'}&monitor_index=${monitorIndex}&t=${frameNonce}`}
                    alt="Penelope Pilot desktop view"
                    className="max-h-[460px] w-full rounded-lg border border-white/8 object-contain"
                  />
                ) : (
                  <div className="flex flex-col items-center gap-2.5 py-14 text-center">
                    <Camera className="h-9 w-9 text-slate-600" />
                    <div className="text-xs font-medium text-slate-300">
                      Click <strong className="text-sky-300">Inspect Screen</strong> to preview
                      Windows UI Automation Set-of-Mark grounding without moving the mouse.
                    </div>
                    <button
                      onClick={handleInspectScreen}
                      disabled={inspecting}
                      className="mt-1 rounded-lg bg-indigo-500/20 px-3 py-1.5 text-xs font-semibold text-indigo-200 ring-1 ring-indigo-400/35 hover:bg-indigo-500/30"
                    >
                      Capture &amp; Ground Desktop Now
                    </button>
                  </div>
                )}
              </div>

              {/* Status Footer */}
              <div className="flex items-center justify-between gap-2 border-t border-white/8 bg-[#0d111d] px-4 py-2 text-[11px] text-slate-400">
                <span
                  className="flex min-w-0 items-center gap-2 truncate"
                  title={status?.status_message || 'Idle'}
                >
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      status?.status === 'running'
                        ? 'animate-pulse bg-sky-400'
                        : status?.status === 'waiting_approval'
                          ? 'animate-pulse bg-amber-400'
                          : status?.status === 'completed'
                            ? 'bg-emerald-400'
                            : status?.status === 'error'
                              ? 'bg-rose-400'
                              : 'bg-slate-500'
                    }`}
                  />
                  <span className="truncate">{status?.status_message || 'Idle'}</span>
                </span>
                {status?.monitors && (status.monitors[monitorIndex - 1] || status.monitors[0]) && (
                  <span className="shrink-0 font-mono text-[10px] text-slate-500">
                    M{monitorIndex}: {(status.monitors[monitorIndex - 1] || status.monitors[0]).width}×
                    {(status.monitors[monitorIndex - 1] || status.monitors[0]).height}
                  </span>
                )}
              </div>
            </section>

            {/* Right Col: Live Step Timeline & Grounded UIA Elements */}
            <section className="flex max-h-[540px] flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#111625]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/8 px-3 py-2 text-xs">
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setRightTab('timeline')}
                    className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold transition ${
                      rightTab === 'timeline'
                        ? 'bg-indigo-500/25 text-indigo-100 ring-1 ring-indigo-400/40'
                        : 'text-slate-400 hover:bg-white/6 hover:text-slate-200'
                    }`}
                  >
                    <Terminal className="h-3 w-3 text-indigo-400" />
                    Timeline ({status?.steps?.length || 0})
                  </button>
                  <button
                    type="button"
                    onClick={() => setRightTab('uia')}
                    className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold transition ${
                      rightTab === 'uia'
                        ? 'bg-sky-500/25 text-sky-100 ring-1 ring-sky-400/40'
                        : 'text-slate-400 hover:bg-white/6 hover:text-slate-200'
                    }`}
                  >
                    <Layers className="h-3 w-3 text-sky-400" />
                    UIA Controls ({elements.length})
                  </button>
                </div>
                <div className="flex items-center gap-1.5">
                  {status?.steps && status.steps.length > 0 && !isRunning && (
                    <button
                      type="button"
                      onClick={handleClearTimeline}
                      className="rounded-md border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-slate-300 hover:bg-white/10"
                    >
                      Clear
                    </button>
                  )}
                  {status?.status && status.status !== 'idle' && (
                    <span className="rounded-full bg-white/8 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-300">
                      {status.status}
                    </span>
                  )}
                </div>
              </div>

              <div className="flex-1 space-y-2 overflow-y-auto p-3 text-xs">
                {rightTab === 'uia' ? (
                  elements.length > 0 ? (
                    <div className="space-y-1">
                      <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
                        Detected Windows UIA Controls ({elements.length})
                      </div>
                      {elements.slice(0, 40).map((el) => (
                        <div
                          key={el.id}
                          className="flex items-center justify-between gap-2 rounded-lg border border-white/6 bg-[#0d111d] px-2.5 py-1.5 text-[11px]"
                        >
                          <span className="truncate text-slate-200" title={`${el.name} (${el.cx}, ${el.cy})`}>
                            <span className="mr-1.5 rounded bg-indigo-500/25 px-1 py-0.5 font-mono text-[10px] font-bold text-indigo-200">
                              [{el.id}]
                            </span>
                            {el.name}
                          </span>
                          <span className="shrink-0 font-mono text-[9.5px] text-slate-500">
                            {el.control_type}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="py-12 text-center text-slate-500">
                      Click <strong className="text-sky-300">Inspect Screen</strong> to detect
                      numbered Windows UI Automation controls on Monitor {monitorIndex}.
                    </div>
                  )
                ) : status?.steps && status.steps.length > 0 ? (
                  status.steps.map((st) => {
                    const normThought = (st.thought || '').trim()
                    const normDetail = (st.detail || '').trim()
                    const showDetail = Boolean(normDetail && normDetail !== normThought)
                    return (
                      <div
                        key={`${st.step}-${st.action}`}
                        className="rounded-xl border border-white/8 bg-[#0d111d] p-2.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex items-center gap-1.5 font-semibold text-slate-100">
                            <span className="rounded bg-indigo-500/25 px-1.5 py-0.5 font-mono text-[10px] text-indigo-200">
                              #{st.step}
                            </span>
                            <span className="uppercase text-sky-300">{st.action}</span>
                            {st.dry_run && (
                              <span className="rounded bg-amber-500/20 px-1 py-0.5 text-[9.5px] text-amber-200">
                                DRY
                              </span>
                            )}
                          </span>
                          <span className="font-mono text-[10px] text-slate-500">{st.ms} ms</span>
                        </div>
                        {normThought && (
                          <p className="mt-1 text-[11px] leading-snug text-slate-300">{normThought}</p>
                        )}
                        {showDetail && (
                          <div className="mt-1 text-[10.5px] text-emerald-300/90">{normDetail}</div>
                        )}
                      </div>
                    )
                  })
                ) : (
                  <div className="py-12 text-center text-slate-500">
                    No actions yet. Enter a goal above or click{' '}
                    <strong className="text-slate-300">Inspect Screen</strong> to see what Penelope
                    detects on your Windows desktop.
                  </div>
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  )
}
