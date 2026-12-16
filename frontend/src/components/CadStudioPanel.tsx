import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Clock,
  Code2,
  Cpu,
  Crosshair,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileCode2,
  FolderOpen,
  History,
  Image as ImageIcon,
  Layers,
  PencilRuler,
  Play,
  Plus,
  RotateCcw,
  Ruler,
  Scale,
  ScanEye,
  Sliders,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  Wrench,
  X,
} from 'lucide-react'
import { api } from '../api'
import type {
  CADKernelStatus,
  CADProject,
  CADTemplate,
  CADVisualInspection,
  EngineeringMaterial,
  Gen3DProvider,
  InstalledModel,
} from '../types'
import { CadSketcher2D, type SketchExtrudePayload } from './CadSketcher2D'
import { CadViewport3D, type SurfacePickPoint } from './CadViewport3D'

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
  const [kernelStatus, setKernelStatus] = useState<CADKernelStatus | null>(null)
  const [materials, setMaterials] = useState<EngineeringMaterial[]>([])
  const [selectedMaterialId, setSelectedMaterialId] = useState<string>('aluminum_6061')
  const [partNames, setPartNames] = useState<string[]>([])
  const [hiddenParts, setHiddenParts] = useState<string[]>([])
  const [opValue, setOpValue] = useState<number>(2.0)
  const [applyingOp, setApplyingOp] = useState(false)
  const [desktopApps, setDesktopApps] = useState<
    Array<{ id: string; name: string; format: string; role: string; installed: boolean; path: string }>
  >([])
  const [launchingApp, setLaunchingApp] = useState<string | null>(null)
  const [pickMode, setPickMode] = useState(false)
  const [pickedPoint, setPickedPoint] = useState<SurfacePickPoint | null>(null)
  const [attachSizeMm, setAttachSizeMm] = useState<number>(12)
  const [attachMat, setAttachMat] = useState<string>('paint_red')
  const [attachingFeature, setAttachingFeature] = useState(false)
  const [importingFile, setImportingFile] = useState(false)
  const importInputRef = useRef<HTMLInputElement | null>(null)

  const [prompt, setPrompt] = useState('')
  const [refineMode, setRefineMode] = useState(false)
  const [selectedModel, setSelectedModel] = useState('')
  const [designMode, setDesignMode] = useState<'3d_solid' | '3d_print' | '2d_drawing'>('3d_solid')
  const [quality, setQuality] = useState<'draft' | 'standard' | 'ultra'>('standard')
  const [units, setUnits] = useState<'mm' | 'cm' | 'in'>('mm')

  // Creation Engine: Auto (Best Quality) | AI Sculpt 3D (FLUX + Hunyuan3D/TRELLIS) | Unlimited Local OpenCASCADE B-Rep | Instant Presets
  const [creationEngine, setCreationEngine] = useState<'auto' | 'ai_3d' | 'brep_llm' | 'presets'>('auto')
  const [useVisionCritic, setUseVisionCritic] = useState<boolean>(true)
  const [visualInspection, setVisualInspection] = useState<CADVisualInspection | null>(null)
  const [inspectingVisual, setInspectingVisual] = useState(false)

  // Open-Source Generative 3D state (FLUX -> Hunyuan3D-2 / TRELLIS / Private Colab/Local GPU + Photo-to-3D)
  const [gen3dProviders, setGen3dProviders] = useState<Gen3DProvider[]>([])
  const [gen3dProvider, setGen3dProvider] = useState<string>('auto_studio')
  const [gen3dCustomUrl, setGen3dCustomUrl] = useState<string>(() => localStorage.getItem('penelope_gen3d_url') || '')
  const [gen3dHfToken, setGen3dHfToken] = useState<string>(() => localStorage.getItem('penelope_hf_token') || '')
  const [gen3dTargetMm, setGen3dTargetMm] = useState<number>(180)
  const [gen3dTexture, setGen3dTexture] = useState<boolean>(true)
  const [gen3dRefImage, setGen3dRefImage] = useState<File | null>(null)
  const gen3dImgInputRef = useRef<HTMLInputElement | null>(null)

  const [viewMode, setViewMode] = useState<'3d' | '4view' | 'sketch' | 'blueprint' | 'code'>('3d')
  const [inspectorTab, setInspectorTab] = useState<'params' | 'templates' | 'history' | 'library'>('params')
  const [templateCat, setTemplateCat] = useState<string>('All')

  const [editorCode, setEditorCode] = useState('')
  const [paramDraft, setParamDraft] = useState<Record<string, number>>({})
  const [applyingParams, setApplyingParams] = useState(false)

  const [generating, setGenerating] = useState(false)
  const [enhancing, setEnhancing] = useState(false)
  const [rawPromptBackup, setRawPromptBackup] = useState<string | null>(null)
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
    setHiddenParts([])
    setPartNames(proj.stats.part_names || [])
    setVisualInspection(proj.visual_inspection || null)
    setPickedPoint(null)
    setViewMode(proj.stats.has_3d ? '3d' : 'blueprint')
    setReloadNonce(Date.now())
  }

  const clearWorkspace = (keepPrompt = true) => {
    setActiveProject(null)
    setEditorCode('')
    setParamDraft({})
    setPartNames([])
    setHiddenParts([])
    setVisualInspection(null)
    setRefineMode(false)
    setViewMode('3d')
    setError(null)
    if (!keepPrompt) {
      setPrompt('')
      setRawPromptBackup(null)
    }
  }

  const loadWorkspace = async () => {
    try {
      const [tpls, projs, ks, mats, g3p, dapps] = await Promise.all([
        api.listCadTemplates(),
        api.listCadProjects(),
        api.getCadKernelStatus().catch(() => null),
        api.listCadMaterials().catch(() => []),
        api.listGen3dProviders().catch(() => []),
        api.listCadDesktopApps().catch(() => ({ apps: [] })),
      ])
      setTemplates(tpls)
      setProjects(projs)
      if (ks) setKernelStatus(ks)
      if (mats.length) setMaterials(mats)
      if (g3p.length) setGen3dProviders(g3p)
      if (dapps?.apps) setDesktopApps(dapps.apps)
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

  const handleOpenInDesktopApp = async (appId: string) => {
    if (!activeProject) return
    setLaunchingApp(appId)
    setError(null)
    try {
      const res = await api.openCadInDesktopApp(activeProject.id, appId)
      setNotice(`Opened .${res.format.toUpperCase()} in ${res.app_name}.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not open desktop app')
    } finally {
      setLaunchingApp(null)
    }
  }

  const handleAttachFeature = async (
    featureType: 'tow_hook' | 'mounting_tab' | 'boss' | 'hole' | 'slice_bottom',
  ) => {
    if (!activeProject) return
    if (featureType !== 'slice_bottom' && !pickedPoint) {
      setError('Click a spot on the 3D model first (with Click-to-Edit active) to place this feature.')
      return
    }
    setAttachingFeature(true)
    setError(null)
    setNotice(null)
    try {
      const pt = pickedPoint || { x: 0, y: 0, z: 0, nx: 1, ny: 0, nz: 0 }
      const updated = await api.attachCadFeature(activeProject.id, {
        feature_type: featureType,
        x: pt.x,
        y: pt.y,
        z: pt.z,
        nx: pt.nx,
        ny: pt.ny,
        nz: pt.nz,
        size_mm: attachSizeMm,
        protrusion_mm: attachSizeMm,
        material: attachMat,
      })
      syncProjectState(updated)
      setPickMode(false)
      setNotice(
        `Fused ${featureType.replace('_', ' ')} non-destructively onto your model — tweak its position/size live in Sliders or Undo in History!`,
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Feature attachment failed')
    } finally {
      setAttachingFeature(false)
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

  const handleEnhancePrompt = async () => {
    const q = prompt.trim()
    if (!q) return
    setEnhancing(true)
    setError(null)
    setNotice(null)
    try {
      const isRefine = refineMode && Boolean(activeProject && editorCode.trim())
      const res = await api.enhanceCadPrompt({
        prompt: q,
        design_mode: designMode,
        existing_code: isRefine ? editorCode : '',
        model_key: selectedModel,
      })
      setRawPromptBackup(q)
      setPrompt(res.enhanced_prompt)
      setNotice(
        `Enhanced prompt into a CAD engineering spec locally (${res.model_used}, ${(res.elapsed_ms / 1000).toFixed(1)}s) — tweak anything or click Generate CAD.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Prompt enhancement failed')
    } finally {
      setEnhancing(false)
    }
  }

  const handleGenerate = async (overridePrompt?: string, forceRefine?: boolean) => {
    const q = (overridePrompt ?? prompt).trim()

    if ((creationEngine === 'ai_3d' || Boolean(gen3dRefImage)) && !forceRefine) {
      if (!q && !gen3dRefImage) return
      clearWorkspace(true)
      setGenerating(true)
      setError(null)
      setNotice(null)
      try {
        const built = await api.generateGen3dMesh({
          prompt: q,
          provider: gen3dProvider,
          custom_url: gen3dCustomUrl,
          target_length_mm: gen3dTargetMm,
          with_texture: gen3dTexture,
          hf_token: gen3dHfToken,
          image: gen3dRefImage,
        })
        syncProjectState(built)
        setPrompt('')
        setGen3dRefImage(null)
        if (gen3dImgInputRef.current) gen3dImgInputRef.current.value = ''
        setNotice(
          `Sculpted "${built.title}" via ${built.model_used} (${built.stats.triangles.toLocaleString()} tris, ${fmtDim(built.stats.width_mm, units)}×${fmtDim(built.stats.depth_mm, units)}×${fmtDim(built.stats.height_mm, units)} ${units}) + auto DXF/SVG Blueprints & STL.`,
        )
        setProjects(await api.listCadProjects())
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Studio AI 3D failed')
      } finally {
        setGenerating(false)
      }
      return
    }

    if (!q) return
    const isRefine =
      (forceRefine ?? refineMode) && Boolean(activeProject && editorCode.trim())
    const refineCode = isRefine ? editorCode : ''
    const refineProjectId = isRefine ? activeProject?.id || null : null

    if (!isRefine) {
      // Clear the previous model off screen immediately so new designs never overlap old geometry
      clearWorkspace(true)
    }

    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const built = await api.generateCadFromPrompt({
        prompt: q,
        existing_code: refineCode,
        project_id: refineProjectId,
        model_key: selectedModel,
        design_mode: designMode,
        quality,
        use_vision_critic: useVisionCritic,
        engine_mode: isRefine ? 'brep_llm' : creationEngine,
        gen3d_provider: gen3dProvider,
        gen3d_custom_url: gen3dCustomUrl,
        hf_token: gen3dHfToken,
      })
      syncProjectState(built)
      setPrompt('')
      setRawPromptBackup(null)
      const visNote = built.visual_inspection?.available
        ? ` · Vision QA ${built.visual_inspection.visual_score}/100${built.visual_inspection.auto_repaired ? ' (auto-fixed)' : ''}`
        : ''
      setNotice(
        `${isRefine ? 'Refined' : 'Designed'} "${built.title}" locally (${built.model_used})` +
          (built.generation_ms ? ` in ${(built.generation_ms / 1000).toFixed(1)}s` : '') +
          (built.auto_healed ? ' · critic auto-refined' : '') +
          visNote +
          '.',
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CAD generation failed')
    } finally {
      setGenerating(false)
    }
  }

  const handleVisualInspect = async (autoFix: boolean) => {
    if (!activeProject) return
    setInspectingVisual(true)
    setError(null)
    setNotice(null)
    try {
      const res = await api.visualInspectCad(activeProject.id, autoFix)
      setVisualInspection(res.inspection)
      if (res.repaired && res.project) {
        syncProjectState(res.project)
        setVisualInspection({ ...res.inspection, auto_repaired: true })
        setNotice(
          `Local Vision Critic (${res.inspection.model_used}) scored ${res.inspection.visual_score}/100 and auto-repaired the 3D model!`,
        )
        setProjects(await api.listCadProjects())
      } else {
        setNotice(
          `Visual QA (${res.inspection.model_used || 'gemma-4-12b'}): ${res.inspection.visual_score}/100 — ${res.inspection.summary}`,
        )
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Visual inspection failed')
    } finally {
      setInspectingVisual(false)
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
      setPartNames([])
      setHiddenParts([])
    }
  }

  const handleImportCadFile = async (file: File | null) => {
    if (!file) return
    setImportingFile(true)
    setError(null)
    setNotice(null)
    try {
      const imported = await api.importCadFile(file)
      syncProjectState(imported)
      setNotice(
        `Imported "${file.name}" (${fmtDim(imported.stats.width_mm, units)} × ${fmtDim(imported.stats.depth_mm, units)} × ${fmtDim(imported.stats.height_mm, units)} ${units}).`,
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CAD file import failed')
    } finally {
      setImportingFile(false)
      if (importInputRef.current) importInputRef.current.value = ''
    }
  }

  const handleDirectOp = async (
    op: string,
    extra: Record<string, number | string> = {},
    label?: string,
  ) => {
    if (!activeProject) return
    setApplyingOp(true)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.applyCadDirectOp(activeProject.id, { op, ...extra })
      syncProjectState(updated)
      setNotice(`Applied Direct Op: ${label || op} → saved as new version snapshot.`)
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : `Direct op '${op}' failed`)
    } finally {
      setApplyingOp(false)
    }
  }

  const togglePartVisibility = (name: string) => {
    setHiddenParts((prev) =>
      prev.includes(name) ? prev.filter((p) => p !== name) : [...prev, name],
    )
  }

  const handleSketchExtrude = async (payload: SketchExtrudePayload) => {
    setRebuilding(true)
    setError(null)
    setNotice(null)
    try {
      const built = await api.sketchTo3d(payload)
      syncProjectState(built)
      setNotice(
        `Built "${built.title}" from 2D sketch (${fmtDim(built.stats.width_mm, units)} × ${fmtDim(built.stats.depth_mm, units)} × ${fmtDim(built.stats.height_mm, units)} ${units}) with live STEP + parametric sliders!`,
      )
      setProjects(await api.listCadProjects())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sketch-to-3D build failed')
    } finally {
      setRebuilding(false)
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
                  {kernelStatus?.opencascade_available
                    ? `OpenCASCADE B-Rep v${kernelStatus.build123d_version || '0.14'} · STEP`
                    : 'Parametric 3D + 2D'}
                </span>
              </div>
            </div>
          </div>

          {/* Compact Engineering Options Bar */}
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <input
              ref={importInputRef}
              type="file"
              accept=".step,.stp,.stl,.obj,.glb,.gltf"
              className="hidden"
              onChange={(e) => handleImportCadFile(e.target.files?.[0] || null)}
            />
            <button
              type="button"
              disabled={importingFile}
              onClick={() => importInputRef.current?.click()}
              title="Import external .STEP, .STP, .STL, .OBJ, or .GLB 3D CAD file"
              className="flex items-center gap-1 rounded-lg border border-emerald-400/35 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
            >
              <Upload className="h-3 w-3" />
              {importingFile ? 'Importing...' : 'Import 3D'}
            </button>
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
          {/* Compact Prompt + Engine Switch (Parametric CAD + Vision QA | Open-Source AI Sculpt 3D) */}
          <section className="rounded-xl border border-white/10 bg-[#111625] p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center rounded-lg border border-white/10 bg-[#0b0f1b] p-0.5">
                <button
                  type="button"
                  onClick={() => setCreationEngine('auto')}
                  title="Smart Auto: uses Studio AI 3D (FLUX + Hunyuan3D-2/TRELLIS) when Online for any real-world object, and Unlimited Local OpenCASCADE B-Rep for precision engineering parts or Offline"
                  className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                    creationEngine === 'auto'
                      ? 'bg-emerald-500 text-slate-950'
                      : 'text-slate-300 hover:text-white'
                  }`}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Auto (Best Quality)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreationEngine('ai_3d')
                    setRefineMode(false)
                  }}
                  title="Unlimited Studio AI 3D: Type literally anything (Tesla Roadster, motorcycle, espresso machine, guitar, dragon) or upload a photo -> FLUX + Hunyuan3D-2/TRELLIS -> STL/GLB/DXF/SVG"
                  className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                    creationEngine === 'ai_3d'
                      ? 'bg-fuchsia-500 text-white'
                      : 'text-slate-300 hover:text-white'
                  }`}
                >
                  <Wand2 className="h-3.5 w-3.5" />
                  AI Sculpt 3D (Anything)
                </button>
                <button
                  type="button"
                  onClick={() => setCreationEngine('brep_llm')}
                  title="Unlimited 100% Local OpenCASCADE build123d B-Rep CAD via local LLM + gemma-4-12b Vision QA (never hijacked by presets)"
                  className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                    creationEngine === 'brep_llm'
                      ? 'bg-cyan-500 text-slate-950'
                      : 'text-slate-300 hover:text-white'
                  }`}
                >
                  <Box className="h-3.5 w-3.5" />
                  OpenCASCADE B-Rep (Local)
                </button>
                <button
                  type="button"
                  onClick={() => setCreationEngine('presets')}
                  title="Sub-50ms deterministic parametric presets for vehicles, tools, motors, engines & RC"
                  className={`flex items-center gap-1 rounded-md px-2 py-1 font-semibold transition ${
                    creationEngine === 'presets'
                      ? 'bg-amber-400 text-slate-950'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Cpu className="h-3.5 w-3.5" />
                  Fast Presets
                </button>
              </div>

              {creationEngine === 'brep_llm' || creationEngine === 'presets' ? (
                <label
                  className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/10 bg-[#0c111e] px-2.5 py-1 text-[10.5px] text-slate-300"
                  title="Automatically renders a 4-view 3D contact sheet and asks local gemma-4-12b Vision to inspect & fix spatial bugs"
                >
                  <input
                    type="checkbox"
                    checked={useVisionCritic}
                    onChange={(e) => setUseVisionCritic(e.target.checked)}
                    className="accent-cyan-400"
                  />
                  <ScanEye className="h-3.5 w-3.5 text-cyan-400" />
                  <span>Local Vision QA (gemma-4-12b)</span>
                </label>
              ) : (
                <div className="flex flex-wrap items-center gap-2 text-[10.5px]">
                  <select
                    value={gen3dProvider}
                    onChange={(e) => setGen3dProvider(e.target.value)}
                    className="rounded-lg border border-white/12 bg-[#0c111e] px-2 py-1 text-slate-100 outline-none"
                  >
                    {(gen3dProviders.length > 0
                      ? gen3dProviders
                      : [
                          { id: 'auto_studio', name: 'Auto Studio 3D (FLUX → Hunyuan3D-2 / TRELLIS)' },
                          { id: 'hunyuan3d_2', name: 'Hunyuan3D-2 (Tencent · Fast 500k Tris)' },
                          { id: 'trellis', name: 'TRELLIS (Microsoft MIT · Full PBR Textures)' },
                          { id: 'custom_local', name: 'Private Local / Google Colab GPU Server' },
                        ]
                    ).map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                  {gen3dProvider === 'custom_local' ? (
                    <input
                      type="text"
                      value={gen3dCustomUrl}
                      onChange={(e) => {
                        setGen3dCustomUrl(e.target.value)
                        localStorage.setItem('penelope_gen3d_url', e.target.value)
                      }}
                      placeholder="https://xxxx.gradio.live or http://127.0.0.1:7860"
                      className="w-48 rounded-lg border border-white/12 bg-[#0c111e] px-2 py-1 font-mono text-[10.5px] text-cyan-200 outline-none"
                    />
                  ) : (
                    <input
                      type="password"
                      value={gen3dHfToken}
                      onChange={(e) => {
                        setGen3dHfToken(e.target.value)
                        localStorage.setItem('penelope_hf_token', e.target.value)
                      }}
                      placeholder="Optional HF Token (5x GPU)"
                      title="Optional free HuggingFace token (huggingface.co/settings/tokens) for 5x ZeroGPU quota & full PBR-textured TRELLIS"
                      className="w-48 rounded-lg border border-white/12 bg-[#0c111e] px-2 py-1 font-mono text-[10.5px] text-fuchsia-200 placeholder-slate-500 outline-none"
                    />
                  )}
                  <label className="flex items-center gap-1 text-slate-400">
                    <span>Size:</span>
                    <input
                      type="number"
                      min={20}
                      max={250}
                      step={10}
                      value={gen3dTargetMm}
                      onChange={(e) => setGen3dTargetMm(Math.max(20, Number(e.target.value) || 180))}
                      className="w-14 rounded border border-white/12 bg-[#0c111e] px-1.5 py-0.5 text-right font-mono text-cyan-200 outline-none"
                    />
                    <span>mm</span>
                  </label>
                  <label className="flex cursor-pointer items-center gap-1 text-slate-300">
                    <input
                      type="checkbox"
                      checked={gen3dTexture}
                      onChange={(e) => setGen3dTexture(e.target.checked)}
                      className="accent-fuchsia-400"
                    />
                    <span>PBR Texture</span>
                  </label>
                  <input
                    ref={gen3dImgInputRef}
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={(e) => setGen3dRefImage(e.target.files?.[0] || null)}
                  />
                  <button
                    type="button"
                    onClick={() => gen3dImgInputRef.current?.click()}
                    className={`flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold transition ${
                      gen3dRefImage
                        ? 'border-fuchsia-400/50 bg-fuchsia-500/20 text-fuchsia-200'
                        : 'border-white/12 bg-[#0c111e] text-slate-300 hover:text-white'
                    }`}
                  >
                    <ImageIcon className="h-3 w-3" />
                    {gen3dRefImage ? gen3dRefImage.name.slice(0, 16) : 'Photo → 3D'}
                  </button>
                </div>
              )}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleGenerate()
              }}
              className="flex flex-wrap items-start gap-2"
            >
              <div className="relative min-w-[260px] flex-1">
                <Sparkles className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-cyan-400" />
                <textarea
                  rows={prompt.length > 110 ? 3 : 1}
                  value={prompt}
                  disabled={generating || enhancing}
                  onChange={(e) => {
                    const nextVal = e.target.value
                    setPrompt(nextVal)
                    // When typing a brand-new prompt with Refine OFF, clear the old model off the viewport
                    if (!refineMode && activeProject && nextVal.trim().length > 0) {
                      clearWorkspace(true)
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault()
                      if ((prompt.trim() || gen3dRefImage) && !generating && !enhancing) handleGenerate()
                    }
                  }}
                  placeholder={
                    creationEngine === 'ai_3d' || creationEngine === 'auto'
                      ? 'Say ANYTHING you want (e.g. "Replica Tesla Roadster", "Ducati Panigale V4", "Espresso Machine", "Planetary Gearbox 60mm") or upload Photo → 3D...'
                      : refineMode && activeProject
                        ? `Refine "${activeProject.title}" (e.g. "Add 4 M4 mounting holes and 3mm edge fillets")...`
                        : 'Describe any custom OpenCASCADE B-Rep engineering part or 2D CAD drawing in plain English...'
                  }
                  className="w-full resize-none rounded-lg border border-white/12 bg-[#0b0f1b] py-2 pl-8 pr-3 text-xs leading-relaxed text-slate-100 placeholder-slate-500 outline-none focus:border-cyan-400/60"
                />
              </div>

              {creationEngine !== 'ai_3d' && rawPromptBackup && (
                <button
                  type="button"
                  disabled={generating || enhancing}
                  onClick={() => {
                    setPrompt(rawPromptBackup)
                    setRawPromptBackup(null)
                  }}
                  title="Revert to your original short prompt"
                  className="flex items-center gap-1 rounded-lg border border-white/10 bg-[#151b2d] px-2.5 py-2 text-xs font-medium text-slate-300 transition hover:text-white disabled:opacity-45"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Original
                </button>
              )}

              {creationEngine !== 'ai_3d' && (
                <button
                  type="button"
                  disabled={generating || enhancing || !prompt.trim()}
                  onClick={handleEnhancePrompt}
                  title="Convert casual plain-English description into a precision CAD Studio engineering specification (100% local)"
                  className="flex items-center gap-1.5 rounded-lg border border-violet-400/45 bg-violet-500/18 px-3 py-2 text-xs font-bold text-violet-200 transition hover:border-violet-300/70 hover:bg-violet-500/28 disabled:opacity-45"
                >
                  <Wand2 className={`h-3.5 w-3.5 ${enhancing ? 'animate-spin' : ''}`} />
                  {enhancing ? 'Enhancing...' : 'Enhance'}
                </button>
              )}

              {creationEngine !== 'ai_3d' && (
                <div className="flex items-center rounded-lg border border-white/10 bg-[#0b0f1b] p-0.5 text-xs">
                  <button
                    type="button"
                    disabled={generating || enhancing}
                    onClick={() => {
                      if (activeProject) {
                        clearWorkspace(true)
                        setNotice('Viewport cleared — ready for a brand-new CAD design.')
                      } else {
                        setRefineMode(false)
                      }
                    }}
                    title="Start a brand-new model (clears the current screen)"
                    className={`rounded-md px-2.5 py-1.5 font-semibold transition ${
                      !refineMode
                        ? 'bg-cyan-500/25 text-cyan-200 ring-1 ring-cyan-400/40'
                        : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    New Model
                  </button>
                  {activeProject && (
                    <button
                      type="button"
                      disabled={generating || enhancing}
                      onClick={() => setRefineMode(true)}
                      title="Modify the currently displayed model in place"
                      className={`rounded-md px-2.5 py-1.5 font-semibold transition ${
                        refineMode
                          ? 'bg-amber-500/25 text-amber-200 ring-1 ring-amber-400/50'
                          : 'text-slate-400 hover:text-white'
                      }`}
                    >
                      Refine Model
                    </button>
                  )}
                </div>
              )}

              {activeProject && (
                <button
                  type="button"
                  disabled={generating || enhancing}
                  onClick={() => {
                    clearWorkspace(false)
                    setNotice('Cleared active model from viewport (still available in Saved library).')
                  }}
                  title="Clear current model from the viewport without deleting it from Saved"
                  className="flex items-center gap-1 rounded-lg border border-rose-400/30 bg-rose-500/12 px-2.5 py-2 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/22 disabled:opacity-45"
                >
                  <X className="h-3.5 w-3.5" />
                  Clear Model
                </button>
              )}

              <button
                type="submit"
                disabled={
                  generating ||
                  enhancing ||
                  (creationEngine === 'ai_3d' || Boolean(gen3dRefImage) ? !prompt.trim() && !gen3dRefImage : !prompt.trim())
                }
                className={`flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-bold text-white shadow transition disabled:opacity-45 ${
                  creationEngine === 'ai_3d' || Boolean(gen3dRefImage)
                    ? 'bg-gradient-to-r from-fuchsia-500 to-indigo-500 shadow-fuchsia-500/20 hover:from-fuchsia-400 hover:to-indigo-400'
                    : 'bg-gradient-to-r from-cyan-500 to-indigo-500 shadow-cyan-500/20 hover:from-cyan-400 hover:to-indigo-400'
                }`}
              >
                <Sparkles className={`h-3.5 w-3.5 ${generating ? 'animate-spin' : ''}`} />
                {generating
                  ? creationEngine === 'ai_3d' || Boolean(gen3dRefImage)
                    ? 'Sculpting 3D...'
                    : 'Designing...'
                  : creationEngine === 'ai_3d' || Boolean(gen3dRefImage)
                    ? 'Sculpt 3D Mesh'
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
                        <>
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
                          <button
                            type="button"
                            onClick={() => setViewMode('4view')}
                            className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                              viewMode === '4view'
                                ? 'bg-cyan-500 text-slate-950'
                                : 'text-slate-300 hover:text-white'
                            }`}
                          >
                            <ScanEye className="h-3.5 w-3.5" />
                            4-View QA
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        onClick={() => setViewMode('sketch')}
                        className={`flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold transition ${
                          viewMode === 'sketch'
                            ? 'bg-cyan-500 text-slate-950'
                            : 'text-slate-300 hover:text-white'
                        }`}
                      >
                        <PencilRuler className="h-3.5 w-3.5" />
                        2D Sketch
                      </button>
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

                  {/* 3D Print & CNC Manufacturability (DFM) Readiness Strip */}
                  {activeProject.stats.has_3d && (() => {
                    const st = activeProject.stats as unknown as Record<string, unknown>
                    const printOk = st.print_ready === true || (activeProject.stats.watertight && (activeProject.stats.connected_components ?? 1) === 1)
                    const cncOk = st.cnc_ready === true || (activeProject.stats.watertight && Boolean(activeProject.stats.has_step))
                    const stock = Array.isArray(st.cnc_stock_mm) ? (st.cnc_stock_mm as number[]) : null
                    const ovPct = typeof st.overhang_pct === 'number' ? st.overhang_pct : null
                    const baseMm2 = typeof st.base_contact_mm2 === 'number' ? st.base_contact_mm2 : null
                    return (
                      <div className="mb-2 flex flex-wrap items-center gap-2 rounded-lg border border-white/8 bg-[#0b101d] px-2.5 py-1.5 text-[10.5px]">
                        <span
                          className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-bold ${
                            printOk
                              ? 'bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-400/35'
                              : 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-400/35'
                          }`}
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          {printOk ? '3D Print Ready (.STL)' : 'Print Check Needed'}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-bold ${
                            cncOk
                              ? 'bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-400/35'
                              : 'bg-slate-700/40 text-slate-300 ring-1 ring-white/10'
                          }`}
                        >
                          <Wrench className="h-3 w-3" />
                          {cncOk ? 'CNC / CAM Ready (.STEP)' : 'Mesh Only'}
                        </span>
                        {stock && stock.length === 3 && (
                          <span className="font-mono text-slate-400">
                            Stock: <span className="text-slate-200">{stock[0]}×{stock[1]}×{stock[2]} mm</span>
                          </span>
                        )}
                        {baseMm2 !== null && (
                          <span className="font-mono text-slate-400">
                            Bed Base: <span className="text-slate-200">{baseMm2.toFixed(0)} mm²</span>
                          </span>
                        )}
                        {ovPct !== null && (
                          <span className="font-mono text-slate-400">
                            Overhangs: <span className={ovPct > 20 ? 'text-amber-300' : 'text-emerald-300'}>{ovPct.toFixed(1)}%</span>
                          </span>
                        )}
                      </div>
                    )
                  })()}

                  {/* Fusion 360 Direct Modeling Operations Strip */}
                  {activeProject.stats.has_3d && viewMode === '3d' && (
                    <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-white/8 bg-[#0c111e] px-2.5 py-1.5 text-[10.5px]">
                      <span className="flex items-center gap-1 font-bold uppercase tracking-wider text-cyan-300">
                        <Wrench className="h-3 w-3" />
                        Modify:
                      </span>
                      <label className="flex items-center gap-1 text-slate-400" title="Fillet radius / Chamfer / Shell wall (mm)">
                        <span>mm:</span>
                        <input
                          type="number"
                          min={0.3}
                          max={25}
                          step={0.5}
                          value={opValue}
                          onChange={(e) => setOpValue(Math.max(0.3, Number(e.target.value) || 1.5))}
                          className="w-12 rounded border border-white/12 bg-[#151c30] px-1 py-0.5 text-right font-mono text-[10.5px] text-cyan-200 outline-none"
                        />
                      </label>
                      {(
                        [
                          { label: 'Fillet', op: 'fillet', extra: { radius: opValue } },
                          { label: 'Chamfer', op: 'chamfer', extra: { length: opValue } },
                          { label: 'Shell', op: 'shell', extra: { thickness: opValue } },
                          { label: 'Mirror X', op: 'mirror', extra: { axis: 'x' } },
                          { label: 'Scale +15%', op: 'scale', extra: { factor: 1.15 } },
                          {
                            label: 'Linear ×2',
                            op: 'linear_pattern',
                            extra: {
                              count: 2,
                              dx: Math.round(Math.max(activeProject.stats.width_mm * 1.15, 30)),
                            },
                          },
                          {
                            label: 'Radial ×4',
                            op: 'circular_pattern',
                            extra: { count: 4 },
                          },
                          {
                            label: 'Center Bore',
                            op: 'bore',
                            extra: { radius: Math.max(opValue * 2, 3.0) },
                          },
                        ] as const
                      ).map((item) => (
                        <button
                          key={item.label}
                          type="button"
                          disabled={applyingOp || generating}
                          onClick={() => handleDirectOp(item.op, item.extra, item.label)}
                          className="rounded-md border border-white/10 bg-[#151c30] px-2 py-0.5 font-medium text-slate-200 transition hover:border-cyan-400/50 hover:bg-cyan-500/15 hover:text-cyan-200 disabled:opacity-45"
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>
                  )}

                  {/* Hybrid Click-to-Edit Placement Bar (Non-destructive tow hooks, tabs, bosses, holes & flat cuts) */}
                  {activeProject.stats.has_3d && viewMode === '3d' && (pickMode || pickedPoint) && (
                    <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-fuchsia-400/35 bg-fuchsia-500/10 px-2.5 py-1.5 text-[10.5px]">
                      <span className="flex items-center gap-1 font-bold text-fuchsia-200">
                        <Crosshair className="h-3.5 w-3.5 text-fuchsia-400" />
                        CLICK-TO-EDIT:
                      </span>
                      {pickedPoint ? (
                        <span className="rounded bg-black/40 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                          ({pickedPoint.x}, {pickedPoint.y}, {pickedPoint.z}) mm
                        </span>
                      ) : (
                        <span className="text-fuchsia-200/80">
                          Click anywhere on the 3D surface (e.g. rear bumper) to pin a point…
                        </span>
                      )}
                      <label className="flex items-center gap-1 text-slate-300">
                        <span>Size:</span>
                        <input
                          type="number"
                          min={2}
                          max={50}
                          step={1}
                          value={attachSizeMm}
                          onChange={(e) => setAttachSizeMm(Math.max(2, Number(e.target.value) || 12))}
                          className="w-12 rounded border border-white/15 bg-[#12182b] px-1.5 py-0.5 font-mono text-[10px] text-cyan-200 outline-none"
                        />
                        <span>mm</span>
                      </label>
                      <select
                        value={attachMat}
                        onChange={(e) => setAttachMat(e.target.value)}
                        className="rounded border border-white/15 bg-[#12182b] px-1.5 py-0.5 text-[10px] text-slate-200 outline-none"
                      >
                        <option value="paint_red">Red</option>
                        <option value="chrome">Chrome</option>
                        <option value="steel">Steel</option>
                        <option value="anodized_black">Black</option>
                        <option value="brass">Brass</option>
                        <option value="alloy">Aluminum</option>
                      </select>
                      {(
                        [
                          { id: 'tow_hook', label: '+ Tow Hook' },
                          { id: 'mounting_tab', label: '+ Tab' },
                          { id: 'boss', label: '+ Boss' },
                          { id: 'hole', label: '- Drill Hole' },
                          { id: 'slice_bottom', label: '- Flat Base' },
                        ] as const
                      ).map((f) => (
                        <button
                          key={f.id}
                          type="button"
                          disabled={attachingFeature || (f.id !== 'slice_bottom' && !pickedPoint)}
                          onClick={() => handleAttachFeature(f.id)}
                          className="rounded-md border border-fuchsia-400/40 bg-[#1a1330] px-2 py-0.5 font-semibold text-fuchsia-100 transition hover:bg-fuchsia-500/30 disabled:opacity-40"
                        >
                          {attachingFeature ? 'Fusing...' : f.label}
                        </button>
                      ))}
                      <button
                        type="button"
                        onClick={() => {
                          setPickMode(false)
                          setPickedPoint(null)
                        }}
                        className="ml-auto rounded p-0.5 text-slate-400 hover:text-white"
                        title="Close Click-to-Edit"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}

                  {/* Active Canvas */}
                  {viewMode === '3d' && activeProject.stats.has_3d ? (
                    <CadViewport3D
                      key={activeProject.id}
                      stlUrl={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/stl`}
                      glbUrl={
                        activeProject.exports.includes('glb')
                          ? `/api/cad/projects/${encodeURIComponent(activeProject.id)}/export/glb`
                          : null
                      }
                      reloadKey={reloadNonce}
                      title={activeProject.title}
                      units={units}
                      hiddenParts={hiddenParts}
                      onPartsDetected={(detected) => {
                        if (detected.length > 0) setPartNames(detected)
                      }}
                      pickMode={pickMode}
                      onTogglePickMode={() => setPickMode((v) => !v)}
                      onSurfacePick={(pt) => setPickedPoint(pt)}
                    />
                  ) : viewMode === '4view' && activeProject.stats.has_3d ? (
                    <div className="flex flex-col gap-2 rounded-xl border border-cyan-500/25 bg-[#080d19] p-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <div className="flex items-center gap-2">
                          <ScanEye className="h-4 w-4 text-cyan-400" />
                          <span className="font-bold text-slate-100">
                            4-Angle Engineering Render &amp; Local Vision QA
                          </span>
                          {visualInspection?.available && (
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                visualInspection.visual_score >= 78
                                  ? 'bg-emerald-500/20 text-emerald-300'
                                  : 'bg-amber-500/20 text-amber-200'
                              }`}
                            >
                              {visualInspection.visual_score}/100
                              {visualInspection.auto_repaired ? ' · Auto-Fixed' : ''}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={inspectingVisual || generating}
                            onClick={() => handleVisualInspect(false)}
                            className="rounded-lg border border-cyan-400/35 bg-cyan-500/15 px-2.5 py-1 text-[10.5px] font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-45"
                          >
                            {inspectingVisual ? 'Inspecting...' : 'Inspect (gemma-4-12b)'}
                          </button>
                          <button
                            type="button"
                            disabled={inspectingVisual || generating}
                            onClick={() => handleVisualInspect(true)}
                            className="rounded-lg bg-amber-500 px-2.5 py-1 text-[10.5px] font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-45"
                          >
                            {inspectingVisual ? 'Fixing...' : 'Inspect & Auto-Fix'}
                          </button>
                        </div>
                      </div>
                      <img
                        src={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/render-4view?t=${reloadNonce}`}
                        alt="4-View CAD Engineering Render"
                        className="h-[395px] w-full rounded-lg border border-white/10 bg-[#050912] object-contain"
                      />
                      {visualInspection?.available && (
                        <div className="rounded-lg border border-white/10 bg-[#0d1324] px-3 py-2 text-[11px] text-slate-300">
                          <div className="font-semibold text-slate-100">
                            Verdict ({visualInspection.model_used}): {visualInspection.summary}
                          </div>
                          {visualInspection.defects.length > 0 && (
                            <ul className="mt-1 list-disc pl-4 text-[10.5px] text-amber-200">
                              {visualInspection.defects.map((d, i) => (
                                <li key={i}>{d}</li>
                              ))}
                            </ul>
                          )}
                        </div>
                      )}
                    </div>
                  ) : generating ? (
                <div className="flex min-h-[475px] flex-col items-center justify-center gap-3 rounded-xl border border-cyan-500/20 bg-[#070b14] text-center">
                  <Box className="h-10 w-10 animate-spin text-cyan-400" />
                  <h3 className="text-sm font-bold text-slate-100">
                    Designing Your New 3D CAD Model Locally...
                  </h3>
                  <p className="max-w-md text-xs text-slate-400">
                    Compiling parametric OpenCASCADE B-Rep + watertight STL/GLB/STEP geometry on
                    your local GPU. Previous model cleared so the new design renders cleanly.
                  </p>
                </div>
              ) : viewMode === 'sketch' ? (
                    <CadSketcher2D onExtrude={handleSketchExtrude} busy={rebuilding} />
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
                      {desktopApps.filter((a) => a.installed).length > 0 && (
                        <>
                          <span className="ml-1 font-semibold text-slate-400">Send To:</span>
                          {desktopApps
                            .filter((a) => a.installed)
                            .map((app) => (
                              <button
                                key={app.id}
                                type="button"
                                disabled={launchingApp !== null}
                                onClick={() => handleOpenInDesktopApp(app.id)}
                                title={`${app.role} (.${app.format.toUpperCase()})`}
                                className="flex items-center gap-1 rounded-lg border border-emerald-400/35 bg-emerald-500/12 px-2 py-1 text-[10.5px] font-semibold text-emerald-200 transition hover:border-emerald-300/60 hover:bg-emerald-500/25 disabled:opacity-45"
                              >
                                <ExternalLink className="h-3 w-3 text-emerald-300" />
                                {launchingApp === app.id
                                  ? 'Opening...'
                                  : app.id === 'explorer'
                                    ? app.name
                                    : `${app.name} (.${app.format.toUpperCase()})`}
                              </button>
                            ))}
                        </>
                      )}
                    </div>

                    {activeProject.stats.has_3d && (() => {
                      const activeMat =
                        materials.find((m) => m.id === selectedMaterialId) || materials[0]
                      const massG =
                        (activeMat && activeProject.stats.material_masses_g?.[activeMat.id]) ??
                        activeProject.stats.pla_grams ??
                        0
                      const matCost =
                        activeMat && massG > 0
                          ? (massG / 1000) * activeMat.cost_per_kg
                          : activeProject.stats.est_cost_usd ?? 0
                      const com = activeProject.stats.center_of_mass_mm
                      return (
                        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-white/8 bg-[#0c111e] px-2.5 py-1 text-[10.5px] text-slate-300">
                          <Scale className="h-3.5 w-3.5 text-cyan-400" />
                          {materials.length > 0 && (
                            <select
                              value={selectedMaterialId}
                              onChange={(e) => setSelectedMaterialId(e.target.value)}
                              title="Engineering Material for Mass, Cost & Yield Analysis"
                              className="rounded border border-white/12 bg-[#141b2e] px-1.5 py-0.5 text-[10.5px] font-semibold text-cyan-200 outline-none"
                            >
                              {materials.map((m) => (
                                <option key={m.id} value={m.id}>
                                  {m.name}
                                </option>
                              ))}
                            </select>
                          )}
                          <span>
                            Mass:{' '}
                            <strong className="text-slate-100">
                              {massG >= 1000
                                ? `${(massG / 1000).toFixed(2)} kg`
                                : `${massG.toFixed(1)} g`}
                            </strong>
                          </span>
                          <span className="text-slate-600">·</span>
                          <span>
                            Est: <strong className="text-slate-100">${matCost.toFixed(2)}</strong>
                          </span>
                          {activeMat && (
                            <>
                              <span className="text-slate-600">·</span>
                              <span className="text-slate-400">
                                Yield <strong className="text-slate-200">{activeMat.yield_mpa} MPa</strong>
                              </span>
                            </>
                          )}
                          {com && (
                            <>
                              <span className="text-slate-600">·</span>
                              <span className="font-mono text-[10px] text-slate-400" title="Center of Mass (mm)">
                                CoM [{com[0].toFixed(1)}, {com[1].toFixed(1)}, {com[2].toFixed(1)}]
                              </span>
                            </>
                          )}
                          {activeProject.stats.est_print_min ? (
                            <>
                              <span className="text-slate-600">·</span>
                              <span className="flex items-center gap-1">
                                <Clock className="h-3 w-3 text-sky-400" />
                                {fmtPrintTime(activeProject.stats.est_print_min)}
                              </span>
                            </>
                          ) : null}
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
                      )
                    })()}
                  </div>
                </>
              ) : generating ? (
                <div className="flex min-h-[475px] flex-col items-center justify-center gap-3 rounded-xl border border-cyan-500/20 bg-[#070b14] text-center">
                  <Box className="h-10 w-10 animate-spin text-cyan-400" />
                  <h3 className="text-sm font-bold text-slate-100">
                    Designing Your New 3D CAD Model Locally...
                  </h3>
                  <p className="max-w-md text-xs text-slate-400">
                    Compiling parametric OpenCASCADE B-Rep + watertight STL/GLB/STEP geometry on
                    your local GPU. Previous model cleared so the new design renders cleanly.
                  </p>
                </div>
              ) : viewMode === 'sketch' ? (
                <CadSketcher2D onExtrude={handleSketchExtrude} busy={rebuilding} />
              ) : (
                <div className="flex min-h-[455px] flex-col items-center justify-center gap-3 text-center">
                  <Layers className="h-11 w-11 text-cyan-500/40" />
                  <h3 className="text-sm font-semibold text-slate-200">
                    Start Designing Local 3D Models &amp; 2D CAD Drawings
                  </h3>
                  <p className="max-w-md text-xs text-slate-400">
                    Describe any part above, sketch profiles in 2D to extrude/revolve, import a
                    `.STEP` / `.STL`, or pick one of the 8 built-in parametric templates.
                  </p>
                  <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
                    <button
                      onClick={() => handleLoadTemplate('toy_car')}
                      disabled={generating}
                      className="flex items-center gap-1.5 rounded-xl bg-cyan-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-cyan-400"
                    >
                      <Box className="h-4 w-4" />
                      Load 140mm Parametric Sports Car
                    </button>
                    <button
                      onClick={() => setViewMode('sketch')}
                      className="flex items-center gap-1.5 rounded-xl border border-cyan-400/40 bg-cyan-500/15 px-4 py-2 text-xs font-bold text-cyan-200 hover:bg-cyan-500/25"
                    >
                      <PencilRuler className="h-4 w-4" />
                      Open 2D Parametric Sketcher
                    </button>
                  </div>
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
                {/* TAB 1: LIVE PARAMETRIC SLIDERS + PART VISIBILITY TREE */}
                {inspectorTab === 'params' && (
                  <div className="space-y-3">
                    {/* FLUX Studio Reference Photo preview when generated via Studio AI 3D */}
                    {(activeProject?.stats as Record<string, unknown> | undefined)?.has_ref_image === true && activeProject && (
                      <div className="rounded-lg border border-fuchsia-400/25 bg-[#0c101c] p-2">
                        <div className="mb-1.5 flex items-center justify-between">
                          <span className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider text-fuchsia-300">
                            <ImageIcon className="h-3 w-3" />
                            Studio AI Reference
                          </span>
                          <span className="text-[10px] text-slate-400">FLUX → 3D Mesh</span>
                        </div>
                        <img
                          src={`/api/cad/projects/${encodeURIComponent(activeProject.id)}/ref-image?t=${reloadNonce}`}
                          alt="Studio AI Reference"
                          className="w-full rounded border border-white/10 bg-white object-contain"
                        />
                      </div>
                    )}

                    {/* Fusion-style Part & Body Visibility Tree */}
                    {activeProject?.stats.has_3d && partNames.length > 0 && (
                      <div className="rounded-lg border border-white/8 bg-[#0c101c] p-2">
                        <div className="mb-1.5 flex items-center justify-between">
                          <span className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider text-cyan-300">
                            <Layers className="h-3 w-3" />
                            Bodies / Parts ({partNames.length})
                          </span>
                          {hiddenParts.length > 0 && (
                            <button
                              type="button"
                              onClick={() => setHiddenParts([])}
                              className="text-[10px] font-semibold text-cyan-300 hover:text-cyan-200"
                            >
                              Show All
                            </button>
                          )}
                        </div>
                        <div className="space-y-1">
                          {partNames.map((pname) => {
                            const isHidden = hiddenParts.includes(pname)
                            return (
                              <button
                                key={pname}
                                type="button"
                                onClick={() => togglePartVisibility(pname)}
                                className={`flex w-full items-center justify-between rounded-md px-2 py-1 text-[11px] transition ${
                                  isHidden
                                    ? 'bg-white/3 text-slate-500 line-through'
                                    : 'bg-[#141a2c] text-slate-200 hover:bg-[#1a2238]'
                                }`}
                              >
                                <span className="truncate font-mono">{pname}</span>
                                {isHidden ? (
                                  <EyeOff className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                                ) : (
                                  <Eye className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                                )}
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    )}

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
