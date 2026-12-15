import { useState } from 'react'
import {
  ArrowRight,
  BookOpen,
  Brain,
  Clapperboard,
  Film,
  Globe,
  Mail,
  MessageSquare,
  Newspaper,
  Send,
  Settings,
  ShieldCheck,
  Sparkles,
  Tv,
} from 'lucide-react'
import type { Conversation, SidebarTab, SystemStatus } from '../types'
import type { VideoBrowseCategory } from './VideoBrowserPanel'

interface HomeDashboardProps {
  status: SystemStatus | null
  recentConversations: Conversation[]
  onNavigate: (tab: SidebarTab) => void
  onOpenVideoCategory: (cat: VideoBrowseCategory) => void
  onQuickChat: (prompt: string) => void
  onSelectConversation: (id: string) => void
}

export function HomeDashboard({
  status,
  recentConversations,
  onNavigate,
  onOpenVideoCategory,
  onQuickChat,
  onSelectConversation,
}: HomeDashboardProps) {
  const [quickInput, setQuickInput] = useState('')

  const handleSubmit = () => {
    const q = quickInput.trim()
    if (!q) return
    setQuickInput('')
    onQuickChat(q)
  }

  const cards: Array<{
    tab: SidebarTab
    title: string
    desc: string
    badge: string
    icon: typeof MessageSquare
    accent: string
  }> = [
    {
      tab: 'chat',
      title: 'Local AI Chat',
      desc: 'Chat, code, analyze images & screen captures using Qwen 3.5, GPT-OSS 20B, and Gemma 4.',
      badge: '100% Local GPU',
      icon: MessageSquare,
      accent: 'from-indigo-500/20 to-purple-500/10 border-indigo-400/25 text-indigo-300',
    },
    {
      tab: 'browser',
      title: 'Private Browser & VPN',
      desc: 'Multi-tab zero-cookie browser with tracker blocking, real VPN/Tor routing, Kill-Switch & Burn Session.',
      badge: 'Zero Trackers',
      icon: Globe,
      accent: 'from-emerald-500/20 to-teal-500/10 border-emerald-400/25 text-emerald-300',
    },
    {
      tab: 'videos',
      title: 'Video Browser',
      desc: 'Search & play YouTube, Vimeo & Dailymotion ad-free with local playlists and AI video summaries.',
      badge: 'Ad-Free Player',
      icon: Film,
      accent: 'from-rose-500/20 to-amber-500/10 border-rose-400/25 text-rose-300',
    },
    {
      tab: 'knowledge',
      title: 'Knowledge Base',
      desc: 'Index local folders, PDFs, DOCX, Markdown & code for private hybrid RAG search with citations.',
      badge: `${status?.stats.kb_sources ?? 0} sources`,
      icon: BookOpen,
      accent: 'from-sky-500/20 to-indigo-500/10 border-sky-400/25 text-sky-300',
    },
    {
      tab: 'memory',
      title: 'Personal Memory',
      desc: 'View, pin, or edit preferences and notes Penelope remembers locally in SQLite.',
      badge: `${status?.stats.memories ?? 0} saved`,
      icon: Brain,
      accent: 'from-purple-500/20 to-fuchsia-500/10 border-purple-400/25 text-purple-300',
    },
    {
      tab: 'settings',
      title: 'Google & Settings',
      desc: 'Connect Gmail, your private Penelope Google Drive folder, Calendar, and folder guardrails.',
      badge: status?.google?.signed_in ? 'Google Connected' : 'Setup',
      icon: status?.google?.signed_in ? Mail : Settings,
      accent: 'from-amber-500/20 to-orange-500/10 border-amber-400/25 text-amber-300',
    },
  ]

  return (
    <div className="h-full overflow-y-auto px-6 py-8">
      <div className="mx-auto max-w-5xl space-y-8">
        {/* Hero Greeting & Quick Ask Bar */}
        <div className="rounded-3xl border border-white/10 bg-gradient-to-br from-[#14192b] via-[#111524] to-[#0e111b] p-7 shadow-xl shadow-black/30">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 to-purple-500 text-xl font-bold text-white shadow-lg shadow-indigo-500/25">
                P
              </div>
              <div>
                <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
                  Welcome home to Penelope
                </h1>
                <p className="mt-0.5 text-xs text-slate-400">
                  Private local AI workspace powered exclusively by your RX 7800 XT &amp; LM Studio.
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2 rounded-full bg-emerald-500/12 px-3 py-1.5 text-xs font-medium text-emerald-300 ring-1 ring-emerald-500/25">
              <ShieldCheck className="h-4 w-4" />
              <span>
                {status?.lmstudio.installed_models.filter((m) => m.type === 'llm').length ?? 3}{' '}
                Local Models Ready
              </span>
            </div>
          </div>

          {/* Quick Chat Input */}
          <div className="mt-5 flex items-center gap-2 rounded-2xl border border-white/12 bg-[#0a0d16] p-2 focus-within:border-indigo-400/50">
            <Sparkles className="ml-2 h-4 w-4 shrink-0 text-indigo-400" />
            <input
              type="text"
              value={quickInput}
              onChange={(e) => setQuickInput(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
              placeholder="Ask Penelope anything to start a new private local chat..."
              className="flex-1 bg-transparent px-2 py-1.5 text-sm text-slate-100 placeholder-slate-500 outline-none"
            />
            <button
              disabled={!quickInput.trim()}
              onClick={handleSubmit}
              className="flex items-center gap-1.5 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-400 disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" />
              Ask
            </button>
          </div>
        </div>

        {/* Watch Now Quick Strip: Movies / TV Shows / News / LIVE */}
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Watch Now:
          </span>
          {(
            [
              { id: 'movies', label: 'Movies', icon: Clapperboard, cls: 'hover:border-amber-400/40 hover:bg-amber-500/15 hover:text-amber-200' },
              { id: 'tv', label: 'TV Shows', icon: Tv, cls: 'hover:border-sky-400/40 hover:bg-sky-500/15 hover:text-sky-200' },
              { id: 'news', label: 'News', icon: Newspaper, cls: 'hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-indigo-200' },
              { id: 'live', label: 'LIVE', icon: null, cls: 'border-rose-500/30 bg-rose-500/12 text-rose-200 hover:bg-rose-500/22' },
            ] as const
          ).map((item) => {
            const Icon = item.icon
            return (
              <button
                key={item.id}
                onClick={() => onOpenVideoCategory(item.id)}
                className={`flex items-center gap-2 rounded-full border border-white/10 bg-[#131826] px-4 py-1.5 text-xs font-semibold text-slate-200 transition ${item.cls}`}
              >
                {Icon ? (
                  <Icon className="h-3.5 w-3.5" />
                ) : (
                  <span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" />
                )}
                <span>{item.label}</span>
              </button>
            )
          })}
        </div>

        {/* Friendly Workspace Tiles */}
        <div>
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
            Your Workspace
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {cards.map((card) => {
              const Icon = card.icon
              return (
                <button
                  key={card.tab}
                  onClick={() => onNavigate(card.tab)}
                  className={`group flex flex-col justify-between rounded-2xl border bg-gradient-to-br p-5 text-left transition hover:-translate-y-0.5 hover:shadow-lg hover:shadow-black/30 ${card.accent}`}
                >
                  <div>
                    <div className="mb-3 flex items-center justify-between">
                      <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-black/25 ring-1 ring-white/10">
                        <Icon className="h-5 w-5" />
                      </div>
                      <span className="rounded-full bg-black/30 px-2.5 py-0.5 text-[10.5px] font-medium text-slate-200 ring-1 ring-white/10">
                        {card.badge}
                      </span>
                    </div>
                    <div className="text-sm font-semibold text-slate-100">{card.title}</div>
                    <p className="mt-1.5 text-xs leading-relaxed text-slate-300/85">{card.desc}</p>
                  </div>
                  <div className="mt-4 flex items-center gap-1 text-xs font-medium text-slate-200 opacity-80 transition group-hover:translate-x-0.5 group-hover:opacity-100">
                    <span>Open</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </div>
                </button>
              )
            })}
          </div>
        </div>

        {/* Recent Conversations */}
        {recentConversations.length > 0 && (
          <div>
            <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Jump Back Into Recent Chats
            </h2>
            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {recentConversations.slice(0, 6).map((c) => (
                <button
                  key={c.id}
                  onClick={() => onSelectConversation(c.id)}
                  className="flex items-center gap-2.5 rounded-xl border border-white/8 bg-[#121624] px-3.5 py-3 text-left text-xs text-slate-200 transition hover:border-indigo-400/35 hover:bg-[#171c2e]"
                >
                  <MessageSquare className="h-4 w-4 shrink-0 text-indigo-400" />
                  <span className="truncate">{c.title}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
