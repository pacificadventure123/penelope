import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Clock,
  Code2,
  Cpu,
  Download,
  FileCode2,
  FolderOpen,
  History,
  Layers,
  Play,
  Plus,
  Printer,
  RotateCcw,
  Ruler,
  Sliders,
  Sparkles,
  Trash2,
  Wand2,
} from 'lucide-react'
import { api } from '../api'
import type { CADProject, CADTemplate, InstalledModel } from '../types'
import { CadViewport3D } from './CadViewport3D'

interface CadStudioPanelProps {
  installedModels: InstalledModel[]
}

const QUICK_REFINEMENTS: Array<{ label: string; prompt: string }> = [
  { label: 'Smooth & Fillet', prompt: 'Smooth out sharp edges, increase spline curvature smoothness, and add clean bevels/fillets.' },
  { label: 'Thicker / Stronger', prompt: 'Reinforce walls and struts by +35% thickness for stronger 3D printing durability.' },
  { label: 'Scale +25%', prompt: 'Scale the entire design up by 25% while keeping all proportions accurate.' },
  { label: 'Scale -25%', prompt: 'Scale the entire design down by 25% while keeping walls at least 2mm thick.' },
  { label: 'Add Mounting Holes', prompt: 'Add 4 symmetric M4 mounting holes (radius 2.2mm) cleanly through the base/flange.' },
  { label: 'More Fine Detail', prompt: 'Add richer mechanical & surface details, crisp recesses, and distinct PBR materials.' },
  { label: 'Hollow Interior', prompt: 'Hollow out the interior with 3mm wall thickness to save filament while staying watertight.' },
]

function fmtDim(mm: number, unit: 'mm' | 'cm' | 'in'): string {
  if (unit === 'cm') return (mm / 10).toFixed(2)
  if (unit === 'in') return (mm / 25.4).toFixed(2)
  return mm.toFixed(1)
}

function fmtPrintTime(mins?: number): string {
  if (!mins || mins <= 0) return '—'
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return h > 0 ? `${h}h ${m}m` : `${m}m`
}

export function CadStudioPanel({ installedModels }: CadStudioPanelProps) {
  const [templates, setTemplates] = useState<CADTemplate[]>([])
  const [projects, setProjects] = useState<CADProject[]>([])
  const [activeProject, setActiveProject] = useState<CADProject | null>(null)

  const [prompt, setPrompt] = useState('')
  const [refineMode, setRefineMode] = useState(false)
  const [selectedModel, setSelectedModel] = useState('')
  const [designMode, setDesignMode] = useState<'3d_solid' | '3d_print' | '2d_drawing'>('3d_solid')
  const [quality, setQuality] = useState<'draft' | 'standard' | 'ultra'>('standard')
  const [units, setUnits] = useState<'mm' | 'cm' | 'in'>('mm')

  const [viewMode, setViewMode] = useState<'3d' | 'blueprint' | 'code'>('3d')
  const [inspectorTab, setInspectorTab] = useState<'params' | 'templates' | 'history' | 'library'>('params')
  const [templateCat, setTemplateCat] = useState<string>('All')

  const [editorCode, setEditorCode] = useState('')
  const [paramDraft, setParamDraft] = useState<Record<string, number>>({})
  const [applyingParams, setApplyingParams] = useState(false)

  const [generating, setGenerating] = useState(false)
  const [rebuilding, setRebuilding] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [reloadNonce, setReloadNonce] = useState(Date.now())

  const llms = installedModels.filter((m) => m.type !== 'embedding')

  useEffect(() => {
    if (!selectedModel && llms.length > 0) {
      const preferred =
        llms.find((m) => m.model_key.toLowerCase().includes('gpt-oss')) ||
        llms.find((m) => m.model_key.toLowerCase().includes('qwen')) ||
        llms[0]
      if (preferred) setSelectedModel(preferred.model_key)
    }
  }, [llms, selectedModel])

  const syncProjectState = (proj: CADProject) => {
    setActiveProject(proj)
    setEditorCode(proj.code || '')
    const nextDraft: Record<string, number> = {}
    for (const p of proj.parameters || []) {
      nextDraft[p.name] = p.value
    }
    setParamDraft(nextDraft)
    setViewMode(proj.stats.has_3d ? '3d' : 'blueprint')
    setReloadNonce(Date.now())
  }

  const loadWorkspace = async () => {
    try {
      const [tpls, projs] = await Promise.all([api.listCadTemplates(), api.listCadProjects()])
      setTemplates(tpls)
      setProjects(projs)
      if (!activeProject && projs.length > 0) {
        const full = await api.getCadProject(projs[0].id)
        syncProjectState(full)
      }
    } catch {
      // ignore initial load error
    }
  }

  useEffect(() => {
    loadWorkspace()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const selectProject = async (id: string) => {
    setError(null)
    try {
      const full = await api.getCadProject(id)
      syncProjectState(full)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to open project')
    }
  }

  const handleLoadTemplate = async (templateId: string) => {
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const built = await api.buildCadTemplate(templateId)
      syncProjectState(built)
      setInspectorTab('params')
      setNotice(`Loaded "${built.title}" — tweak the live parametric sliders or refine with a prompt!`)
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Template build failed')
    } finally {
      setGenerating(false)
    }
  }

  const handleGenerate = async (overridePrompt?: string, forceRefine?: boolean) => {
    const q = (overridePrompt ?? prompt).trim()
    if (!q) return
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const isRefine =
        (forceRefine ?? refineMode) && Boolean(activeProject && editorCode.trim())
      const built = await api.generateCadFromPrompt({
        prompt: q,
        existing_code: isRefine ? editorCode : '',
        project_id: isRefine ? activeProject?.id || null : null,
        model_key: selectedModel,
        design_mode: designMode,
        quality,
      })
      syncProjectState(built)
      setPrompt('')
      setNotice(
        `${isRefine ? 'Refined' : 'Designed'} "${built.title}" locally (${built.model_used})` +
          (built.generation_ms ? ` in ${(built.generation_ms / 1000).toFixed(1)}s` : '') +
          (built.auto_healed ? ' · critic auto-refined' : '') +
          '.',
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CAD generation failed')
    } finally {
      setGenerating(false)
    }
  }

  const handleApplyParams = async () => {
    if (!activeProject) return
    setApplyingParams(true)
    setError(null)
    setNotice(null)
    try {
      const built = await api.updateCadParams(activeProject.id, paramDraft)
      syncProjectState(built)
      setNotice(
        `Updated parameters → ${fmtDim(built.stats.width_mm, units)} × ${fmtDim(built.stats.depth_mm, units)} × ${fmtDim(built.stats.height_mm, units)} ${units}`,
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Parameter rebuild failed')
    } finally {
      setApplyingParams(false)
    }
  }

  const handleRestoreVersion = async (version: number) => {
    if (!activeProject) return
    setRebuilding(true)
    setError(null)
    try {
      const built = await api.restoreCadVersion(activeProject.id, version)
      syncProjectState(built)
      setNotice(`Restored "${built.title}" to version v${version}.`)
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Version restore failed')
    } finally {
      setRebuilding(false)
    }
  }

  const handleRebuildCode = async () => {
    if (!editorCode.trim()) return
    setRebuilding(true)
    setError(null)
    setNotice(null)
    try {
      const built = await api.runCadCode({
        code: editorCode,
        project_id: activeProject?.id || null,
        title: activeProject?.title || 'Custom CAD Model',
        prompt: activeProject?.prompt || 'Edited parametric CAD code',
      })
      syncProjectState(built)
      setNotice(
        `Rebuilt "${built.title}" (${fmtDim(built.stats.width_mm, units)} × ${fmtDim(built.stats.depth_mm, units)} × ${fmtDim(built.stats.height_mm, units)} ${units}).`,
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rebuild failed')
    } finally {
      setRebuilding(false)
    }
  }

  const handleDeleteProject = async (id: string) => {
    await api.deleteCadProject(id)
    const next = await api.listCadProjects()
    setProjects(next)
    if (activeProject?.id === id) {
      setActiveProject(null)
      setEditorCode('')
      setParamDraft({})
    }
  }

  const templateCategories = ['All', ...Array.from(new Set(templates.map((t) => t.category || 'General')))]
  const visibleTemplates =
    templateCat === 'All'
      ? templates
      : templates.filter((t) => (t.category || 'General') === templateCat)

  const paramsChanged = (activeProject?.parameters || []).some(
    (p) => paramDraft[p.name] !== undefined && Number(paramDraft[p.name]) !== Number(p.value),
  )

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#0b0e17] text-slate-100">
      {/* Compact Workbench Header */}
      <div className="shrink-0 border-b border-white/8 bg-[#0f1320] px-4 py-2.5">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-cyan-500 via-sky-500 to-indigo-600 shadow shadow-sky-500/25">
              <Box className="h-4 w-4 text-white" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold tracking-tight text-slate-100">
                  Penelope CAD Studio
                </h1>
                <span className="rounded-full border border-cyan-400/35 bg-cyan-500/15 px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wider text-cyan-200">
                  Parametric 3D + 2D
                </span>
              </div>
            </div>
          </div>

          {/* Compact Engineering Options Bar */}
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <select
              value={designMode}
              disabled={generating}
              onChange={(e) => setDesignMode(e.target.value as typeof designMode)}
              title="Design Output Mode"
              className="rounded-lg border border-white/10 bg-[#151b2d] px-2 py-1 text-[11px] font-medium text-slate-100 outline-none"
            >
              <option value="3d_solid">Mode: 3D Solid + Blueprint</option>
              <option value="3d_print">Mode: 3D Print Optimized</option>
              <option value="2d_drawing">Mode: 2D Laser / DXF Drawing</option>
            </select>

            <select
              value={quality}
              disabled={generating}
              onChange={(e) => setQuality(e.target.value as typeof quality)}
              title="CAD Critic & Spline Quality"
              className="rounded-lg border border-white/10 bg-[#151b2d] px-2 py-1 text-[11px] font-medium text-slate-100 outline-none"
            >
              <option value="draft">Quality: Draft (Fast 1-Pass)</option>
              <option value="standard">Quality: Standard (Auto-Critic)</option>
              <option value="ultra">Quality: Ultra High-Detail</option>
            </select>

            <div className="flex items-center rounded-lg border border-white/10 bg-[#151b2d] p-0.5 text-[10.5px]">
              {(['mm', 'cm', 'in'] as const).map((u) => (
                <button
                  key={u}
                  onClick={() => setUnits(u)}
                  className={`rounded px-1.5 py-0.5 font-mono font-semibold transition ${
                    units === u ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-white'
                  }`}
                >
                  {u}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1">
              <Cpu className="h-3.5 w-3.5 text-sky-400" />
              <select
                value={selectedModel}
                disabled={generating}
                onChange={(e) => setSelectedModel(e.target.value)}
                className="max-w-[175px] truncate rounded-lg border border-white/10 bg-[#151b2d] px-2 py-1 text-[11px] text-slate-100 outline-none"
              >
                {llms.map((m) => (
                  <option key={m.model_key} value={m.model_key}>
                    {m.model_key}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      </div>

      {/* Main Scrollable Workspace */}
      <div className="flex-1 overflow-y-auto px-4 py-3">
        <div className="mx-auto max-w-[1440px] space-y-3">
          {/* Compact Prompt + 1-Click AI Refinement Bar */}
          <section className="rounded-xl border border-white/10 bg-[#111625] p-3">
            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleGenerate()
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <div className="relative min-w-[260px] flex-1">
                <Sparkles className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-cyan-400" />
                <input
                  type="text"
                  value={prompt}
                  disabled={generating}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder={
                    refineMode && activeProject
                      ? `Refine "${activeProject.title}" (e.g. "Make wheels 20% larger and add roof scoop")...`
                      : 'Describe any 3D CAD model or 2D engineering drawing (e.g. "140mm sports car with 4 wheels and spoiler")...'
                  }
                  className="w-full rounded-lg border border-white/12 bg-[#0b0f1b] py-2 pl-8 pr-3 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-cyan-400/60"
                />
              </div>

              {activeProject && (
                <button
                  type="button"
                  onClick={() => setRefineMode((v) => !v)}
                  className={`rounded-lg border px-2.5 py-2 text-xs font-semibold transition ${
                    refineMode
                      ? 'border-amber-400/50 bg-amber-500/18 text-amber-200'
                      : 'border-white/10 bg-[#151b2d] text-slate-300 hover:text-white'
                  }`}
                >
                  {refineMode ? 'Refining Active' : 'New Model'}
                </button>
              )}

              <button
                type="submit"
                disabled={generating || !prompt.trim()}
                className="flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-indigo-500 px-4 py-2 text-xs font-bold text-white shadow shadow-cyan-500/20 transition hover:from-cyan-400 hover:to-indigo-400 disabled:opacity-45"
              >
                <Sparkles className={`h-3.5 w-3.5 ${generating ? 'animate-spin' : ''}`} />
                {generating
                  ? 'Designing...'
                  : refineMode && activeProject
                    ? 'Refine CAD'
                    : 'Generate CAD'}
              </button>
            </form>

            {/* 1-Click AI Refinement Chips when a model is active */}
            {activeProject && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10.5px]">
                <span className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider text-amber-300">
                  <Wand2 className="h-3 w-3" />
                  Quick Refine:
                </span>
                {QUICK_REFINEMENTS.map((rf) => (
                  <button
                    key={rf.label}
                    type="button"
                    disabled={generating}
                    onClick={() => handleGenerate(rf.prompt, true)}
                    className="rounded-full border border-white/10 bg-[#151b2d] px-2.5 py-0.5 text-slate-300 transition hover:border-amber-400/50 hover:bg-amber-500/12 hover:text-amber-200 disabled:opacity-40"
                  >
                    {rf.label}
                  </button>
                ))}
              </div>
            )}
          </section>

          {error && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-500/35 bg-rose-500/12 px-3 py-2 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-300" />
              <span className="break-words">{error}</span>
            </div>
          )}

          {notice && (
            <div className="flex items-center gap-2 rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-200">
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          {/* Main 2-Column CAD Workbench */}
          <div className="grid gap-3 lg:grid-cols-4">
            {/* Left 3 Cols: Viewport + Engineering Stats + Exports */}
            <section className="flex flex-col rounded-xl border border-white/10 bg-[#111625] p-3.5 lg:col-span-3">
              {activeProject ? (
                <>
                  {/* Model Header + View Mode Switch */}
                  <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-sm font-bold text-slate-100">{activeProject.title}</h2>
                        {activeProject.stats.has_3d && (
                          <span
                            className={`rounded-full px-2 py-0.5 text-[9.5px] font-bold ${
                              activeProject.stats.watertight
                                ? 'bg-emerald-500/18 text-emerald-300'
                                : 'bg-amber-500/18 text-amber-200'
                            }`}
                          >
                            {activeProject.stats.watertight
                              ? `Watertight${activeProject.stats.connected_components === 1 ? ' · Single Solid' : ''}`
                              : 'Mesh Check'}
                          </span>
                        )}
                      </div>
                      {activeProject.stats.has_3d && (
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[10.5px] text-slate-400">
                          <span className="text-cyan-300">
                            {fmtDim(activeProject.stats.width_mm, units)} ×{' '}
                            {fmtDim(activeProject.stats.depth_mm, units)} ×{' '}
                            {fmtDim(activeProject.stats.height_mm, units)} {units}
                          </span>
                          <span>· {activeProject.stats.triangles.toLocaleString()} tris</span>
                          <span>· {activeProject.stats.volume_cm3} cm³</span>
                          {activeProject.stats.material_parts ? (
                            <span>· {activeProject.stats.material_parts} PBR mats</span>
                          ) : null}
                        </div>
                      )}
                    </div>

                    <div className="flex items-center rounded-lg border border-white/10 bg-[#0b0f1b] p-0.5 text-[11px]">
                      {activeProject.stats.has_3d && (
                        <button
                          type="button"
                          onClick={() => setViewMode('3d')}
                          className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                            viewMode === '3d'
                              ? 'bg-cyan-500 text-slate-950'
                              : 'text-slate-300 hover:text-white'
                          }`}
                        >
                          <Box className="h-3.5 w-3.5" />
                          3D Model
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setViewMode('blueprint')}
                        className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                          viewMode === 'blueprint'
                            ? 'bg-cyan-500 text-slate-950'
                            : 'text-slate-300 hover:text-white'
                        }`}
                      >
                        <Ruler className="h-3.5 w-3.5" />
                        2D Blueprint
                      </button>
                      <button
                        type="button"
                        onClick={() => setViewMode('code')}
                        className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                          viewMode === 'code'
                            ? 'bg-cyan-500 text-slate-950'
                            : 'text-slate-300 hover:text-white'
                        }`}
                      >
                        <Code2 className="h-3.5 w-3.5" />
                        Code
                      </button>
                    </div>
                  </div>

                  {/* Active Canvas */}
                  {viewMode === '3d' && activeProject.stats.has_3d ? (
                    <CadViewport3D
                      stlUrl={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/stl`}
                      glbUrl={
                        activeProject.exports.includes('glb')
                          ? `/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/glb`
                          : null
                      }
                      reloadKey={reloadNonce}
                      title={activeProject.title}
                    />
                  ) : viewMode === 'blueprint' ? (
                    <div className="overflow-hidden rounded-xl border border-cyan-500/25 bg-[#09111f] p-2">
                      {activeProject.blueprint_svg ? (
                        <img
                          src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(activeProject.blueprint_svg)}`}
                          alt="2D Orthographic CAD Blueprint"
                          className="h-[455px] w-full object-contain"
                        />
                      ) : (
                        <div className="py-24 text-center text-xs text-slate-500">
                          No blueprint generated yet.
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={editorCode}
                        onChange={(e) => setEditorCode(e.target.value)}
                        spellCheck={false}
                        className="h-[410px] w-full rounded-xl border border-white/10 bg-[#080c16] p-3 font-mono text-xs leading-relaxed text-cyan-100 outline-none focus:border-cyan-400/50"
                      />
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] text-slate-400">
                          Edit any parametric formula above and rebuild instantly (&lt;200 ms).
                        </span>
                        <button
                          disabled={rebuilding}
                          onClick={handleRebuildCode}
                          className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                        >
                          <Play className="h-3.5 w-3.5 fill-current" />
                          {rebuilding ? 'Rebuilding...' : 'Rebuild 3D + DXF'}
                        </button>
                      </div>
                    </div>
                  )}

                  {/* 3D Printability Estimate + Export Footer */}
                  <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-white/8 pt-2.5">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="font-semibold text-slate-400">Export:</span>
                      {activeProject.exports.map((fmt) => (
                        <a
                          key={fmt}
                          href={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/${fmt}`}
                          download
                          className="flex items-center gap-1 rounded-lg border border-white/12 bg-[#161d30] px-2 py-1 text-[10.5px] font-semibold uppercase text-slate-200 transition hover:border-cyan-400/50 hover:bg-cyan-500/15 hover:text-cyan-200"
                        >
                          <Download className="h-3 w-3 text-cyan-400" />
                          .{fmt}
                        </a>
                      ))}
                    </div>

                    {activeProject.stats.has_3d && activeProject.stats.pla_grams && (
                      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-white/8 bg-[#0c111e] px-2.5 py-1 text-[10.5px] text-slate-300">
                        <Printer className="h-3.5 w-3.5 text-emerald-400" />
                        <span>
                          PLA: <strong className="text-slate-100">{activeProject.stats.pla_grams}g</strong>
                        </span>
                        <span className="text-slate-600">·</span>
                        <span>
                          Est: <strong className="text-slate-100">${activeProject.stats.est_cost_usd?.toFixed(2)}</strong>
                        </span>
                        <span className="text-slate-600">·</span>
                        <span className="flex items-center gap-1">
                          <Clock className="h-3 w-3 text-sky-400" />
                          {fmtPrintTime(activeProject.stats.est_print_min)}
                        </span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[9.5px] font-bold ${
                            activeProject.stats.fits_256_bed
                              ? 'bg-emerald-500/18 text-emerald-300'
                              : 'bg-amber-500/20 text-amber-200'
                          }`}
                        >
                          {activeProject.stats.fits_256_bed ? 'Fits 256mm Bed' : '>256mm Bed'}
                        </span>
                      </div>
                    )}
                  </div>
                </>
              ) : (
                <div className="flex min-h-[455px] flex-col items-center justify-center gap-3 text-center">
                  <Layers className="h-11 w-11 text-cyan-500/40" />
                  <h3 className="text-sm font-semibold text-slate-200">
                    Start Designing Local 3D Models &amp; 2D CAD Drawings
                  </h3>
                  <p className="max-w-md text-xs text-slate-400">
                    Describe any part above or pick one of the 8 built-in parametric templates on
                    the right to inspect, adjust dimensions with sliders, slice cross-sections, and
                    export `.STL`, `.GLB`, and `.DXF`.
                  </p>
                  <button
                    onClick={() => handleLoadTemplate('toy_car')}
                    disabled={generating}
                    className="mt-1 flex items-center gap-1.5 rounded-xl bg-cyan-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-cyan-400"
                  >
                    <Box className="h-4 w-4" />
                    Load 140mm Parametric Sports Car
                  </button>
                </div>
              )}
            </section>

            {/* Right Col: Pro Tabbed CAD Inspector (Params | Templates | History | Library) */}
            <section className="flex max-h-[590px] flex-col overflow-hidden rounded-xl border border-white/10 bg-[#111625]">
              <div className="grid grid-cols-4 border-b border-white/8 bg-[#0d1220] p-1 text-[10.5px]">
                {(
                  [
                    { id: 'params', label: 'Params', icon: Sliders },
                    { id: 'templates', label: 'Templates', icon: Plus },
                    { id: 'history', label: 'History', icon: History },
                    { id: 'library', label: `Saved`, icon: FolderOpen },
                  ] as const
                ).map((t) => {
                  const Icon = t.icon
                  const active = inspectorTab === t.id
                  return (
                    <button
                      key={t.id}
                      onClick={() => setInspectorTab(t.id)}
                      className={`flex flex-col items-center gap-0.5 rounded-lg py-1.5 font-semibold transition ${
                        active
                          ? 'bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-400/35'
                          : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5" />
                      <span>{t.label}</span>
                    </button>
                  )
                })}
              </div>

              <div className="flex-1 overflow-y-auto p-3 text-xs">
                {/* TAB 1: LIVE PARAMETRIC SLIDERS */}
                {inspectorTab === 'params' && (
                  <div className="space-y-3">
                    {activeProject?.parameters && activeProject.parameters.length > 0 ? (
                      <>
                        <div className="flex items-center justify-between">
                          <span className="text-[10.5px] font-bold uppercase tracking-wider text-slate-400">
                            Live Dimensions ({activeProject.parameters.length})
                          </span>
                          <button
                            disabled={applyingParams || !paramsChanged}
                            onClick={handleApplyParams}
                            className="rounded-lg bg-emerald-500 px-2.5 py-1 text-[10.5px] font-bold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-40"
                          >
                            {applyingParams ? 'Rebuilding...' : 'Apply & Rebuild'}
                          </button>
                        </div>

                        <div className="space-y-2.5">
                          {activeProject.parameters.map((p) => {
                            const curVal = paramDraft[p.name] ?? p.value
                            return (
                              <div
                                key={p.name}
                                className="rounded-lg border border-white/8 bg-[#0c101c] p-2"
                              >
                                <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                                  <span className="truncate font-semibold text-slate-200">
                                    {p.label}
                                  </span>
                                  <input
                                    type="number"
                                    step={p.step}
                                    value={curVal}
                                    onChange={(e) =>
                                      setParamDraft((prev) => ({
                                        ...prev,
                                        [p.name]: Number(e.target.value),
                                      }))
                                    }
                                    className="w-16 rounded border border-white/12 bg-[#141a2c] px-1.5 py-0.5 text-right font-mono text-[11px] text-cyan-200 outline-none"
                                  />
                                </div>
                                <input
                                  type="range"
                                  min={p.min}
                                  max={p.max}
                                  step={p.step}
                                  value={curVal}
                                  onChange={(e) =>
                                    setParamDraft((prev) => ({
                                      ...prev,
                                      [p.name]: Number(e.target.value),
                                    }))
                                  }
                                  className="h-1.5 w-full accent-cyan-400"
                                />
                                {p.note && (
                                  <div className="mt-0.5 truncate text-[9.5px] text-slate-500">
                                    {p.note}
                                  </div>
                                )}
                              </div>
                            )
                          })}
                        </div>
                      </>
                    ) : (
                      <div className="py-10 text-center text-[11px] text-slate-500">
                        Load a template or generate a parametric design to adjust live dimension
                        sliders here — no coding needed.
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 2: 8 CATEGORIZED PARAMETRIC TEMPLATES */}
                {inspectorTab === 'templates' && (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap gap-1">
                      {templateCategories.map((c) => (
                        <button
                          key={c}
                          onClick={() => setTemplateCat(c)}
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold transition ${
                            templateCat === c
                              ? 'bg-cyan-500 text-slate-950'
                              : 'border border-white/10 bg-[#151b2d] text-slate-300 hover:text-white'
                          }`}
                        >
                          {c}
                        </button>
                      ))}
                    </div>
                    <div className="space-y-1.5">
                      {visibleTemplates.map((t) => (
                        <button
                          key={t.id}
                          disabled={generating}
                          onClick={() => handleLoadTemplate(t.id)}
                          className="flex w-full flex-col rounded-xl border border-white/8 bg-[#0d111d] p-2.5 text-left transition hover:border-cyan-400/45 hover:bg-[#131a2e] disabled:opacity-50"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-slate-100">{t.title}</span>
                            <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-cyan-300">
                              {t.category || 'CAD'}
                            </span>
                          </div>
                          <p className="mt-1 line-clamp-2 text-[10.5px] text-slate-400">
                            {t.prompt}
                          </p>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {/* TAB 3: VERSION HISTORY & UNDO */}
                {inspectorTab === 'history' && (
                  <div className="space-y-2">
                    {activeProject?.history && activeProject.history.length > 0 ? (
                      [...activeProject.history].reverse().map((h) => (
                        <div
                          key={`${h.version}-${h.timestamp}`}
                          className="rounded-xl border border-white/8 bg-[#0d111d] p-2.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-200">
                              v{h.version}
                            </span>
                            <button
                              disabled={rebuilding}
                              onClick={() => handleRestoreVersion(h.version)}
                              className="flex items-center gap-1 rounded-md border border-white/12 bg-white/5 px-2 py-0.5 text-[10px] font-semibold text-slate-200 hover:border-cyan-400/50 hover:text-cyan-200"
                            >
                              <RotateCcw className="h-3 w-3" />
                              Restore
                            </button>
                          </div>
                          <p className="mt-1 line-clamp-2 text-[10.5px] text-slate-300">
                            {h.prompt || 'Iteration snapshot'}
                          </p>
                          <div className="mt-1 font-mono text-[9.5px] text-slate-500">
                            {h.model_used}
                          </div>
                        </div>
                      ))
                    ) : (
                      <div className="py-10 text-center text-[11px] text-slate-500">
                        Every refinement or parameter rebuild saves a version snapshot here for
                        1-click undo.
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 4: SAVED CAD LIBRARY */}
                {inspectorTab === 'library' && (
                  <div className="space-y-1.5">
                    {projects.length === 0 ? (
                      <div className="py-10 text-center text-[11px] text-slate-500">
                        Saved CAD models appear here.
                      </div>
                    ) : (
                      projects.map((p) => {
                        const selected = activeProject?.id === p.id
                        return (
                          <div
                            key={p.id}
                            onClick={() => selectProject(p.id)}
                            className={`group flex cursor-pointer items-start justify-between gap-2 rounded-xl border p-2.5 transition ${
                              selected
                                ? 'border-cyan-400/50 bg-cyan-500/12 text-slate-100'
                                : 'border-white/8 bg-[#0d111d] text-slate-300 hover:border-white/20'
                            }`}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-1.5 font-semibold">
                                <FileCode2 className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                                <span className="truncate">{p.title}</span>
                              </div>
                              {p.stats?.has_3d && (
                                <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                                  {fmtDim(p.stats.width_mm, units)}×{fmtDim(p.stats.depth_mm, units)}×
                                  {fmtDim(p.stats.height_mm, units)} {units}
                                </div>
                              )}
                            </div>
                            <button
                              title="Delete project"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleDeleteProject(p.id)
                              }}
                              className="rounded p-1 text-slate-500 opacity-0 transition hover:bg-rose-500/20 hover:text-rose-300 group-hover:opacity-100"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )
                      })
                    )}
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
