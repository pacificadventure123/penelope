import {
  BookOpen,
  Box,
  Brain,
  Crosshair,
  Film,
  Globe,
  Home,
  MessageSquare,
  Plus,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import type { Conversation, SidebarTab, SystemStatus } from '../types'

interface SidebarProps {
  activeTab: SidebarTab
  onTabChange: (tab: SidebarTab) => void
  conversations: Conversation[]
  activeConversationId: string | null
  searchQuery: string
  onSearchChange: (q: string) => void
  onSelectConversation: (id: string) => void
  onNewChat: () => void
  onDeleteConversation: (id: string) => void
  status: SystemStatus | null
}

export function Sidebar({
  activeTab,
  onTabChange,
  conversations,
  activeConversationId,
  searchQuery,
  onSearchChange,
  onSelectConversation,
  onNewChat,
  onDeleteConversation,
  status,
}: SidebarProps) {
  const navItems: Array<{
    id: SidebarTab
    label: string
    icon: typeof MessageSquare
    badge?: number
  }> = [
    { id: 'home', label: 'Home', icon: Home },
    { id: 'chat', label: 'Chats', icon: MessageSquare },
    { id: 'pilot', label: 'Pilot', icon: Crosshair },
    { id: 'cad', label: 'CAD Studio', icon: Box },
    { id: 'browser', label: 'Browser', icon: Globe },
    { id: 'videos', label: 'Videos', icon: Film },
    {
      id: 'knowledge',
      label: 'Knowledge',
      icon: BookOpen,
      badge: status?.stats.kb_sources || undefined,
    },
    {
      id: 'memory',
      label: 'Memory',
      icon: Brain,
      badge: status?.stats.memories || undefined,
    },
    { id: 'settings', label: 'Settings', icon: SettingsIcon },
  ]

  return (
    <aside className="flex h-full w-68 shrink-0 flex-col border-r border-white/8 bg-[#0f111a]">
      {/* Brand Header */}
      <div className="flex items-center justify-between px-4 py-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-purple-500 text-base font-bold text-white shadow-lg shadow-indigo-500/20">
            P
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-slate-100">Penelope</div>
            <div className="text-[11px] text-slate-400">Local AI Assistant</div>
          </div>
        </div>
        <button
          onClick={onNewChat}
          title="New Chat"
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/10 bg-white/5 text-slate-200 transition hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-indigo-200"
        >
          <Plus className="h-4 w-4" />
        </button>
      </div>

      {/* Navigation Tabs */}
      <div className="grid grid-cols-2 gap-1.5 px-3 pb-3">
        {navItems.map((item) => {
          const Icon = item.icon
          const active = activeTab === item.id
          return (
            <button
              key={item.id}
              onClick={() => onTabChange(item.id)}
              className={`flex items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium transition ${
                active
                  ? 'bg-indigo-500/20 text-indigo-200 ring-1 ring-indigo-400/30'
                  : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
              }`}
            >
              <span className="flex items-center gap-1.5">
                <Icon className="h-3.5 w-3.5" />
                {item.label}
              </span>
              {item.badge !== undefined && (
                <span className="rounded-full bg-white/10 px-1.5 py-0.5 text-[10px] text-slate-300">
                  {item.badge}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {/* Search Chats */}
      <div className="px-3 pb-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-500" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search conversations..."
            className="w-full rounded-lg border border-white/8 bg-[#141826] py-1.5 pl-8 pr-3 text-xs text-slate-200 placeholder-slate-500 outline-none focus:border-indigo-400/40"
          />
        </div>
      </div>

      {/* Conversation List */}
      <div className="flex-1 overflow-y-auto px-2 py-1">
        {conversations.length === 0 ? (
          <div className="px-3 py-6 text-center text-xs text-slate-500">
            No conversations yet. Start a new chat with Penelope.
          </div>
        ) : (
          <div className="space-y-0.5">
            {conversations.map((conv) => {
              const selected = activeTab === 'chat' && activeConversationId === conv.id
              return (
                <div
                  key={conv.id}
                  onClick={() => {
                    onSelectConversation(conv.id)
                    onTabChange('chat')
                  }}
                  className={`group flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-xs transition ${
                    selected
                      ? 'bg-white/10 text-slate-100'
                      : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
                  }`}
                >
                  <span className="truncate pr-2">{conv.title}</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      onDeleteConversation(conv.id)
                    }}
                    title="Delete chat"
                    className="hidden shrink-0 rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300 group-hover:block"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Strict Local Badge Footer */}
      <div className="border-t border-white/8 px-3.5 py-3">
        <div className="flex items-center gap-2 rounded-lg bg-emerald-500/10 px-2.5 py-2 ring-1 ring-emerald-500/20">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
          <div className="min-w-0">
            <div className="text-[11px] font-medium text-emerald-300">100% Local Models</div>
            <div className="truncate text-[10px] text-emerald-400/75">
              Loopback LM Studio · RX 7800 XT
            </div>
          </div>
        </div>
      </div>
    </aside>
  )
}
