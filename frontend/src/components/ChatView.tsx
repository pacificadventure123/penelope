import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  BookOpen,
  Brain,
  Camera,
  ChevronDown,
  ChevronRight,
  Cpu,
  FileText,
  ImagePlus,
  Monitor,
  Palette,
  Send,
  Sparkles,
  Square,
  Wrench,
  X,
} from 'lucide-react'
import { api } from '../api'
import type {
  Attachment,
  ChatMessage,
  Citation,
  PendingApproval,
  ToolEvent,
} from '../types'
import { ApprovalCard, DiffText } from './DiffViewer'
import { InlinePaintCanvas } from './InlinePaintCanvas'

export interface StreamingDraft {
  statusText: string
  routeModel: string
  routeReason: string
  content: string
  reasoning: string
  citations: Citation[]
  toolEvents: ToolEvent[]
  pendingApproval: PendingApproval | null
}

interface ChatViewProps {
  messages: ChatMessage[]
  draft: StreamingDraft | null
  isStreaming: boolean
  memoryToast: string | null
  errorBanner: string | null
  onSend: (payload: {
    text: string
    attachments: Attachment[]
    deepThink: boolean
    useRag: boolean
    useTools: boolean
  }) => void
  onStop: () => void
  onCaptureScreen: () => Promise<Attachment | null>
  onResolveApproval: (approvalId: string, approved: boolean) => void
}

function ReasoningDrawer({ text, streaming = false }: { text: string; streaming?: boolean }) {
  const [open, setOpen] = useState(streaming)
  if (!text) return null
  return (
    <div className="mb-2.5 rounded-lg border border-indigo-400/20 bg-indigo-500/6">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-3 py-1.5 text-left text-[11px] font-medium text-indigo-300"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <Brain className="h-3 w-3" />
        <span>{streaming ? 'Thinking locally...' : 'View reasoning trace'}</span>
      </button>
      {open && (
        <div className="max-h-60 overflow-y-auto border-t border-indigo-400/15 px-3 py-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-slate-400">
          {text}
        </div>
      )}
    </div>
  )
}

function ToolEventBadge({ ev }: { ev: ToolEvent }) {
  const [open, setOpen] = useState(false)
  const denied = ev.decision === 'denied' || ev.decision === 'timed_out'
  return (
    <div className="my-1.5 rounded-lg border border-white/8 bg-[#0c0f19]">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-[11px]"
      >
        <span className="flex items-center gap-1.5 font-mono text-slate-300">
          {open ? (
            <ChevronDown className="h-3 w-3 text-slate-500" />
          ) : (
            <ChevronRight className="h-3 w-3 text-slate-500" />
          )}
          <Wrench className="h-3 w-3 text-indigo-400" />
          <span className="font-semibold text-indigo-200">{ev.tool_name}</span>
          <span className="truncate text-slate-500">
            {JSON.stringify(ev.arguments).slice(0, 70)}
          </span>
        </span>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
            denied ? 'bg-rose-500/15 text-rose-300' : 'bg-emerald-500/15 text-emerald-300'
          }`}
        >
          {ev.decision}
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-white/6 p-2.5 text-[11px]">
          {ev.preview && <DiffText text={ev.preview} />}
          {ev.output && (
            <pre className="max-h-52 overflow-auto rounded bg-[#07090f] p-2.5 font-mono text-[11px] whitespace-pre-wrap text-slate-300">
              {ev.output}
            </pre>
          )}
        </div>
      )}
    </div>
  )
}

function CitationsBar({ citations }: { citations: Citation[] }) {
  const [selected, setSelected] = useState<Citation | null>(null)
  if (!citations.length) return null
  return (
    <div className="mt-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[10px] font-medium uppercase tracking-wider text-slate-500">
          Local Sources:
        </span>
        {citations.map((c) => (
          <button
            key={`${c.file_path}-${c.chunk_index}`}
            onClick={() => setSelected(selected?.index === c.index ? null : c)}
            className="flex items-center gap-1 rounded-full border border-indigo-400/25 bg-indigo-500/10 px-2 py-0.5 text-[11px] text-indigo-200 transition hover:bg-indigo-500/20"
          >
            <FileText className="h-3 w-3" />
            <span>
              [{c.index}] {c.file_name}
            </span>
          </button>
        ))}
      </div>
      {selected && (
        <div className="mt-2 rounded-lg border border-indigo-400/25 bg-[#0b0e18] p-2.5 text-[11px]">
          <div className="flex items-center justify-between text-indigo-300">
            <span className="truncate font-mono">{selected.file_path}</span>
            <button onClick={() => setSelected(null)} className="text-slate-500 hover:text-slate-200">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <p className="mt-1 whitespace-pre-wrap text-slate-300">{selected.snippet}…</p>
        </div>
      )}
    </div>
  )
}

export function ChatView({
  messages,
  draft,
  isStreaming,
  memoryToast,
  errorBanner,
  onSend,
  onStop,
  onCaptureScreen,
  onResolveApproval,
}: ChatViewProps) {
  const [input, setInput] = useState('')
  const [attachments, setAttachments] = useState<Attachment[]>([])
  const [deepThink, setDeepThink] = useState(false)
  const [useRag, setUseRag] = useState(true)
  const [useTools, setUseTools] = useState(true)
  const [capturing, setCapturing] = useState(false)

  // Inline Paint Studio drawer inside Chat
  const [paintDrawerOpen, setPaintDrawerOpen] = useState(false)
  const [paintStyle, setPaintStyle] = useState('auto')
  const [paintAspect, setPaintAspect] = useState('auto')
  const [paintSpeed, setPaintSpeed] = useState(1.0)
  const [paintInstant, setPaintInstant] = useState(false)
  const [galleryItems, setGalleryItems] = useState<
    Array<{ filename: string; image_url: string; subject: string; style: string }>
  >([])
  const [playedIds] = useState(() => new Set<string>())

  const bottomRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    api
      .getPaintSpeed()
      .then((cfg) => {
        setPaintSpeed(cfg.speed)
        setPaintInstant(cfg.instant)
      })
      .catch(() => {})
  }, [])

  useEffect(() => {
    if (!paintDrawerOpen) return
    api
      .getPaintGallery(12)
      .then((res) => setGalleryItems(res.items || []))
      .catch(() => {})
  }, [paintDrawerOpen, messages.length])

  const handleChatPaintSpeed = (sp: number, inst = paintInstant) => {
    setPaintSpeed(sp)
    setPaintInstant(inst)
    api.setPaintSpeed(sp, inst).catch(() => {})
  }

  const handleQuickPaintSubmit = () => {
    const raw = input.trim()
    if (!raw || isStreaming) return
    const stylePrefix =
      paintStyle === 'auto'
        ? 'Paint a '
        : paintStyle === 'photo'
          ? 'Create a photorealistic picture of '
          : paintStyle === 'portrait'
            ? 'Paint a portrait of '
            : `Paint a ${paintStyle} painting of `
    const aspectNote = paintAspect === 'auto' ? '' : ` (${paintAspect})`
    const finalText = /^(paint|draw|make|create|generate|show)\b/i.test(raw)
      ? `${raw}${aspectNote}`
      : `${stylePrefix}${raw}${aspectNote}`
    onSend({
      text: finalText,
      attachments: [],
      deepThink: false,
      useRag: false,
      useTools,
    })
    setInput('')
  }

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, draft?.content, draft?.reasoning, draft?.pendingApproval, draft?.toolEvents.length])

  const readImageFile = (file: File) => {
    if (!file.type.startsWith('image/')) return
    const reader = new FileReader()
    reader.onload = () => {
      const dataUrl = String(reader.result || '')
      if (dataUrl.startsWith('data:image/')) {
        setAttachments((prev) => [
          ...prev,
          { name: file.name || 'pasted-image.png', mime: file.type, data_url: dataUrl },
        ])
      }
    }
    reader.readAsDataURL(file)
  }

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = e.clipboardData?.items
    if (!items) return
    for (const item of Array.from(items)) {
      if (item.type.startsWith('image/')) {
        const file = item.getAsFile()
        if (file) readImageFile(file)
      }
    }
  }

  const handleScreenShot = async () => {
    setCapturing(true)
    try {
      const shot = await onCaptureScreen()
      if (shot) setAttachments((prev) => [...prev, shot])
    } finally {
      setCapturing(false)
    }
  }

  const submit = () => {
    if (isStreaming) return
    if (!input.trim() && attachments.length === 0) return
    onSend({
      text: input.trim(),
      attachments,
      deepThink,
      useRag,
      useTools,
    })
    setInput('')
    setAttachments([])
  }

  const quickPrompts = [
    {
      title: 'Paint a Rembrandt Portrait (Live)',
      prompt: 'Paint me a Rembrandt oil portrait of an elderly sea captain with expressive blue eyes and silver beard',
      deep: false,
    },
    {
      title: 'Paint a Sunset Landscape (Live)',
      prompt: 'Paint a golden-hour oil painting of a cozy alpine cabin beside a mirror-calm mountain lake',
      deep: false,
    },
    {
      title: 'Deep Reasoning (Local LLM)',
      prompt: 'Design a clean Python architecture for a local background file backup script with atomic writes.',
      deep: true,
    },
    {
      title: 'Inspect My Screen (Gemma 4)',
      prompt: 'Look at my screen and explain what is open right now.',
      deep: false,
      capture: true,
    },
  ]

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Messages Area */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        <div className="mx-auto max-w-3xl space-y-5">
          {messages.length === 0 && !draft && (
            <div className="flex flex-col items-center py-4 text-center">
              <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 to-purple-500 text-2xl font-bold text-white shadow-xl shadow-indigo-500/20">
                P
              </div>
              <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
                Hi, I&apos;m Penelope
              </h1>
              <p className="mt-2 max-w-md text-xs leading-relaxed text-slate-400">
                Your private local AI assistant running exclusively on your RX 7800 XT via LM
                Studio. I automatically switch between Qwen 3.5 9B, GPT-OSS 20B, and Gemma 4 12B
                Vision.
              </p>

              <div className="mt-7 grid w-full max-w-xl gap-2.5 sm:grid-cols-2">
                {quickPrompts.map((q) => (
                  <button
                    key={q.title}
                    onClick={async () => {
                      let atts: Attachment[] = []
                      if (q.capture) {
                        const shot = await onCaptureScreen()
                        if (shot) atts = [shot]
                      }
                      onSend({
                        text: q.prompt,
                        attachments: atts,
                        deepThink: q.deep,
                        useRag,
                        useTools,
                      })
                    }}
                    className="rounded-xl border border-white/8 bg-[#121624] p-3.5 text-left transition hover:border-indigo-400/35 hover:bg-[#171c2e]"
                  >
                    <div className="text-xs font-semibold text-indigo-200">{q.title}</div>
                    <div className="mt-1 line-clamp-2 text-[11px] text-slate-400">{q.prompt}</div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg, msgIdx) => {
            const isLatestMsg = msgIdx === messages.length - 1
            return (
            <div
              key={msg.id}
              className={`flex gap-3 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              {msg.role === 'assistant' && (
                <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-purple-500 text-xs font-bold text-white">
                  P
                </div>
              )}

              <div
                className={`max-w-[88%] rounded-2xl px-4 py-3 ${
                  msg.role === 'user'
                    ? 'bg-indigo-600/25 text-slate-100 ring-1 ring-indigo-400/25'
                    : 'w-full border border-white/8 bg-[#121624] text-slate-100'
                }`}
              >
                {msg.attachments?.length > 0 && (
                  <div className="mb-2.5 flex flex-wrap gap-2">
                    {msg.attachments.map((att, idx) => (
                      <img
                        key={idx}
                        src={att.data_url}
                        alt={att.name}
                        className="max-h-48 rounded-lg border border-white/10 object-contain"
                      />
                    ))}
                  </div>
                )}

                {msg.role === 'assistant' && msg.reasoning && (
                  <ReasoningDrawer text={msg.reasoning} />
                )}

                {msg.role === 'assistant' && msg.tool_events?.length > 0 && (
                  <div className="mb-2">
                    {msg.tool_events.map((ev, i) => (
                      <ToolEventBadge key={`${ev.call_id}-${i}`} ev={ev} />
                    ))}
                  </div>
                )}

                {msg.role === 'assistant' ? (
                  <div className="penelope-prose">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        img: ({ src, alt }) => {
                          const s = String(src || '')
                          if (s.startsWith('/api/paint/image/')) {
                            const shouldAuto = isLatestMsg && !playedIds.has(msg.id)
                            if (shouldAuto) playedIds.add(msg.id)
                            return <InlinePaintCanvas src={s} alt={alt || 'Penelope Painting'} autoPlay={shouldAuto} />
                          }
                          return (
                            <img
                              src={s}
                              alt={alt || ''}
                              className="my-2 max-h-96 rounded-xl border border-white/10 object-contain"
                            />
                          )
                        },
                      }}
                    >
                      {msg.content}
                    </ReactMarkdown>
                  </div>
                ) : (
                  <div className="whitespace-pre-wrap text-sm leading-relaxed">{msg.content}</div>
                )}

                {msg.role === 'assistant' && <CitationsBar citations={msg.citations || []} />}

                {msg.role === 'assistant' && msg.model_used && (
                  <div className="mt-2.5 flex items-center gap-3 border-t border-white/6 pt-2 text-[10px] text-slate-500">
                    <span className="flex items-center gap-1 font-mono">
                      <Cpu className="h-3 w-3" />
                      {msg.model_used}
                    </span>
                    {msg.tokens_per_sec ? <span>{msg.tokens_per_sec} tok/s</span> : null}
                  </div>
                )}
              </div>
            </div>
            )
          })}

          {/* Live Streaming Assistant Draft */}
          {draft && (
            <div className="flex gap-3">
              <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-purple-500 text-xs font-bold text-white">
                P
              </div>
              <div className="w-full max-w-[88%] rounded-2xl border border-indigo-400/25 bg-[#121624] px-4 py-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-indigo-300">
                  <span className="flex items-center gap-1.5">
                    <Sparkles className="h-3.5 w-3.5 animate-pulse" />
                    {draft.statusText || 'Thinking...'}
                  </span>
                  {draft.routeModel && (
                    <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] text-indigo-200">
                      {draft.routeModel}
                    </span>
                  )}
                </div>

                {draft.reasoning && <ReasoningDrawer text={draft.reasoning} streaming />}

                {draft.toolEvents.map((ev, i) => (
                  <ToolEventBadge key={`${ev.call_id}-${i}`} ev={ev} />
                ))}

                {draft.pendingApproval && (
                  <ApprovalCard
                    approval={draft.pendingApproval}
                    onDecide={onResolveApproval}
                  />
                )}

                {draft.content && (
                  <div className="penelope-prose">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        img: ({ src, alt }) => {
                          const s = String(src || '')
                          if (s.startsWith('/api/paint/image/')) {
                            return <InlinePaintCanvas src={s} alt={alt || 'Penelope Painting'} autoPlay />
                          }
                          return (
                            <img
                              src={s}
                              alt={alt || ''}
                              className="my-2 max-h-96 rounded-xl border border-white/10 object-contain"
                            />
                          )
                        },
                      }}
                    >
                      {draft.content}
                    </ReactMarkdown>
                  </div>
                )}

                <CitationsBar citations={draft.citations} />
              </div>
            </div>
          )}

          {memoryToast && (
            <div className="flex items-center gap-2 rounded-lg border border-purple-400/30 bg-purple-500/10 px-3 py-2 text-xs text-purple-200">
              <Brain className="h-3.5 w-3.5 shrink-0" />
              <span>Saved to local memory: {memoryToast}</span>
            </div>
          )}

          {errorBanner && (
            <div className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
              {errorBanner}
            </div>
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      {/* Composer */}
      <div className="border-t border-white/8 bg-[#0e111b] px-4 py-3">
        <div className="mx-auto max-w-3xl">
          {/* Attachment Previews */}
          {attachments.length > 0 && (
            <div className="mb-2.5 flex flex-wrap gap-2">
              {attachments.map((att, idx) => (
                <div
                  key={idx}
                  className="group relative overflow-hidden rounded-lg border border-white/15 bg-[#161b2b]"
                >
                  <img
                    src={att.data_url}
                    alt={att.name}
                    className="h-16 w-24 object-cover"
                  />
                  <button
                    onClick={() => setAttachments((prev) => prev.filter((_, i) => i !== idx))}
                    className="absolute right-1 top-1 rounded-full bg-black/75 p-0.5 text-slate-200 hover:bg-rose-500"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Inline Paint Studio Drawer (Speed Slider, Style, Aspect, Recent Gallery) */}
          {paintDrawerOpen && (
            <div className="mb-2.5 rounded-2xl border border-sky-400/25 bg-[#111728] p-3 text-xs shadow-lg">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-semibold text-sky-200">
                  <Palette className="h-3.5 w-3.5 text-sky-400" />
                  Penelope Paint &amp; Picture Studio (100% Local RX 7800 XT)
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => api.openLivePaintStudio().catch(() => {})}
                    className="flex items-center gap-1 rounded-lg border border-emerald-400/30 bg-emerald-500/12 px-2 py-0.5 text-[10.5px] font-semibold text-emerald-300 hover:bg-emerald-500/20"
                  >
                    <Monitor className="h-3 w-3" />
                    Monitor 2 Studio
                  </button>
                  <button
                    type="button"
                    aria-label="Close Paint Studio"
                    onClick={() => setPaintDrawerOpen(false)}
                    className="text-slate-400 hover:text-slate-200"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                <select
                  value={paintStyle}
                  onChange={(e) => setPaintStyle(e.target.value)}
                  className="rounded-lg border border-white/10 bg-[#0c101d] px-2 py-1 text-[11px] text-slate-200 outline-none"
                >
                  <option value="auto">Style: Auto</option>
                  <option value="oil">Oil Painting</option>
                  <option value="portrait">Rembrandt Portrait</option>
                  <option value="photo">Photorealistic Picture</option>
                  <option value="watercolor">Watercolor</option>
                  <option value="charcoal">Charcoal Sketch</option>
                  <option value="concept">Concept Art</option>
                  <option value="anime">Anime Illustration</option>
                </select>
                <select
                  value={paintAspect}
                  onChange={(e) => setPaintAspect(e.target.value)}
                  className="rounded-lg border border-white/10 bg-[#0c101d] px-2 py-1 text-[11px] text-slate-200 outline-none"
                >
                  <option value="auto">Aspect: Auto</option>
                  <option value="portrait">Portrait (4:5)</option>
                  <option value="landscape">Landscape (3:2)</option>
                  <option value="widescreen">Widescreen (16:9)</option>
                  <option value="square">Square (1:1)</option>
                </select>
                <div className="flex flex-1 min-w-[210px] items-center gap-2 rounded-lg border border-white/8 bg-[#0c101d] px-2.5 py-1">
                  <span className="text-[10.5px] text-slate-400">Speed</span>
                  <input
                    type="range"
                    min={0.2}
                    max={10}
                    step={0.1}
                    value={paintSpeed}
                    onChange={(e) => handleChatPaintSpeed(Number(e.target.value), false)}
                    className="h-1 flex-1 cursor-pointer accent-sky-400"
                  />
                  <span className="font-mono text-[10.5px] text-sky-300">
                    {paintInstant || paintSpeed >= 9.9 ? 'Instant' : `${paintSpeed.toFixed(1)}x`}
                  </span>
                </div>
                <button
                  type="button"
                  disabled={!input.trim() || isStreaming}
                  onClick={handleQuickPaintSubmit}
                  className="flex items-center gap-1 rounded-lg bg-sky-500 px-3 py-1 text-[11px] font-bold text-slate-950 hover:bg-sky-400 disabled:opacity-40"
                >
                  <Palette className="h-3 w-3" />
                  Paint Prompt
                </button>
              </div>

              {galleryItems.length > 0 && (
                <div className="mt-2.5">
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Recent Paintings (click to watch brushstrokes on Monitor 2)
                  </div>
                  <div className="flex gap-2 overflow-x-auto pb-1">
                    {galleryItems.slice(0, 8).map((g) => (
                      <button
                        key={g.filename}
                        type="button"
                        onClick={() =>
                          api
                            .replayPaintingOnMonitor2(g.filename, g.subject, paintSpeed, paintInstant)
                            .catch(() => {})
                        }
                        title={`Replay "${g.subject}" on Monitor 2`}
                        className="group relative h-14 w-14 shrink-0 overflow-hidden rounded-lg border border-white/12 bg-black/40 transition hover:border-sky-400/60"
                      >
                        <img
                          src={g.image_url}
                          alt={g.subject}
                          className="h-full w-full object-cover transition group-hover:scale-105"
                        />
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="rounded-2xl border border-white/10 bg-[#141826] p-2.5 focus-within:border-indigo-400/45">
            <textarea
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onPaste={handlePaste}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  submit()
                }
              }}
              placeholder="Ask Penelope anything — or say 'Paint a sunset cabin...' to watch her paint live!"
              className="max-h-44 w-full resize-none bg-transparent px-1.5 py-1 text-sm text-slate-100 placeholder-slate-500 outline-none"
            />

            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-white/6 pt-2">
              {/* Left Action Controls */}
              <div className="flex flex-wrap items-center gap-1.5">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*"
                  multiple
                  className="hidden"
                  onChange={(e) => {
                    Array.from(e.target.files || []).forEach(readImageFile)
                    e.target.value = ''
                  }}
                />
                <button
                  onClick={() => fileInputRef.current?.click()}
                  title="Attach image for Gemma 4 12B vision"
                  className="flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-slate-400 transition hover:bg-white/8 hover:text-slate-100"
                >
                  <ImagePlus className="h-3.5 w-3.5" />
                  <span>Image</span>
                </button>
                <button
                  disabled={capturing}
                  onClick={handleScreenShot}
                  title="Capture local desktop screen (offline)"
                  className="flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-slate-400 transition hover:bg-white/8 hover:text-slate-100 disabled:opacity-50"
                >
                  <Camera className="h-3.5 w-3.5" />
                  <span>{capturing ? 'Capturing...' : 'Screen'}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setPaintDrawerOpen((v) => !v)}
                  title="Open Penelope Paint & Picture Studio (Human Speed Slider + Gallery)"
                  className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium transition ${
                    paintDrawerOpen
                      ? 'bg-sky-500/25 text-sky-200 ring-1 ring-sky-400/40'
                      : 'text-slate-400 hover:bg-white/8 hover:text-sky-200'
                  }`}
                >
                  <Palette className="h-3.5 w-3.5" />
                  <span>Paint</span>
                </button>

                <span className="mx-1 h-4 w-px bg-white/10" />

                <button
                  onClick={() => setDeepThink((v) => !v)}
                  className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium transition ${
                    deepThink
                      ? 'bg-indigo-500/25 text-indigo-200 ring-1 ring-indigo-400/40'
                      : 'text-slate-400 hover:bg-white/8 hover:text-slate-200'
                  }`}
                >
                  <Sparkles className="h-3 w-3" />
                  Deep Think
                </button>
                <button
                  onClick={() => setUseRag((v) => !v)}
                  className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium transition ${
                    useRag
                      ? 'bg-emerald-500/18 text-emerald-200 ring-1 ring-emerald-400/30'
                      : 'text-slate-400 hover:bg-white/8 hover:text-slate-200'
                  }`}
                >
                  <BookOpen className="h-3 w-3" />
                  RAG
                </button>
                <button
                  onClick={() => setUseTools((v) => !v)}
                  className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium transition ${
                    useTools
                      ? 'bg-purple-500/18 text-purple-200 ring-1 ring-purple-400/30'
                      : 'text-slate-400 hover:bg-white/8 hover:text-slate-200'
                  }`}
                >
                  <Wrench className="h-3 w-3" />
                  Tools
                </button>
              </div>

              {/* Send / Stop Button */}
              {isStreaming ? (
                <button
                  onClick={onStop}
                  className="flex items-center gap-1.5 rounded-xl bg-rose-500/20 px-3.5 py-1.5 text-xs font-semibold text-rose-200 ring-1 ring-rose-400/40 transition hover:bg-rose-500/30"
                >
                  <Square className="h-3 w-3 fill-current" />
                  Stop
                </button>
              ) : (
                <button
                  disabled={!input.trim() && attachments.length === 0}
                  onClick={submit}
                  className="flex items-center gap-1.5 rounded-xl bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white shadow-md shadow-indigo-500/25 transition hover:bg-indigo-400 disabled:opacity-40"
                >
                  <Send className="h-3.5 w-3.5" />
                  Send
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
