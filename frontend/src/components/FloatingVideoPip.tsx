import { useEffect, useRef, useState } from 'react'
import Hls from 'hls.js'
import {
  CornerDownRight,
  GripHorizontal,
  Maximize2,
  Minimize2,
  PictureInPicture2,
  Radio,
  X,
} from 'lucide-react'
import type { SidebarTab } from '../types'

export interface FloatingPipPayload {
  id: string
  title: string
  channel?: string
  url: string
  hlsUrl?: string
  streamUrl?: string
  embedUrl?: string
  thumbnail?: string
  isLive?: boolean
  startTime?: number
  originTab: SidebarTab
}

interface FloatingVideoPipProps {
  item: FloatingPipPayload | null
  onClose: () => void
  onReturnToTab: (tab: SidebarTab) => void
}

const COMPACT_W = 368
const LARGE_W = 528

export function FloatingVideoPip({ item, onClose, onReturnToTab }: FloatingVideoPipProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const dragStateRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    origLeft: number
    origTop: number
  } | null>(null)

  const [large, setLarge] = useState(false)
  const [embedFallback, setEmbedFallback] = useState(false)
  const [resBadge, setResBadge] = useState('')
  // Null position = anchored cleanly to lower-right corner (bottom-5 right-5)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  // Keep dragged PiP inside viewport when window resizes
  useEffect(() => {
    const onResize = () => {
      setPos((prev) => {
        if (!prev) return null
        const w = large ? LARGE_W : COMPACT_W
        const h = Math.round((w * 9) / 16) + 44
        return {
          left: Math.max(12, Math.min(prev.left, window.innerWidth - w - 12)),
          top: Math.max(12, Math.min(prev.top, window.innerHeight - h - 12)),
        }
      })
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [large])

  // Attach hls.js or direct stream whenever item changes
  useEffect(() => {
    if (!item) return
    setEmbedFallback(false)
    setResBadge('')

    const videoEl = videoRef.current
    if (!videoEl) return

    const isYouTube =
      item.url.includes('youtube.com') || item.url.includes('youtu.be')
    const hlsSrc = item.hlsUrl
      ? item.hlsUrl
      : isYouTube
        ? `/api/videos/yt-hls?url=${encodeURIComponent(item.url)}`
        : null

    const seekStart = () => {
      if (item.startTime && item.startTime > 1 && !item.isLive && Number.isFinite(item.startTime)) {
        try {
          videoEl.currentTime = item.startTime
        } catch {
          // ignore
        }
      }
    }

    const onResizeMeta = () => {
      if (videoEl.videoWidth && videoEl.videoHeight) {
        setResBadge(`${videoEl.videoWidth}x${videoEl.videoHeight}`)
      }
    }
    videoEl.addEventListener('loadedmetadata', onResizeMeta)
    videoEl.addEventListener('resize', onResizeMeta)

    if (hlsSrc && Hls.isSupported()) {
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: Boolean(item.isLive),
        capLevelToPlayerSize: false,
        startLevel: 0,
      })
      hls.loadSource(hlsSrc)
      hls.attachMedia(videoEl)
      hls.on(Hls.Events.MANIFEST_PARSED, (_ev, data) => {
        if (!item.isLive && data.levels.length > 0) {
          let bestIdx = 0
          let bestH = 0
          data.levels.forEach((lvl, idx) => {
            if ((lvl.height || 0) >= bestH) {
              bestH = lvl.height || 0
              bestIdx = idx
            }
          })
          hls.currentLevel = bestIdx
          hls.nextLevel = bestIdx
        }
        seekStart()
        videoEl.play().catch(() => {})
      })
      hls.on(Hls.Events.ERROR, (_ev, data) => {
        if (data.fatal) {
          hls.destroy()
          if (item.embedUrl) {
            setEmbedFallback(true)
          }
        }
      })
      return () => {
        videoEl.removeEventListener('loadedmetadata', onResizeMeta)
        videoEl.removeEventListener('resize', onResizeMeta)
        hls.destroy()
      }
    }

    if (hlsSrc && videoEl.canPlayType('application/vnd.apple.mpegurl')) {
      videoEl.src = hlsSrc
      videoEl.addEventListener('loadedmetadata', seekStart, { once: true })
      videoEl.play().catch(() => {})
    } else if (item.streamUrl) {
      videoEl.src = item.streamUrl
      videoEl.addEventListener('loadedmetadata', seekStart, { once: true })
      videoEl.play().catch(() => {})
    } else if (item.embedUrl) {
      setEmbedFallback(true)
    }

    return () => {
      videoEl.removeEventListener('loadedmetadata', onResizeMeta)
      videoEl.removeEventListener('resize', onResizeMeta)
    }
  }, [item?.id, item?.hlsUrl, item?.streamUrl, item?.url])

  if (!item) return null

  const widthPx = large ? LARGE_W : COMPACT_W

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('button')) return
    const rect = containerRef.current?.getBoundingClientRect()
    if (!rect) return
    e.currentTarget.setPointerCapture(e.pointerId)
    dragStateRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origLeft: rect.left,
      origTop: rect.top,
    }
    setDragging(true)
  }

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const st = dragStateRef.current
    if (!st || st.pointerId !== e.pointerId) return
    const rect = containerRef.current?.getBoundingClientRect()
    const w = rect?.width || widthPx
    const h = rect?.height || Math.round((widthPx * 9) / 16) + 42
    const nextLeft = Math.max(8, Math.min(st.origLeft + (e.clientX - st.startX), window.innerWidth - w - 8))
    const nextTop = Math.max(8, Math.min(st.origTop + (e.clientY - st.startY), window.innerHeight - h - 8))
    setPos({ left: nextLeft, top: nextTop })
  }

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (dragStateRef.current?.pointerId === e.pointerId) {
      try {
        e.currentTarget.releasePointerCapture(e.pointerId)
      } catch {
        // ignore
      }
      dragStateRef.current = null
      setDragging(false)
    }
  }

  const handleOsPip = async () => {
    const el = videoRef.current
    if (!el || !('requestPictureInPicture' in el)) return
    try {
      if (document.pictureInPictureElement === el) {
        await document.exitPictureInPicture()
      } else {
        await el.requestPictureInPicture()
      }
    } catch {
      // OS PiP may be blocked if video metadata isn't ready yet
    }
  }

  return (
    <div
      ref={containerRef}
      data-testid="penelope-floating-pip"
      style={
        pos
          ? { left: `${pos.left}px`, top: `${pos.top}px`, width: `${widthPx}px` }
          : { right: '20px', bottom: '20px', width: `${widthPx}px` }
      }
      className={`fixed z-50 overflow-hidden rounded-2xl border bg-[#0d111d]/95 shadow-2xl shadow-black/75 backdrop-blur-md transition-shadow ${
        dragging
          ? 'border-indigo-400/70 ring-2 ring-indigo-500/35'
          : 'border-white/15 ring-1 ring-black/60'
      }`}
    >
      {/* Draggable Title Bar */}
      <div
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        title="Drag to move Picture-in-Picture anywhere on screen"
        className="flex cursor-grab select-none items-center justify-between gap-2 border-b border-white/10 bg-[#14192a] px-3 py-2 active:cursor-grabbing"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <GripHorizontal className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          {item.isLive && (
            <span className="flex shrink-0 items-center gap-1 rounded bg-rose-500/20 px-1.5 py-0.5 text-[9.5px] font-bold text-rose-300">
              <Radio className="h-2.5 w-2.5 animate-pulse" />
              LIVE
            </span>
          )}
          <span className="truncate text-[11px] font-semibold text-slate-100">{item.title}</span>
          {resBadge && (
            <span className="shrink-0 rounded bg-sky-500/20 px-1 py-0.5 font-mono text-[9px] font-bold text-sky-300">
              {resBadge}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          {pos && (
            <button
              onClick={() => setPos(null)}
              title="Snap back to lower-right corner"
              className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100"
            >
              <CornerDownRight className="h-3 w-3" />
            </button>
          )}
          {!embedFallback && (
            <button
              onClick={handleOsPip}
              title="Pop out to Windows OS Picture-in-Picture window (stays active across all tabs)"
              className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-indigo-300"
            >
              <PictureInPicture2 className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            onClick={() => setLarge((v) => !v)}
            title={large ? 'Compact size' : 'Larger mini-player'}
            className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100"
          >
            {large ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
          <button
            onClick={() => onReturnToTab(item.originTab)}
            title={`Return to ${item.originTab === 'browser' ? 'Private Browser' : 'Video Browser'}`}
            className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-indigo-300 hover:bg-indigo-500/20"
          >
            Open
          </button>
          <button
            onClick={onClose}
            title="Close Picture-in-Picture"
            className="rounded p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-200"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Persistent Video Viewport */}
      <div className="relative aspect-video w-full bg-black">
        {embedFallback && item.embedUrl ? (
          <iframe
            src={item.embedUrl.replace('youtube-nocookie.com', 'www.youtube.com')}
            title={item.title}
            className="h-full w-full border-0"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
            allowFullScreen
            referrerPolicy="origin"
          />
        ) : (
          <video
            ref={videoRef}
            key={`pip-${item.id}`}
            poster={item.thumbnail || undefined}
            controls
            autoPlay
            playsInline
            className="h-full w-full bg-black"
          />
        )}
      </div>
    </div>
  )
}
