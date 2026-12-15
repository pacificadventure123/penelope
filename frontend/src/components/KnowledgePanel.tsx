import { useEffect, useState } from 'react'
import { BookOpen, FileUp, FolderPlus, RefreshCw, Search, Trash2 } from 'lucide-react'
import { api } from '../api'
import type { KBSearchResult, KBSource } from '../types'

interface KnowledgePanelProps {
  onStatusChanged: () => void
}

export function KnowledgePanel({ onStatusChanged }: KnowledgePanelProps) {
  const [sources, setSources] = useState<KBSource[]>([])
  const [folderPath, setFolderPath] = useState('')
  const [indexing, setIndexing] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [query, setQuery] = useState('')
  const [searching, setSearching] = useState(false)
  const [results, setResults] = useState<KBSearchResult[]>([])

  const refresh = async () => {
    const list = await api.listKBSources()
    setSources(list)
  }

  useEffect(() => {
    refresh().catch(() => {})
  }, [])

  const handleIndexPath = async (targetPath: string) => {
    const trimmed = targetPath.trim()
    if (!trimmed) return
    setIndexing(true)
    setError(null)
    setFeedback(null)
    try {
      const res = await api.indexKBPath(trimmed)
      setFeedback(
        `Indexed ${res.indexed_files} file(s) (${res.new_chunks} new chunks, ${res.skipped_files} unchanged).`,
      )
      setFolderPath('')
      await refresh()
      onStatusChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Indexing failed')
    } finally {
      setIndexing(false)
    }
  }

  const handleUpload = async (files: FileList | null) => {
    if (!files || !files.length) return
    setIndexing(true)
    setError(null)
    setFeedback(null)
    try {
      let totalChunks = 0
      for (const file of Array.from(files)) {
        const res = await api.uploadKBFile(file)
        totalChunks += res.new_chunks || 0
      }
      setFeedback(`Uploaded and indexed ${files.length} file(s) (${totalChunks} chunks).`)
      await refresh()
      onStatusChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setIndexing(false)
    }
  }

  const handleDelete = async (id: string) => {
    await api.deleteKBSource(id)
    await refresh()
    onStatusChanged()
  }

  const handleSearch = async () => {
    if (!query.trim()) return
    setSearching(true)
    try {
      const hits = await api.searchKB(query, 6)
      setResults(hits)
    } finally {
      setSearching(false)
    }
  }

  return (
    <div className="mx-auto flex h-full w-full max-w-4xl flex-col gap-6 overflow-y-auto p-6">
      <div>
        <h1 className="flex items-center gap-2 text-lg font-semibold text-slate-100">
          <BookOpen className="h-5 w-5 text-indigo-400" />
          Local Knowledge Base (Hybrid RAG)
        </h1>
        <p className="mt-1 text-xs text-slate-400">
          Index local folders or files (.md, .txt, .pdf, .docx, code). Embeddings run locally via
          Nomic Embed Text v1.5 and combine with SQLite FTS5 keyword search.
        </p>
      </div>

      {/* Add Folder / Upload Controls */}
      <div className="grid gap-4 rounded-xl border border-white/8 bg-[#121624] p-4 md:grid-cols-2">
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-300">
            Index Local Folder or File Path
          </label>
          <div className="flex gap-2">
            <input
              type="text"
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleIndexPath(folderPath)}
              placeholder="C:\Users\ToddW\Documents\Notes"
              className="flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/50"
            />
            <button
              disabled={indexing || !folderPath.trim()}
              onClick={() => handleIndexPath(folderPath)}
              className="flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3 py-2 text-xs font-semibold text-white transition hover:bg-indigo-400 disabled:opacity-50"
            >
              <FolderPlus className="h-3.5 w-3.5" />
              {indexing ? 'Indexing...' : 'Index'}
            </button>
          </div>
        </div>

        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-300">
            Or Upload Documents Directly
          </label>
          <label className="flex cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed border-white/15 bg-[#0b0e18] px-3 py-2 text-xs text-slate-300 transition hover:border-indigo-400/40 hover:bg-indigo-500/10">
            <FileUp className="h-4 w-4 text-indigo-400" />
            <span>Choose PDF, DOCX, Markdown, or Code files</span>
            <input
              type="file"
              multiple
              className="hidden"
              onChange={(e) => handleUpload(e.target.files)}
            />
          </label>
        </div>
      </div>

      {feedback && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
          {feedback}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Indexed Sources List */}
      <div className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
          Indexed Sources ({sources.length})
        </h2>
        {sources.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">
            No folders or documents indexed yet. Add a folder path above so Penelope can cite your
            own notes and code.
          </div>
        ) : (
          <div className="divide-y divide-white/6">
            {sources.map((src) => (
              <div key={src.id} className="flex items-center justify-between gap-3 py-2.5">
                <div className="min-w-0">
                  <div className="truncate font-mono text-xs text-slate-200">{src.path}</div>
                  <div className="mt-0.5 text-[11px] text-slate-400">
                    {src.file_count} file(s) · {src.chunk_count} chunk(s)
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    disabled={indexing}
                    onClick={() => handleIndexPath(src.path)}
                    title="Re-index changed files"
                    className="rounded-lg border border-white/10 p-1.5 text-slate-400 hover:bg-white/10 hover:text-slate-100"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => handleDelete(src.id)}
                    title="Remove source"
                    className="rounded-lg border border-white/10 p-1.5 text-slate-400 hover:border-rose-500/30 hover:bg-rose-500/10 hover:text-rose-300"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Test Hybrid Retrieval */}
      <div className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
          Test Local Search
        </h2>
        <div className="flex gap-2">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
            placeholder="Query your indexed documents..."
            className="flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/50"
          />
          <button
            disabled={searching}
            onClick={handleSearch}
            className="flex items-center gap-1.5 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-3 py-2 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
          >
            <Search className="h-3.5 w-3.5" />
            {searching ? 'Searching...' : 'Search'}
          </button>
        </div>

        {results.length > 0 && (
          <div className="mt-3 space-y-2">
            {results.map((r) => (
              <div key={r.id} className="rounded-lg border border-white/8 bg-[#0b0e18] p-3">
                <div className="flex items-center justify-between text-[11px] text-indigo-300">
                  <span className="truncate font-mono">{r.file_path}</span>
                  <span className="shrink-0 text-slate-500">score {r.score}</span>
                </div>
                <p className="mt-1.5 line-clamp-4 whitespace-pre-wrap text-xs text-slate-300">
                  {r.content}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
