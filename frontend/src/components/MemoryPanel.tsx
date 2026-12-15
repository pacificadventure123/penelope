import { useEffect, useState } from 'react'
import { Brain, Pin, PinOff, Plus, Trash2 } from 'lucide-react'
import { api } from '../api'
import type { MemoryItem } from '../types'

interface MemoryPanelProps {
  onStatusChanged: () => void
}

const CATEGORIES = ['preference', 'fact', 'project', 'note'] as const

export function MemoryPanel({ onStatusChanged }: MemoryPanelProps) {
  const [memories, setMemories] = useState<MemoryItem[]>([])
  const [content, setContent] = useState('')
  const [category, setCategory] = useState<string>('preference')
  const [pinned, setPinned] = useState(false)
  const [saving, setSaving] = useState(false)

  const refresh = async () => {
    const list = await api.listMemories()
    setMemories(list)
  }

  useEffect(() => {
    refresh().catch(() => {})
  }, [])

  const handleAdd = async () => {
    if (!content.trim()) return
    setSaving(true)
    try {
      await api.addMemory(content.trim(), category, pinned)
      setContent('')
      setPinned(false)
      await refresh()
      onStatusChanged()
    } finally {
      setSaving(false)
    }
  }

  const togglePin = async (m: MemoryItem) => {
    await api.updateMemory(m.id, { pinned: !m.pinned })
    await refresh()
  }

  const handleDelete = async (id: string) => {
    await api.deleteMemory(id)
    await refresh()
    onStatusChanged()
  }

  return (
    <div className="mx-auto flex h-full w-full max-w-4xl flex-col gap-6 overflow-y-auto p-6">
      <div>
        <h1 className="flex items-center gap-2 text-lg font-semibold text-slate-100">
          <Brain className="h-5 w-5 text-purple-400" />
          Personal Memory
        </h1>
        <p className="mt-1 text-xs text-slate-400">
          Stored strictly in your local SQLite database. Pinned memories are always included in
          Penelope&apos;s context; others are recalled semantically when relevant.
        </p>
      </div>

      {/* Add Memory Form */}
      <div className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <div className="flex flex-col gap-3">
          <textarea
            rows={2}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="e.g., I prefer concise PowerShell scripts and use Python 3.11 with uv..."
            className="w-full rounded-lg border border-white/10 bg-[#0b0e18] p-2.5 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-purple-400/50"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-1.5 text-xs text-slate-200 outline-none"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={pinned}
                  onChange={(e) => setPinned(e.target.checked)}
                  className="accent-purple-500"
                />
                Pin (always active)
              </label>
            </div>
            <button
              disabled={saving || !content.trim()}
              onClick={handleAdd}
              className="flex items-center gap-1.5 rounded-lg bg-purple-500 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-purple-400 disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" />
              Save Memory
            </button>
          </div>
        </div>
      </div>

      {/* Saved Memories List */}
      <div className="space-y-2">
        {memories.length === 0 ? (
          <div className="rounded-xl border border-white/8 bg-[#121624] py-8 text-center text-xs text-slate-500">
            No memories saved yet. Add one above or tell Penelope &ldquo;Remember that ...&rdquo; in
            chat.
          </div>
        ) : (
          memories.map((m) => (
            <div
              key={m.id}
              className={`flex items-start justify-between gap-3 rounded-xl border p-3.5 ${
                m.pinned
                  ? 'border-purple-400/30 bg-purple-500/8'
                  : 'border-white/8 bg-[#121624]'
              }`}
            >
              <div className="min-w-0 flex-1">
                <div className="mb-1 flex items-center gap-2">
                  <span className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] font-medium uppercase text-slate-300">
                    {m.category}
                  </span>
                  {m.pinned && (
                    <span className="rounded-full bg-purple-500/20 px-2 py-0.5 text-[10px] font-medium text-purple-200">
                      Pinned
                    </span>
                  )}
                  <span className="text-[10px] text-slate-500">via {m.source}</span>
                </div>
                <p className="text-xs leading-relaxed text-slate-200">{m.content}</p>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  onClick={() => togglePin(m)}
                  title={m.pinned ? 'Unpin memory' : 'Pin memory'}
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-purple-300"
                >
                  {m.pinned ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
                </button>
                <button
                  onClick={() => handleDelete(m.id)}
                  title="Delete memory"
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
