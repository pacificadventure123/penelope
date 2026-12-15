import { useRef, useState } from 'react'
import {
  Box,
  Circle,
  Hexagon,
  Minus,
  Plus,
  RotateCcw,
  Square,
  Trash2,
} from 'lucide-react'

export type SketchShape =
  | { id: string; type: 'rect'; x: number; y: number; w: number; h: number; mode: 'add' | 'cut' }
  | { id: string; type: 'circle'; cx: number; cy: number; r: number; mode: 'add' | 'cut' }
  | {
      id: string
      type: 'polygon'
      cx: number
      cy: number
      r: number
      sides: number
      mode: 'add' | 'cut'
    }
  | {
      id: string
      type: 'slot'
      cx: number
      cy: number
      length: number
      width: number
      mode: 'add' | 'cut'
    }

export interface SketchExtrudePayload {
  title: string
  plane: 'XY' | 'XZ' | 'YZ'
  operation: 'extrude' | 'revolve'
  depth: number
  bevel: number
  shapes: Array<Record<string, unknown>>
}

interface CadSketcher2DProps {
  onExtrude: (payload: SketchExtrudePayload) => Promise<void> | void
  busy?: boolean
}

const DEFAULT_SHAPES: SketchShape[] = [
  { id: 's1', type: 'rect', x: -40, y: -25, w: 80, h: 50, mode: 'add' },
  { id: 's2', type: 'circle', cx: 0, cy: 0, r: 10, mode: 'cut' },
  { id: 's3', type: 'circle', cx: -30, cy: -15, r: 3.5, mode: 'cut' },
  { id: 's4', type: 'circle', cx: 30, cy: -15, r: 3.5, mode: 'cut' },
  { id: 's5', type: 'circle', cx: -30, cy: 15, r: 3.5, mode: 'cut' },
  { id: 's6', type: 'circle', cx: 30, cy: 15, r: 3.5, mode: 'cut' },
]

// SVG viewport maps mm coords X in [-100, 100], Y in [-70, 70] (CAD +Y up -> SVG -Y)
const VIEW_W = 200
const VIEW_H = 140
const HALF_W = VIEW_W / 2
const HALF_H = VIEW_H / 2

function polygonPointsSvg(cx: number, cy: number, r: number, sides: number): string {
  const pts: string[] = []
  for (let i = 0; i < sides; i++) {
    const a = (2 * Math.PI * i) / sides
    pts.push(`${(cx + r * Math.cos(a)).toFixed(2)},${(-(cy + r * Math.sin(a))).toFixed(2)}`)
  }
  return pts.join(' ')
}

export function CadSketcher2D({ onExtrude, busy = false }: CadSketcher2DProps) {
  const svgRef = useRef<SVGSVGElement | null>(null)
  const [title, setTitle] = useState('Custom CNC Mounting Plate')
  const [plane, setPlane] = useState<'XY' | 'XZ' | 'YZ'>('XY')
  const [operation, setOperation] = useState<'extrude' | 'revolve'>('extrude')
  const [depth, setDepth] = useState<number>(14)
  const [bevel, setBevel] = useState<number>(1.5)
  const [tool, setTool] = useState<'rect' | 'circle' | 'polygon' | 'slot'>('rect')
  const [drawMode, setDrawMode] = useState<'add' | 'cut'>('add')
  const [polySides, setPolySides] = useState<number>(6)
  const [snapGrid, setSnapGrid] = useState<boolean>(true)
  const [shapes, setShapes] = useState<SketchShape[]>(DEFAULT_SHAPES)

  const [cursorMm, setCursorMm] = useState<[number, number]>([0, 0])
  const [dragStart, setDragStart] = useState<[number, number] | null>(null)
  const [draftShape, setDraftShape] = useState<SketchShape | null>(null)

  const snap = (v: number) => (snapGrid ? Math.round(v / 5) * 5 : Math.round(v * 2) / 2)

  const clientToMm = (clientX: number, clientY: number): [number, number] => {
    const el = svgRef.current
    if (!el) return [0, 0]
    const rect = el.getBoundingClientRect()
    const nx = (clientX - rect.left) / Math.max(rect.width, 1)
    const ny = (clientY - rect.top) / Math.max(rect.height, 1)
    const xMm = snap(nx * VIEW_W - HALF_W)
    const yMm = snap(HALF_H - ny * VIEW_H)
    return [xMm, yMm]
  }

  const buildDraft = (
    p0: [number, number],
    p1: [number, number],
  ): SketchShape | null => {
    const id = `draft`
    if (tool === 'rect') {
      const x = Math.min(p0[0], p1[0])
      const y = Math.min(p0[1], p1[1])
      const w = Math.abs(p1[0] - p0[0])
      const h = Math.abs(p1[1] - p0[1])
      if (w < 2 || h < 2) return null
      return { id, type: 'rect', x, y, w, h, mode: drawMode }
    }
    if (tool === 'circle') {
      const r = Math.hypot(p1[0] - p0[0], p1[1] - p0[1])
      if (r < 2) return null
      return { id, type: 'circle', cx: p0[0], cy: p0[1], r: Math.round(r * 2) / 2, mode: drawMode }
    }
    if (tool === 'polygon') {
      const r = Math.hypot(p1[0] - p0[0], p1[1] - p0[1])
      if (r < 3) return null
      return {
        id,
        type: 'polygon',
        cx: p0[0],
        cy: p0[1],
        r: Math.round(r * 2) / 2,
        sides: polySides,
        mode: drawMode,
      }
    }
    const len = Math.max(Math.abs(p1[0] - p0[0]) * 2, 10)
    const wid = Math.max(Math.min(Math.abs(p1[1] - p0[1]) * 2, len * 0.7), 6)
    return { id, type: 'slot', cx: p0[0], cy: p0[1], length: len, width: wid, mode: drawMode }
  }

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    const pt = clientToMm(e.clientX, e.clientY)
    setDragStart(pt)
    setDraftShape(null)
  }

  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const pt = clientToMm(e.clientX, e.clientY)
    setCursorMm(pt)
    if (dragStart) {
      setDraftShape(buildDraft(dragStart, pt))
    }
  }

  const onPointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragStart) return
    const pt = clientToMm(e.clientX, e.clientY)
    const finalShape = buildDraft(dragStart, pt)
    if (finalShape) {
      setShapes((prev) => [...prev, { ...finalShape, id: `sh_${Date.now()}_${prev.length}` }])
    }
    setDragStart(null)
    setDraftShape(null)
  }

  const loadPreset = (preset: 'flange' | 'hex_spacer' | 'pulley') => {
    if (preset === 'flange') {
      setTitle('Custom CNC Mounting Plate')
      setOperation('extrude')
      setDepth(14)
      setBevel(1.5)
      setShapes(DEFAULT_SHAPES)
    } else if (preset === 'hex_spacer') {
      setTitle('Hexagonal Locking Hub')
      setOperation('extrude')
      setDepth(18)
      setBevel(1.2)
      setShapes([
        { id: 'h1', type: 'polygon', cx: 0, cy: 0, r: 30, sides: 6, mode: 'add' },
        { id: 'h2', type: 'circle', cx: 0, cy: 0, r: 11, mode: 'cut' },
      ])
    } else {
      setTitle('Revolved Stepped Pulley')
      setOperation('revolve')
      setDepth(24)
      setBevel(0.8)
      setShapes([
        { id: 'p1', type: 'rect', x: 8, y: 0, w: 22, h: 12, mode: 'add' },
        { id: 'p2', type: 'rect', x: 8, y: 12, w: 14, h: 16, mode: 'add' },
      ])
    }
  }

  const handleSubmitExtrude = () => {
    if (shapes.length === 0) return
    onExtrude({
      title: title.trim() || '2D Sketch Solid',
      plane,
      operation,
      depth,
      bevel,
      shapes: shapes.map(({ id: _id, ...rest }) => rest),
    })
  }

  const renderShapeSvg = (sh: SketchShape, isDraft = false) => {
    const isCut = sh.mode === 'cut'
    const fill = isCut ? 'rgba(244, 63, 94, 0.14)' : 'rgba(34, 211, 238, 0.20)'
    const stroke = isCut ? '#fb7185' : '#22d3ee'
    const dash = isCut ? '3,2' : isDraft ? '2,2' : undefined

    if (sh.type === 'rect') {
      const svgY = -(sh.y + sh.h)
      return (
        <g key={sh.id}>
          <rect
            x={sh.x}
            y={svgY}
            width={sh.w}
            height={sh.h}
            fill={fill}
            stroke={stroke}
            strokeWidth={0.9}
            strokeDasharray={dash}
          />
          <text
            x={sh.x + sh.w / 2}
            y={svgY - 2}
            fill={stroke}
            fontSize={4.2}
            textAnchor="middle"
            fontFamily="monospace"
          >
            {sh.w.toFixed(0)}×{sh.h.toFixed(0)}mm
          </text>
        </g>
      )
    }
    if (sh.type === 'circle') {
      return (
        <g key={sh.id}>
          <circle
            cx={sh.cx}
            cy={-sh.cy}
            r={sh.r}
            fill={fill}
            stroke={stroke}
            strokeWidth={0.9}
            strokeDasharray={dash}
          />
          <text
            x={sh.cx}
            y={-sh.cy - sh.r - 1.8}
            fill={stroke}
            fontSize={4.0}
            textAnchor="middle"
            fontFamily="monospace"
          >
            Ø{(sh.r * 2).toFixed(0)}
          </text>
        </g>
      )
    }
    if (sh.type === 'polygon') {
      return (
        <g key={sh.id}>
          <polygon
            points={polygonPointsSvg(sh.cx, sh.cy, sh.r, sh.sides)}
            fill={fill}
            stroke={stroke}
            strokeWidth={0.9}
            strokeDasharray={dash}
          />
          <text
            x={sh.cx}
            y={-sh.cy - sh.r - 1.8}
            fill={stroke}
            fontSize={4.0}
            textAnchor="middle"
            fontFamily="monospace"
          >
            {sh.sides}-gon R{sh.r.toFixed(0)}
          </text>
        </g>
      )
    }
    const r = sh.width / 2
    return (
      <g key={sh.id}>
        <rect
          x={sh.cx - sh.length / 2}
          y={-(sh.cy + r)}
          width={sh.length}
          height={sh.width}
          rx={r}
          ry={r}
          fill={fill}
          stroke={stroke}
          strokeWidth={0.9}
          strokeDasharray={dash}
        />
      </g>
    )
  }

  const gridLinesX: number[] = []
  for (let x = -HALF_W; x <= HALF_W; x += 10) gridLinesX.push(x)
  const gridLinesY: number[] = []
  for (let y = -HALF_H; y <= HALF_H; y += 10) gridLinesY.push(y)

  return (
    <div className="flex flex-col gap-2 rounded-xl border border-cyan-500/25 bg-[#080d19] p-3">
      {/* Top Sketcher Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="w-44 rounded-lg border border-white/12 bg-[#0f1628] px-2 py-1 text-[11px] font-semibold text-slate-100 outline-none focus:border-cyan-400/50"
            placeholder="Sketch Part Name"
          />

          {/* Drawing Tools */}
          <div className="flex items-center rounded-lg border border-white/10 bg-[#0f1628] p-0.5">
            {(
              [
                { id: 'rect', label: 'Rect', icon: Square },
                { id: 'circle', label: 'Circle', icon: Circle },
                { id: 'polygon', label: 'Poly', icon: Hexagon },
                { id: 'slot', label: 'Slot', icon: Minus },
              ] as const
            ).map((t) => {
              const Icon = t.icon
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTool(t.id)}
                  className={`flex items-center gap-1 rounded-md px-2 py-1 text-[10.5px] font-semibold transition ${
                    tool === t.id
                      ? 'bg-cyan-500 text-slate-950'
                      : 'text-slate-300 hover:bg-white/10'
                  }`}
                >
                  <Icon className="h-3 w-3" />
                  {t.label}
                </button>
              )
            })}
          </div>

          {tool === 'polygon' && (
            <select
              value={polySides}
              onChange={(e) => setPolySides(Number(e.target.value))}
              className="rounded-lg border border-white/10 bg-[#0f1628] px-1.5 py-1 text-[10.5px] text-slate-200 outline-none"
            >
              {[3, 4, 5, 6, 8, 10].map((s) => (
                <option key={s} value={s}>
                  {s} sides
                </option>
              ))}
            </select>
          )}

          {/* Add vs Cut Mode */}
          <div className="flex items-center rounded-lg border border-white/10 bg-[#0f1628] p-0.5">
            <button
              type="button"
              onClick={() => setDrawMode('add')}
              className={`flex items-center gap-1 rounded px-2 py-1 text-[10.5px] font-bold transition ${
                drawMode === 'add'
                  ? 'bg-cyan-500/30 text-cyan-200 ring-1 ring-cyan-400/50'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <Plus className="h-3 w-3" />
              Add Solid
            </button>
            <button
              type="button"
              onClick={() => setDrawMode('cut')}
              className={`flex items-center gap-1 rounded px-2 py-1 text-[10.5px] font-bold transition ${
                drawMode === 'cut'
                  ? 'bg-rose-500/30 text-rose-200 ring-1 ring-rose-400/50'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <Minus className="h-3 w-3" />
              Cut Hole
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSnapGrid((v) => !v)}
            className={`rounded-md border px-2 py-1 text-[10px] font-semibold ${
              snapGrid
                ? 'border-cyan-400/40 bg-cyan-500/15 text-cyan-200'
                : 'border-white/10 bg-[#0f1628] text-slate-400'
            }`}
          >
            Snap 5mm
          </button>
          <button
            type="button"
            onClick={() => setShapes((prev) => prev.slice(0, -1))}
            disabled={shapes.length === 0}
            className="flex items-center gap-1 rounded-md border border-white/10 bg-[#0f1628] px-2 py-1 text-[10px] text-slate-300 hover:text-white disabled:opacity-40"
          >
            <RotateCcw className="h-3 w-3" />
            Undo
          </button>
          <button
            type="button"
            onClick={() => setShapes([])}
            disabled={shapes.length === 0}
            className="flex items-center gap-1 rounded-md border border-white/10 bg-[#0f1628] px-2 py-1 text-[10px] text-rose-300 hover:bg-rose-500/15 disabled:opacity-40"
          >
            <Trash2 className="h-3 w-3" />
            Clear
          </button>
        </div>
      </div>

      {/* Main Interactive SVG Millimeter Sketch Canvas */}
      <div className="relative overflow-hidden rounded-lg border border-cyan-500/20 bg-[#050a14]">
        <svg
          ref={svgRef}
          viewBox={`${-HALF_W} ${-HALF_H} ${VIEW_W} ${VIEW_H}`}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          className="h-[345px] w-full cursor-crosshair select-none"
        >
          {/* Millimeter Blueprint Grid */}
          {gridLinesX.map((gx) => (
            <line
              key={`gx_${gx}`}
              x1={gx}
              y1={-HALF_H}
              x2={gx}
              y2={HALF_H}
              stroke={gx === 0 ? '#38bdf8' : '#112240'}
              strokeWidth={gx === 0 ? 0.6 : 0.35}
              strokeOpacity={gx === 0 ? 0.65 : 0.8}
            />
          ))}
          {gridLinesY.map((gy) => (
            <line
              key={`gy_${gy}`}
              x1={-HALF_W}
              y1={gy}
              x2={HALF_W}
              y2={gy}
              stroke={gy === 0 ? '#38bdf8' : '#112240'}
              strokeWidth={gy === 0 ? 0.6 : 0.35}
              strokeOpacity={gy === 0 ? 0.65 : 0.8}
            />
          ))}

          {/* Origin marker */}
          <circle cx={0} cy={0} r={1.6} fill="#38bdf8" />
          <text x={3} y={-2} fill="#38bdf8" fontSize={3.6} fontFamily="monospace">
            (0,0)
          </text>

          {/* Drawn Shapes */}
          {shapes.map((sh) => renderShapeSvg(sh))}
          {draftShape && renderShapeSvg(draftShape, true)}
        </svg>

        {/* Bottom-Left Live Cursor Coordinate HUD */}
        <div className="pointer-events-none absolute bottom-2 left-2 rounded bg-[#0c1324]/90 px-2 py-0.5 font-mono text-[10px] text-cyan-200">
          X: {cursorMm[0].toFixed(1)} mm · Y: {cursorMm[1].toFixed(1)} mm · Click &amp; drag to draw
        </div>

        {/* Top-Right Quick Sketch Presets */}
        <div className="absolute right-2 top-2 flex items-center gap-1 text-[10px]">
          <button
            type="button"
            onClick={() => loadPreset('flange')}
            className="rounded border border-white/12 bg-[#0d1426]/90 px-2 py-0.5 text-slate-300 hover:border-cyan-400/50 hover:text-cyan-200"
          >
            Flange
          </button>
          <button
            type="button"
            onClick={() => loadPreset('hex_spacer')}
            className="rounded border border-white/12 bg-[#0d1426]/90 px-2 py-0.5 text-slate-300 hover:border-cyan-400/50 hover:text-cyan-200"
          >
            Hex Hub
          </button>
          <button
            type="button"
            onClick={() => loadPreset('pulley')}
            className="rounded border border-white/12 bg-[#0d1426]/90 px-2 py-0.5 text-slate-300 hover:border-cyan-400/50 hover:text-cyan-200"
          >
            Revolve Pulley
          </button>
        </div>
      </div>

      {/* Bottom Extrude / Revolve Feature Parameters + Extrude to 3D Action */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1 text-slate-400">
            <span>Plane:</span>
            <select
              value={plane}
              onChange={(e) => setPlane(e.target.value as 'XY' | 'XZ' | 'YZ')}
              className="rounded border border-white/12 bg-[#0f1628] px-1.5 py-1 font-mono text-[11px] text-slate-100 outline-none"
            >
              <option value="XY">XY (Top)</option>
              <option value="XZ">XZ (Front)</option>
              <option value="YZ">YZ (Side)</option>
            </select>
          </label>

          <label className="flex items-center gap-1 text-slate-400">
            <span>Op:</span>
            <select
              value={operation}
              onChange={(e) => setOperation(e.target.value as 'extrude' | 'revolve')}
              className="rounded border border-white/12 bg-[#0f1628] px-1.5 py-1 text-[11px] text-slate-100 outline-none"
            >
              <option value="extrude">Extrude Solid</option>
              <option value="revolve">Revolve 360° (Lathe)</option>
            </select>
          </label>

          {operation === 'extrude' && (
            <label className="flex items-center gap-1 text-slate-400">
              <span>Depth (mm):</span>
              <input
                type="number"
                min={1}
                max={300}
                step={1}
                value={depth}
                onChange={(e) => setDepth(Math.max(1, Number(e.target.value) || 10))}
                className="w-16 rounded border border-white/12 bg-[#0f1628] px-1.5 py-1 text-right font-mono text-[11px] text-cyan-200 outline-none"
              />
            </label>
          )}

          <label className="flex items-center gap-1 text-slate-400">
            <span>Fillet (mm):</span>
            <input
              type="number"
              min={0}
              max={15}
              step={0.5}
              value={bevel}
              onChange={(e) => setBevel(Math.max(0, Number(e.target.value) || 0))}
              className="w-14 rounded border border-white/12 bg-[#0f1628] px-1.5 py-1 text-right font-mono text-[11px] text-cyan-200 outline-none"
            />
          </label>

          <span className="font-mono text-[10px] text-slate-400">
            {shapes.length} contour{shapes.length === 1 ? '' : 's'}
          </span>
        </div>

        <button
          type="button"
          disabled={busy || shapes.length === 0}
          onClick={handleSubmitExtrude}
          className="flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-emerald-500 px-4 py-1.5 text-xs font-bold text-slate-950 shadow shadow-cyan-500/20 transition hover:from-cyan-400 hover:to-emerald-400 disabled:opacity-45"
        >
          <Box className="h-3.5 w-3.5" />
          {busy ? 'Building B-Rep...' : operation === 'revolve' ? 'Revolve to 3D' : 'Extrude to 3D'}
        </button>
      </div>
    </div>
  )
}
