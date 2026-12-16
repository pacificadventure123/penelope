import { useCallback, useEffect, useRef, useState } from 'react'
import { Download, ExternalLink, Monitor, Palette, Play, RotateCcw } from 'lucide-react'
import { api } from '../api'

interface BrushStroke {
  cx: number
  cy: number
  rx: number
  ry: number
  angle: number
  r: number
  g: number
  b: number
  alpha: number
}

function describeSpeed(speed: number, instant: boolean): string {
  if (instant || speed >= 9.9) return 'Instant'
  if (speed <= 0.35) return `${speed.toFixed(1)}x · Slow Atelier`
  if (speed <= 0.75) return `${speed.toFixed(1)}x · Careful Brush`
  if (speed <= 1.35) return `${speed.toFixed(1)}x · Human Pace`
  if (speed <= 3.0) return `${speed.toFixed(1)}x · Brisk Studio`
  return `${speed.toFixed(1)}x · Timelapse`
}

function extractFilename(src: string): string {
  try {
    const clean = src.split('?')[0]
    const parts = clean.split('/')
    return decodeURIComponent(parts[parts.length - 1] || '')
  } catch {
    return ''
  }
}

export function InlinePaintCanvas({
  src,
  alt = 'Penelope Painting',
  autoPlay = true,
}: {
  src: string
  alt?: string
  autoPlay?: boolean
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const imgRef = useRef<HTMLImageElement | null>(null)
  const linenCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const sketchCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const paintLayerRef = useRef<HTMLCanvasElement | null>(null)
  const strokesRef = useRef<BrushStroke[]>([])
  const rafRef = useRef<number>(0)

  const [dims, setDims] = useState<{ w: number; h: number }>({ w: 560, h: 420 })
  const [speed, setSpeed] = useState(1.0)
  const [instant, setInstant] = useState(false)
  const speedRef = useRef(1.0)
  const instantRef = useRef(false)

  const [phaseLabel, setPhaseLabel] = useState('Loading canvas...')
  const [progress, setProgress] = useState(0)
  const [isPlaying, setIsPlaying] = useState(false)
  const [toast, setToast] = useState<string | null>(null)

  const stateRef = useRef({
    phase: 'done' as 'sketch' | 'strokes' | 'glaze' | 'done',
    sketchPct: 0,
    strokeIdx: 0,
    glazeAlpha: 0,
    subAcc: 0,
    lastX: 0,
    lastY: 0,
  })

  // Load persisted paint speed from Penelope backend
  useEffect(() => {
    api
      .getPaintSpeed()
      .then((cfg) => {
        setSpeed(cfg.speed)
        setInstant(cfg.instant)
        speedRef.current = cfg.speed
        instantRef.current = cfg.instant
      })
      .catch(() => {})
  }, [])

  const finishImmediately = useCallback(() => {
    const canvas = canvasRef.current
    const img = imgRef.current
    if (!canvas || !img) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    stateRef.current.phase = 'done'
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    setPhaseLabel('Finished Masterwork')
    setProgress(100)
    setIsPlaying(false)
  }, [])

  const startPlayback = useCallback(() => {
    const paintLayer = paintLayerRef.current
    const sketchCanvas = sketchCanvasRef.current
    if (!paintLayer || !sketchCanvas) return

    if (instantRef.current || speedRef.current >= 9.9) {
      finishImmediately()
      return
    }

    const pctx = paintLayer.getContext('2d')
    if (pctx) {
      pctx.clearRect(0, 0, paintLayer.width, paintLayer.height)
      pctx.drawImage(sketchCanvas, 0, 0)
    }

    stateRef.current = {
      phase: 'sketch',
      sketchPct: 0,
      strokeIdx: 0,
      glazeAlpha: 0,
      subAcc: 0,
      lastX: paintLayer.width * 0.5,
      lastY: 10,
    }
    setIsPlaying(true)
    setPhaseLabel('Phase 1/3 · Charcoal Gesture Sketch')
    setProgress(1)
  }, [finishImmediately])

  // Prepare linen, charcoal edge sketch, and coarse-to-fine brushstroke list when image loads
  useEffect(() => {
    let cancelled = false
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => {
      if (cancelled) return
      imgRef.current = img
      const maxW = 580
      const maxH = 540
      const scale = Math.min(maxW / Math.max(1, img.naturalWidth), maxH / Math.max(1, img.naturalHeight), 1)
      const w = Math.max(240, Math.round(img.naturalWidth * scale))
      const h = Math.max(180, Math.round(img.naturalHeight * scale))
      setDims({ w, h })

      // Offscreen source pixel buffer
      const srcCanvas = document.createElement('canvas')
      srcCanvas.width = w
      srcCanvas.height = h
      const sctx = srcCanvas.getContext('2d')
      if (!sctx) return
      sctx.drawImage(img, 0, 0, w, h)
      const px = sctx.getImageData(0, 0, w, h).data

      // Warm toned linen base + charcoal contour sketch
      const linenCanvas = document.createElement('canvas')
      linenCanvas.width = w
      linenCanvas.height = h
      const lctx = linenCanvas.getContext('2d')!
      const linenData = lctx.createImageData(w, h)

      const sketchCanvas = document.createElement('canvas')
      sketchCanvas.width = w
      sketchCanvas.height = h
      const skctx = sketchCanvas.getContext('2d')!
      const skData = skctx.createImageData(w, h)

      const grad = new Float32Array(w * h)
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = (y * w + x) * 4
          const weave = Math.sin(x * 0.55) * Math.sin(y * 0.55) * 4
          const lr = Math.min(255, Math.max(0, 218 + weave))
          const lg = Math.min(255, Math.max(0, 205 + weave * 0.9))
          const lb = Math.min(255, Math.max(0, 184 + weave * 0.8))
          linenData.data[i] = lr
          linenData.data[i + 1] = lg
          linenData.data[i + 2] = lb
          linenData.data[i + 3] = 255

          let edge = 0
          if (x > 0 && x < w - 1 && y > 0 && y < h - 1) {
            const idxR = (y * w + (x + 1)) * 4
            const idxL = (y * w + (x - 1)) * 4
            const idxD = ((y + 1) * w + x) * 4
            const idxU = ((y - 1) * w + x) * 4
            const gx = Math.abs(px[idxR] - px[idxL]) + Math.abs(px[idxR + 1] - px[idxL + 1])
            const gy = Math.abs(px[idxD] - px[idxU]) + Math.abs(px[idxD + 1] - px[idxU + 1])
            edge = Math.min(1, Math.max(0, (gx + gy) / 140 - 0.12))
          }
          grad[y * w + x] = edge
          const k = edge * 0.72
          skData.data[i] = lr * (1 - k) + 56 * k
          skData.data[i + 1] = lg * (1 - k) + 41 * k
          skData.data[i + 2] = lb * (1 - k) + 30 * k
          skData.data[i + 3] = 255
        }
      }
      lctx.putImageData(linenData, 0, 0)
      skctx.putImageData(skData, 0, 0)
      linenCanvasRef.current = linenCanvas
      sketchCanvasRef.current = sketchCanvas

      const paintLayer = document.createElement('canvas')
      paintLayer.width = w
      paintLayer.height = h
      paintLayerRef.current = paintLayer

      // Deterministic pseudo-random helper
      let seed = 1337
      const rand = () => {
        seed = (seed * 1664525 + 1013904223) >>> 0
        return seed / 4294967296
      }

      const strokes: BrushStroke[] = []
      const cx0 = w * 0.5
      const cy0 = h * 0.42

      // Tier 1: Broad oil blocking strokes (outer background inward toward focal subject)
      const step1 = Math.max(20, Math.round(Math.min(w, h) / 15))
      const tier1: BrushStroke[] = []
      for (let y = Math.floor(step1 / 2); y < h; y += step1) {
        for (let x = Math.floor(step1 / 2); x < w; x += step1) {
          const jx = Math.min(w - 1, Math.max(0, Math.round(x + (rand() - 0.5) * step1 * 0.7)))
          const jy = Math.min(h - 1, Math.max(0, Math.round(y + (rand() - 0.5) * step1 * 0.7)))
          const i = (jy * w + jx) * 4
          tier1.push({
            cx: jx,
            cy: jy,
            rx: step1 * (0.85 + rand() * 0.35),
            ry: step1 * (0.45 + rand() * 0.28),
            angle: (rand() - 0.5) * 1.1,
            r: px[i],
            g: px[i + 1],
            b: px[i + 2],
            alpha: 0.85,
          })
        }
      }
      tier1.sort((a, b) => (b.cx - cx0) ** 2 + (b.cy - cy0) ** 2 - ((a.cx - cx0) ** 2 + (a.cy - cy0) ** 2))

      // Tier 2: Medium sculptural modeling strokes
      const step2 = Math.max(12, Math.round(Math.min(w, h) / 26))
      const tier2: BrushStroke[] = []
      for (let y = Math.floor(step2 / 2); y < h; y += step2) {
        for (let x = Math.floor(step2 / 2); x < w; x += step2) {
          const jx = Math.min(w - 1, Math.max(0, Math.round(x + (rand() - 0.5) * step2 * 0.8)))
          const jy = Math.min(h - 1, Math.max(0, Math.round(y + (rand() - 0.5) * step2 * 0.8)))
          if (grad[jy * w + jx] < 0.08 && rand() > 0.45) continue
          const i = (jy * w + jx) * 4
          tier2.push({
            cx: jx,
            cy: jy,
            rx: step2 * (0.7 + rand() * 0.35),
            ry: step2 * (0.38 + rand() * 0.25),
            angle: (rand() - 0.5) * 1.4,
            r: px[i],
            g: px[i + 1],
            b: px[i + 2],
            alpha: 0.88,
          })
        }
      }
      tier2.sort((a, b) => Math.floor(a.cy / 42) - Math.floor(b.cy / 42) || a.cx - b.cx)

      // Tier 3: Fine detail strokes weighted on edges (eyes, catchlights, lips, textures)
      const hiIdx: number[] = []
      for (let idx = 0; idx < grad.length; idx += 2) {
        if (grad[idx] > 0.18) hiIdx.push(idx)
      }
      const tier3: BrushStroke[] = []
      const nFine = Math.min(340, hiIdx.length)
      for (let k = 0; k < nFine; k++) {
        const pick = hiIdx[Math.floor(rand() * hiIdx.length)]
        const jx = pick % w
        const jy = Math.floor(pick / w)
        const i = pick * 4
        tier3.push({
          cx: jx,
          cy: jy,
          rx: 4.5 + rand() * 5.5,
          ry: 2.5 + rand() * 3.5,
          angle: (rand() - 0.5) * 1.8,
          r: px[i],
          g: px[i + 1],
          b: px[i + 2],
          alpha: 0.94,
        })
      }
      tier3.sort((a, b) => Math.floor(a.cy / 28) - Math.floor(b.cy / 28) || a.cx - b.cx)

      strokes.push(...tier1, ...tier2, ...tier3)
      strokesRef.current = strokes

      // Wait one paint frame so canvas has resized, then auto-play or show finished
      window.requestAnimationFrame(() => {
        if (cancelled) return
        if (autoPlay && !instantRef.current && speedRef.current < 9.9) {
          startPlayback()
        } else {
          finishImmediately()
        }
      })
    }
    img.src = src
    return () => {
      cancelled = true
      window.cancelAnimationFrame(rafRef.current)
    }
  }, [src, autoPlay, startPlayback, finishImmediately])

  // 60fps requestAnimationFrame loop paced by human Paint Speed Slider
  useEffect(() => {
    if (!isPlaying) return
    let lastTs = performance.now()

    const tick = (now: number) => {
      const dt = Math.min(0.08, (now - lastTs) / 1000)
      lastTs = now
      const canvas = canvasRef.current
      const img = imgRef.current
      const linen = linenCanvasRef.current
      const sketch = sketchCanvasRef.current
      const paintLayer = paintLayerRef.current
      if (!canvas || !img || !linen || !sketch || !paintLayer) return
      const ctx = canvas.getContext('2d')
      const pctx = paintLayer.getContext('2d')
      if (!ctx || !pctx) return

      const st = stateRef.current
      const sp = Math.max(0.1, speedRef.current)
      if (instantRef.current || sp >= 9.9) {
        finishImmediately()
        return
      }

      if (st.phase === 'sketch') {
        st.sketchPct = Math.min(1, st.sketchPct + dt * 0.45 * sp)
        const revealY = Math.round(canvas.height * st.sketchPct)
        ctx.drawImage(linen, 0, 0)
        if (revealY > 0) {
          ctx.drawImage(sketch, 0, 0, canvas.width, revealY, 0, 0, canvas.width, revealY)
        }
        const bx = canvas.width * (0.5 + 0.34 * Math.sin(st.sketchPct * 24))
        const by = Math.min(canvas.height - 6, Math.max(6, revealY))
        ctx.beginPath()
        ctx.arc(bx, by, 7, 0, Math.PI * 2)
        ctx.fillStyle = '#4a3526'
        ctx.fill()
        ctx.lineWidth = 2
        ctx.strokeStyle = '#fff3d1'
        ctx.stroke()
        setProgress(Math.round(st.sketchPct * 16))
        if (st.sketchPct >= 1) {
          st.phase = 'strokes'
          setPhaseLabel('Phase 2/3 · Painting Oil Brushstrokes')
        }
      } else if (st.phase === 'strokes') {
        const list = strokesRef.current
        const total = Math.max(1, list.length)
        const rate = (total / 9.5) * sp * dt
        st.subAcc += rate
        const count = Math.floor(st.subAcc)
        if (count > 0) {
          st.subAcc -= count
          const endIdx = Math.min(total, st.strokeIdx + count)
          let tipColor = 'rgb(240,210,150)'
          for (let i = st.strokeIdx; i < endIdx; i++) {
            const s = list[i]
            pctx.save()
            pctx.translate(s.cx, s.cy)
            pctx.rotate(s.angle)
            pctx.fillStyle = `rgba(${s.r},${s.g},${s.b},${s.alpha})`
            pctx.beginPath()
            pctx.ellipse(0, 0, s.rx, s.ry, 0, 0, Math.PI * 2)
            pctx.fill()
            pctx.restore()
            st.lastX = s.cx
            st.lastY = s.cy
            tipColor = `rgb(${s.r},${s.g},${s.b})`
          }
          st.strokeIdx = endIdx
          ctx.drawImage(paintLayer, 0, 0)
          // Live gliding brush tip
          ctx.beginPath()
          ctx.arc(st.lastX, st.lastY, 7, 0, Math.PI * 2)
          ctx.fillStyle = tipColor
          ctx.fill()
          ctx.lineWidth = 2
          ctx.strokeStyle = '#fff5d6'
          ctx.stroke()

          const frac = st.strokeIdx / total
          setProgress(Math.round(16 + frac * 76))
          if (frac > 0.55) {
            setPhaseLabel('Phase 2/3 · Sculpting Fine Details & Eyes')
          }
          if (st.strokeIdx >= total) {
            st.phase = 'glaze'
            st.glazeAlpha = 0
            setPhaseLabel('Phase 3/3 · Final Oil Glaze & Catchlights')
          }
        }
      } else if (st.phase === 'glaze') {
        st.glazeAlpha = Math.min(1, st.glazeAlpha + dt * 1.15 * sp)
        ctx.drawImage(paintLayer, 0, 0)
        ctx.save()
        ctx.globalAlpha = st.glazeAlpha
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
        ctx.restore()
        setProgress(Math.round(92 + st.glazeAlpha * 8))
        if (st.glazeAlpha >= 1) {
          finishImmediately()
          return
        }
      }

      rafRef.current = window.requestAnimationFrame(tick)
    }

    rafRef.current = window.requestAnimationFrame(tick)
    return () => window.cancelAnimationFrame(rafRef.current)
  }, [isPlaying, finishImmediately])

  const handleSpeedChange = (nextSpeed: number, nextInstant = instant) => {
    setSpeed(nextSpeed)
    setInstant(nextInstant)
    speedRef.current = nextSpeed
    instantRef.current = nextInstant
    api.setPaintSpeed(nextSpeed, nextInstant).catch(() => {})
    if (nextInstant || nextSpeed >= 9.9) {
      finishImmediately()
    }
  }

  const filename = extractFilename(src)

  const handleSendMonitor2 = async () => {
    if (!filename) return
    try {
      await api.replayPaintingOnMonitor2(filename, alt, speed, instant)
      setToast('Streaming live brushstrokes on Monitor 2 (Zero Clipboard · Zero Focus Steal)')
      window.setTimeout(() => setToast(null), 3500)
    } catch {
      setToast('Could not open Monitor 2 studio window')
    }
  }

  const handleOpenMsPaint = async () => {
    if (!filename) return
    try {
      await api.openPaintingInMsPaint(filename)
      setToast('Opened clean file in Microsoft Paint')
      window.setTimeout(() => setToast(null), 3000)
    } catch {
      setToast('Could not launch MS Paint')
    }
  }

  return (
    <div className="my-2.5 overflow-hidden rounded-2xl border border-indigo-400/25 bg-[#0b0f1b] shadow-xl shadow-black/30">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/8 bg-[#121829] px-3.5 py-2 text-[11px]">
        <span className="flex items-center gap-1.5 font-semibold text-slate-100">
          <Palette className="h-3.5 w-3.5 text-sky-400" />
          <span className="max-w-[300px] truncate">{alt}</span>
        </span>
        <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-sky-200">
          {phaseLabel} · {progress}%
        </span>
      </div>

      {/* Live HTML5 Brushstroke Canvas */}
      <div className="flex items-center justify-center bg-[#070a11] p-3">
        <canvas
          ref={canvasRef}
          width={dims.w}
          height={dims.h}
          className="max-h-[540px] max-w-full rounded-xl border border-white/10 shadow-lg"
        />
      </div>

      {/* Interactive Human Paint Speed Slider + Actions */}
      <div className="space-y-2 border-t border-white/8 bg-[#111726] px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-[11px] font-semibold text-slate-300">Paint Speed</span>
          <input
            type="range"
            min={0.2}
            max={10}
            step={0.1}
            value={speed}
            onChange={(e) => handleSpeedChange(Number(e.target.value), false)}
            className="h-1.5 flex-1 cursor-pointer accent-sky-400"
          />
          <span className="min-w-[140px] font-mono text-[10.5px] text-sky-300">
            {describeSpeed(speed, instant)}
          </span>
          <label className="flex cursor-pointer items-center gap-1 text-[11px] text-slate-300">
            <input
              type="checkbox"
              checked={instant}
              onChange={(e) => handleSpeedChange(speed, e.target.checked)}
              className="rounded border-white/20 bg-slate-900 accent-sky-400"
            />
            Instant
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              if (instant) handleSpeedChange(1.0, false)
              startPlayback()
            }}
            className="flex items-center gap-1 rounded-lg bg-sky-500/20 px-2.5 py-1 text-[11px] font-semibold text-sky-200 ring-1 ring-sky-400/35 transition hover:bg-sky-500/30"
          >
            {isPlaying ? <RotateCcw className="h-3 w-3" /> : <Play className="h-3 w-3" />}
            Replay Brushstrokes
          </button>
          {filename && (
            <>
              <button
                type="button"
                onClick={handleSendMonitor2}
                className="flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] text-slate-200 transition hover:bg-white/10"
              >
                <Monitor className="h-3 w-3 text-emerald-300" />
                Watch on Monitor 2
              </button>
              <button
                type="button"
                onClick={handleOpenMsPaint}
                className="flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] text-slate-200 transition hover:bg-white/10"
              >
                <ExternalLink className="h-3 w-3 text-indigo-300" />
                Open in MS Paint
              </button>
              <a
                href={src}
                download={filename}
                className="ml-auto flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] text-slate-300 transition hover:bg-white/10"
              >
                <Download className="h-3 w-3" />
                PNG
              </a>
            </>
          )}
        </div>
        {toast && <div className="text-[10.5px] text-emerald-300">{toast}</div>}
      </div>
    </div>
  )
}
