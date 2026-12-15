import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Code2,
  Cpu,
  Download,
  FileCode2,
  FolderOpen,
  Layers,
  Play,
  Plus,
  Ruler,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { api } from '../api'
import type { CADProject, CADTemplate, InstalledModel } from '../types'
import { CadViewport3D } from './CadViewport3D'

interface CadStudioPanelProps {
  installedModels: InstalledModel[]
}

const EXAMPLE_PROMPTS = [
  'Design a 120mm 3D-printable toy race car with rounded body, 4 wheels, spoiler, and headlights',
  'Design a 70x50mm wall-mount headphone hook with 2 countersunk screw holes and curved rest',
  'Design a 28-tooth planetary ring gear with 2mm module, 10mm thick, and 4 mounting ears',
  'Design a 90x60x35mm electronics enclosure box with 2.5mm walls and 4 corner screw posts',
]

export function CadStudioPanel({ installedModels }: CadStudioPanelProps) {
  const [templates, setTemplates] = useState<CADTemplate[]>([])
  const [projects, setProjects] = useState<CADProject[]>([])
  const [activeProject, setActiveProject] = useState<CADProject | null>(null)

  const [prompt, setPrompt] = useState('')
  const [refineMode, setRefineMode] = useState(false)
  const [selectedModel, setSelectedModel] = useState('')
  const [viewMode, setViewMode] = useState<'3d' | 'blueprint' | 'code'>('3d')
  const [editorCode, setEditorCode] = useState('')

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

  const loadWorkspace = async () => {
    try {
      const [tpls, projs] = await Promise.all([api.listCadTemplates(), api.listCadProjects()])
      setTemplates(tpls)
      setProjects(projs)
      if (!activeProject && projs.length > 0) {
        const full = await api.getCadProject(projs[0].id)
        setActiveProject(full)
        setEditorCode(full.code || '')
        setViewMode(full.stats.has_3d ? '3d' : 'blueprint')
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
      setActiveProject(full)
      setEditorCode(full.code || '')
      setViewMode(full.stats.has_3d ? '3d' : 'blueprint')
      setReloadNonce(Date.now())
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
      setActiveProject(built)
      setEditorCode(built.code || '')
      setViewMode(built.stats.has_3d ? '3d' : 'blueprint')
      setReloadNonce(Date.now())
      setNotice(`Loaded parametric template "${built.title}" — edit any dimension or refine with a prompt!`)
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Template build failed')
    } finally {
      setGenerating(false)
    }
  }

  const handleGenerate = async (overridePrompt?: string) => {
    const q = (overridePrompt ?? prompt).trim()
    if (!q) return
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const isRefine = refineMode && Boolean(activeProject && editorCode.trim())
      const built = await api.generateCadFromPrompt({
        prompt: q,
        existing_code: isRefine ? editorCode : '',
        project_id: isRefine ? activeProject?.id || null : null,
        model_key: selectedModel,
      })
      setActiveProject(built)
      setEditorCode(built.code || '')
      setViewMode(built.stats.has_3d ? '3d' : 'blueprint')
      setReloadNonce(Date.now())
      setPrompt('')
      setNotice(
        `Generated "${built.title}" locally with ${built.model_used}` +
          (built.generation_ms ? ` in ${(built.generation_ms / 1000).toFixed(1)}s` : '') +
          (built.auto_healed ? ' (auto-healed geometry)' : '') +
          '.',
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CAD generation failed')
    } finally {
      setGenerating(false)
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
      setActiveProject(built)
      setReloadNonce(Date.now())
      setViewMode(built.stats.has_3d ? '3d' : 'blueprint')
      setNotice(`Rebuilt "${built.title}" (${built.stats.width_mm} × ${built.stats.depth_mm} × ${built.stats.height_mm} mm).`)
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
    }
  }

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#0b0e17] text-slate-100">
      {/* Header */}
      <div className="border-b border-white/8 bg-[#0f1320] px-5 py-3.5">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-500 via-sky-500 to-indigo-600 shadow-lg shadow-sky-500/25">
              <Box className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold tracking-tight text-slate-100">
                  Penelope CAD Studio
                </h1>
                <span className="rounded-full border border-cyan-400/35 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-cyan-200">
                  Prompt → 3D STL + 2D DXF
                </span>
                <span className="rounded-full border border-emerald-400/30 bg-emerald-500/12 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                  100% Local · Parametric CSG
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Design watertight 3D-printable models &amp; dimensioned 2D AutoCAD blueprints from
                plain-English prompts on your RX 7800 XT.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <Cpu className="h-3.5 w-3.5 text-sky-400" />
            <select
              value={selectedModel}
              disabled={generating}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="rounded-lg border border-white/10 bg-[#151b2d] px-2.5 py-1.5 text-xs text-slate-100 outline-none"
            >
              {llms.map((m) => (
                <option key={m.model_key} value={m.model_key}>
                  {m.model_key} ({m.size_gb} GB)
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Scrollable Workspace */}
      <div className="flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto max-w-7xl space-y-4">
          {/* Prompt Input Bar */}
          <section className="rounded-2xl border border-white/10 bg-[#111625] p-4 shadow-xl shadow-black/25">
            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleGenerate()
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <div className="relative min-w-[260px] flex-1">
                <Sparkles className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-cyan-400" />
                <input
                  type="text"
                  value={prompt}
                  disabled={generating}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder={
                    refineMode && activeProject
                      ? `Refine "${activeProject.title}" (e.g. "Make the wheels 20% larger and add a roof rack")...`
                      : 'Describe a 3D CAD model or 2D technical drawing in mm (e.g. "120mm toy car with 4 wheels and spoiler")...'
                  }
                  className="w-full rounded-xl border border-white/12 bg-[#0b0f1b] py-2.5 pl-9 pr-3 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-cyan-400/60"
                />
              </div>

              {activeProject && (
                <button
                  type="button"
                  onClick={() => setRefineMode((v) => !v)}
                  className={`rounded-xl border px-3 py-2.5 text-xs font-semibold transition ${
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
                className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-cyan-500 to-indigo-500 px-4 py-2.5 text-xs font-bold text-white shadow-lg shadow-cyan-500/20 transition hover:from-cyan-400 hover:to-indigo-400 disabled:opacity-45"
              >
                <Sparkles className={`h-3.5 w-3.5 ${generating ? 'animate-spin' : ''}`} />
                {generating ? 'Designing Locally...' : refineMode && activeProject ? 'Update CAD' : 'Generate CAD'}
              </button>
            </form>

            {/* Instant Parametric Templates + Example Prompts */}
            <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-[10px] font-bold uppercase tracking-wider text-cyan-300">
                Instant Templates:
              </span>
              {templates.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  disabled={generating}
                  onClick={() => handleLoadTemplate(t.id)}
                  className="flex items-center gap-1 rounded-full border border-cyan-400/30 bg-cyan-500/12 px-2.5 py-0.5 font-medium text-cyan-200 transition hover:bg-cyan-500/25 disabled:opacity-45"
                >
                  <Plus className="h-3 w-3" />
                  {t.title}
                </button>
              ))}
            </div>

            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10.5px]">
              <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                Try Prompt:
              </span>
              {EXAMPLE_PROMPTS.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  disabled={generating}
                  onClick={() => {
                    setRefineMode(false)
                    setPrompt(ex)
                  }}
                  className="rounded-full border border-white/8 bg-[#151b2d] px-2.5 py-0.5 text-slate-400 transition hover:border-white/20 hover:text-slate-200"
                >
                  {ex.slice(0, 56)}…
                </button>
              ))}
            </div>
          </section>

          {error && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-500/35 bg-rose-500/12 px-3.5 py-2.5 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-300" />
              <span className="break-words">{error}</span>
            </div>
          )}

          {notice && (
            <div className="flex items-center gap-2 rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          {/* Main 2-Column CAD Workspace */}
          <div className="grid gap-4 lg:grid-cols-4">
            {/* Left 3 Cols: 3D Viewport / 2D Blueprint / Code Editor */}
            <section className="flex flex-col rounded-2xl border border-white/10 bg-[#111625] p-4 lg:col-span-3">
              {activeProject ? (
                <>
                  {/* Top Bar: Title + View Mode Switch + Exports */}
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-bold text-slate-100">{activeProject.title}</h2>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[10.5px] text-slate-400">
                        {activeProject.stats.has_3d && (
                          <>
                            <span className="text-cyan-300">
                              {activeProject.stats.width_mm} × {activeProject.stats.depth_mm} ×{' '}
                              {activeProject.stats.height_mm} mm
                            </span>
                            <span>· {activeProject.stats.triangles.toLocaleString()} tris</span>
                            <span>· {activeProject.stats.volume_cm3} cm³</span>
                            <span
                              className={`rounded-full px-2 py-0.5 text-[9.5px] font-bold ${
                                activeProject.stats.watertight
                                  ? 'bg-emerald-500/18 text-emerald-300'
                                  : 'bg-amber-500/18 text-amber-200'
                              }`}
                            >
                              {activeProject.stats.watertight ? 'Watertight · 3D Print Ready' : 'Mesh Check'}
                            </span>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <div className="flex items-center rounded-lg border border-white/10 bg-[#0b0f1b] p-0.5 text-[11px]">
                        {activeProject.stats.has_3d && (
                          <button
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
                          onClick={() => setViewMode('code')}
                          className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                            viewMode === 'code'
                              ? 'bg-cyan-500 text-slate-950'
                              : 'text-slate-300 hover:text-white'
                          }`}
                        >
                          <Code2 className="h-3.5 w-3.5" />
                          Parametric Code
                        </button>
                      </div>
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
                    />
                  ) : viewMode === 'blueprint' ? (
                    <div className="overflow-hidden rounded-xl border border-cyan-500/25 bg-[#09111f] p-2">
                      {activeProject.blueprint_svg ? (
                        <img
                          src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(activeProject.blueprint_svg)}`}
                          alt="2D Orthographic CAD Blueprint"
                          className="h-[430px] w-full object-contain"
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
                        className="h-[385px] w-full rounded-xl border border-white/10 bg-[#080c16] p-3 font-mono text-xs leading-relaxed text-cyan-100 outline-none focus:border-cyan-400/50"
                      />
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] text-slate-400">
                          Tweak any mm variable above and rebuild instantly — zero LLM wait!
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

                  {/* Export Bar */}
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-white/8 pt-3">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="font-semibold text-slate-400">Export CAD:</span>
                      {activeProject.exports.map((fmt) => (
                        <a
                          key={fmt}
                          href={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/${fmt}`}
                          download
                          className="flex items-center gap-1 rounded-lg border border-white/12 bg-[#161d30] px-2.5 py-1 font-semibold uppercase text-slate-200 transition hover:border-cyan-400/50 hover:bg-cyan-500/15 hover:text-cyan-200"
                        >
                          <Download className="h-3 w-3 text-cyan-400" />
                          .{fmt}
                        </a>
                      ))}
                    </div>
                    <span className="text-[10.5px] text-slate-500">
                      .STL for 3D Printing · .DXF for AutoCAD/Fusion/CNC · .SVG Blueprint
                    </span>
                  </div>
                </>
              ) : (
                <div className="flex min-h-[430px] flex-col items-center justify-center gap-3 text-center">
                  <Layers className="h-11 w-11 text-cyan-500/40" />
                  <h3 className="text-sm font-semibold text-slate-200">
                    Start Designing Local 3D Models &amp; 2D CAD Drawings
                  </h3>
                  <p className="max-w-md text-xs text-slate-400">
                    Type any engineering or creative prompt above, or click one of the{' '}
                    <strong className="text-cyan-300">Instant Templates</strong> (like the 120mm
                    Parametric Toy Car, M6 L-Bracket, or 24-Tooth Spur Gear) to inspect and export
                    real `.STL` and `.DXF` files right away.
                  </p>
                  <button
                    onClick={() => handleLoadTemplate('toy_car')}
                    disabled={generating}
                    className="mt-1 flex items-center gap-1.5 rounded-xl bg-cyan-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-cyan-400"
                  >
                    <Box className="h-4 w-4" />
                    Load 120mm Parametric Toy Car Demo
                  </button>
                </div>
              )}
            </section>

            {/* Right Col: Saved CAD Projects */}
            <section className="flex max-h-[560px] flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#111625]">
              <div className="flex items-center justify-between border-b border-white/8 px-4 py-2.5 text-xs">
                <span className="flex items-center gap-1.5 font-semibold text-slate-100">
                  <FolderOpen className="h-3.5 w-3.5 text-cyan-400" />
                  CAD Library ({projects.length})
                </span>
              </div>
              <div className="flex-1 space-y-1.5 overflow-y-auto p-3 text-xs">
                {projects.length === 0 ? (
                  <div className="py-10 text-center text-[11px] text-slate-500">
                    Generated CAD designs are saved locally here for instant editing and export.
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
                              {p.stats.width_mm}×{p.stats.depth_mm}×{p.stats.height_mm} mm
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
            </section>
          </div>
        </div>
      </div>
    </div>
  )
}
