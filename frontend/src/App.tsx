import { useCallback, useEffect, useRef, useState } from 'react'
import { api, streamChat } from './api'
import { CadStudioPanel } from './components/CadStudioPanel'
import { ChatView, type StreamingDraft } from './components/ChatView'
import { DesktopOperatorPanel } from './components/DesktopOperatorPanel'
import { FloatingVideoPip, type FloatingPipPayload } from './components/FloatingVideoPip'
import { HomeDashboard } from './components/HomeDashboard'
import { KnowledgePanel } from './components/KnowledgePanel'
import { MemoryPanel } from './components/MemoryPanel'
import { PrivateBrowserPanel } from './components/PrivateBrowserPanel'
import { SettingsPanel } from './components/SettingsPanel'
import { Sidebar } from './components/Sidebar'
import { TopBar } from './components/TopBar'
import { VideoBrowserPanel, type VideoBrowseCategory } from './components/VideoBrowserPanel'
import type {
  AIActivityStatus,
  Attachment,
  ChatMessage,
  Citation,
  Conversation,
  PendingApproval,
  SidebarTab,
  SystemStatus,
  ToolEvent,
} from './types'

export default function App() {
  const [navHistory, setNavHistory] = useState<SidebarTab[]>(['home'])
  const [navIndex, setNavIndex] = useState(0)
  const activeTab = navHistory[navIndex] || 'home'

  const navigateToTab = useCallback(
    (tab: SidebarTab) => {
      if (tab === navHistory[navIndex]) return
      const next = [...navHistory.slice(0, navIndex + 1), tab]
      setNavHistory(next)
      setNavIndex(next.length - 1)
    },
    [navHistory, navIndex],
  )

  const handleGlobalBack = () => {
    if (navIndex > 0) setNavIndex((i) => i - 1)
  }

  const handleGlobalForward = () => {
    if (navIndex < navHistory.length - 1) setNavIndex((i) => i + 1)
  }

  const [status, setStatus] = useState<SystemStatus | null>(null)
  const [aiActivity, setAiActivity] = useState<AIActivityStatus | null>(null)
  const [routeMode, setRouteMode] = useState('auto')
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [searchQuery, setSearchQuery] = useState('')
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])

  const [draft, setDraft] = useState<StreamingDraft | null>(null)
  const [isStreaming, setIsStreaming] = useState(false)
  const [busyVram, setBusyVram] = useState(false)
  const [memoryToast, setMemoryToast] = useState<string | null>(null)
  const [errorBanner, setErrorBanner] = useState<string | null>(null)
  const [googleNotice, setGoogleNotice] = useState<string | null>(null)
  const [videoInitialCategory, setVideoInitialCategory] = useState<VideoBrowseCategory | null>(null)
  const [floatingPip, setFloatingPip] = useState<FloatingPipPayload | null>(null)

  const abortRef = useRef<AbortController | null>(null)

  const refreshStatus = useCallback(async () => {
    try {
      const s = await api.getStatus()
      setStatus(s)
      if (s.ai_activity) setAiActivity(s.ai_activity)
    } catch {
      // Backend might still be starting
    }
  }, [])

  // Ultra-fast RAM-backed polling (1s) so TopBar AI Activity indicator updates live across every tab
  useEffect(() => {
    let alive = true
    const poll = async () => {
      try {
        const act = await api.getAiActivity()
        if (alive) setAiActivity(act)
      } catch {
        // ignore transient errors
      }
    }
    poll()
    const id = window.setInterval(poll, 1000)
    return () => {
      alive = false
      window.clearInterval(id)
    }
  }, [])

  // Reflect active AI working status in the browser tab title too
  useEffect(() => {
    const active = Boolean(aiActivity?.active || isStreaming)
    if (active) {
      const lbl = aiActivity?.label || 'AI Working'
      document.title = `⚡ ${lbl} · Penelope`
    } else {
      document.title = 'Penelope — Local AI Assistant'
    }
  }, [aiActivity?.active, aiActivity?.label, isStreaming])

  const refreshConversations = useCallback(async (q = '') => {
    try {
      const list = await api.listConversations(q)
      setConversations(list)
    } catch {
      // ignore
    }
  }, [])

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.get('google') === 'connected') {
      setGoogleNotice('Signed in to Google! Gmail, Google Drive, and Calendar tools are now active.')
      navigateToTab('settings')
      window.history.replaceState({}, '', '/')
    } else if (params.get('google_error')) {
      setGoogleNotice(`Google sign-in error: ${params.get('google_error')}`)
      navigateToTab('settings')
      window.history.replaceState({}, '', '/')
    }
    refreshStatus()
    refreshConversations()
    const timer = setInterval(refreshStatus, 12000)
    return () => clearInterval(timer)
  }, [refreshStatus, refreshConversations])

  useEffect(() => {
    refreshConversations(searchQuery)
  }, [searchQuery, refreshConversations])

  const loadMessages = useCallback(async (cid: string) => {
    const msgs = await api.getMessages(cid)
    setMessages(msgs)
  }, [])

  const handleSelectConversation = async (id: string) => {
    setActiveConversationId(id)
    setErrorBanner(null)
    await loadMessages(id)
  }

  const handleNewChat = async () => {
    const conv = await api.createConversation('New Chat')
    setConversations((prev) => [conv, ...prev])
    setActiveConversationId(conv.id)
    setMessages([])
    navigateToTab('chat')
    setErrorBanner(null)
  }

  const handleDeleteConversation = async (id: string) => {
    await api.deleteConversation(id)
    setConversations((prev) => prev.filter((c) => c.id !== id))
    if (activeConversationId === id) {
      setActiveConversationId(null)
      setMessages([])
    }
  }

  const handleToggleWeb = async (enabled: boolean) => {
    const res = await api.setWebToggle(enabled)
    setStatus((prev) => (prev ? { ...prev, web_access_enabled: res.web_access_enabled } : prev))
  }

  const handleFreeVram = async () => {
    setBusyVram(true)
    try {
      await api.freeVram(false)
      await refreshStatus()
    } finally {
      setBusyVram(false)
    }
  }

  const handleCaptureScreen = async (): Promise<Attachment | null> => {
    try {
      const shot = await api.captureScreen(1)
      return { name: shot.name, mime: shot.mime, data_url: shot.data_url }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Screen capture failed')
      return null
    }
  }

  const handleResolveApproval = async (approvalId: string, approved: boolean) => {
    setDraft((prev) =>
      prev && prev.pendingApproval?.approval_id === approvalId
        ? { ...prev, pendingApproval: { ...prev.pendingApproval, resolving: true } }
        : prev,
    )
    try {
      await api.resolveApproval(approvalId, approved)
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Failed to send approval decision')
    }
  }

  const handleSend = async (payload: {
    text: string
    attachments: Attachment[]
    deepThink: boolean
    useRag: boolean
    useTools: boolean
  }) => {
    setErrorBanner(null)
    setMemoryToast(null)

    let cid = activeConversationId
    if (!cid) {
      const conv = await api.createConversation('New Chat')
      cid = conv.id
      setActiveConversationId(cid)
      setConversations((prev) => [conv, ...prev])
    }

    const controller = new AbortController()
    abortRef.current = controller
    setIsStreaming(true)
    setDraft({
      statusText: 'Routing to local model...',
      routeModel: '',
      routeReason: '',
      content: '',
      reasoning: '',
      citations: [],
      toolEvents: [],
      pendingApproval: null,
    })

    try {
      await streamChat(
        {
          conversation_id: cid,
          message: payload.text,
          attachments: payload.attachments,
          route_mode: routeMode,
          deep_think: payload.deepThink,
          use_rag: payload.useRag,
          use_tools: payload.useTools,
        },
        {
          signal: controller.signal,
          onEvent: (event, data) => {
            if (event === 'user_saved') {
              const msg = data.message as ChatMessage
              setMessages((prev) => [...prev, msg])
            } else if (event === 'route') {
              setDraft((prev) =>
                prev
                  ? {
                      ...prev,
                      routeModel: String(data.model_key || ''),
                      routeReason: String(data.reason || ''),
                      statusText: String(data.reason || 'Selected local model'),
                    }
                  : prev,
              )
            } else if (event === 'status') {
              setDraft((prev) =>
                prev ? { ...prev, statusText: String(data.message || '') } : prev,
              )
            } else if (event === 'citations') {
              const cits = (data.citations as Citation[]) || []
              setDraft((prev) => (prev ? { ...prev, citations: cits } : prev))
            } else if (event === 'reasoning') {
              const chunk = String(data.text || '')
              setDraft((prev) =>
                prev ? { ...prev, reasoning: prev.reasoning + chunk } : prev,
              )
            } else if (event === 'token') {
              const chunk = String(data.text || '')
              setDraft((prev) => (prev ? { ...prev, content: prev.content + chunk } : prev))
            } else if (event === 'approval_required') {
              const pending: PendingApproval = {
                approval_id: String(data.approval_id || ''),
                call_id: String(data.call_id || ''),
                tool_name: String(data.tool_name || ''),
                arguments: (data.arguments as Record<string, unknown>) || {},
                preview: String(data.preview || ''),
              }
              setDraft((prev) =>
                prev
                  ? {
                      ...prev,
                      statusText: `Waiting for approval: ${pending.tool_name}`,
                      pendingApproval: pending,
                    }
                  : prev,
              )
            } else if (event === 'tool_call') {
              setDraft((prev) =>
                prev ? { ...prev, statusText: `Running tool: ${String(data.tool_name || '')}` } : prev,
              )
            } else if (event === 'tool_result') {
              const ev = data as unknown as ToolEvent
              setDraft((prev) =>
                prev
                  ? {
                      ...prev,
                      pendingApproval: null,
                      toolEvents: [...prev.toolEvents, ev],
                    }
                  : prev,
              )
            } else if (event === 'conversation_renamed') {
              const id = String(data.id || '')
              const title = String(data.title || '')
              setConversations((prev) =>
                prev.map((c) => (c.id === id ? { ...c, title } : c)),
              )
            } else if (event === 'memory_saved') {
              const mem = data.memory as { content?: string }
              if (mem?.content) {
                setMemoryToast(mem.content)
                refreshStatus()
              }
            } else if (event === 'error') {
              setErrorBanner(String(data.message || 'Unknown local error'))
            } else if (event === 'done') {
              const msg = data.message as ChatMessage
              setMessages((prev) => [...prev, msg])
              setDraft(null)
              refreshStatus()
              refreshConversations(searchQuery)
            }
          },
        },
      )
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setErrorBanner(err instanceof Error ? err.message : 'Streaming failed')
      }
      setDraft(null)
    } finally {
      setIsStreaming(false)
      abortRef.current = null
    }
  }

  const handleStop = () => {
    abortRef.current?.abort()
    setIsStreaming(false)
    setDraft(null)
  }

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#0b0d14] text-slate-100">
      <Sidebar
        activeTab={activeTab}
        onTabChange={navigateToTab}
        conversations={conversations}
        activeConversationId={activeConversationId}
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        onSelectConversation={handleSelectConversation}
        onNewChat={handleNewChat}
        onDeleteConversation={handleDeleteConversation}
        status={status}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          status={status}
          aiActivity={aiActivity}
          isChatStreaming={isStreaming}
          routeMode={routeMode}
          canGoBack={navIndex > 0}
          canGoForward={navIndex < navHistory.length - 1}
          isHome={activeTab === 'home'}
          onBack={handleGlobalBack}
          onForward={handleGlobalForward}
          onHome={() => navigateToTab('home')}
          onRouteModeChange={setRouteMode}
          onToggleWeb={handleToggleWeb}
          onFreeVram={handleFreeVram}
          onRefreshStatus={refreshStatus}
          onOpenGoogleSettings={() => navigateToTab('settings')}
          busyVram={busyVram}
        />

        <main className="min-h-0 flex-1 overflow-hidden">
          {activeTab === 'home' && (
            <HomeDashboard
              status={status}
              recentConversations={conversations}
              onNavigate={navigateToTab}
              onOpenVideoCategory={(cat) => {
                setVideoInitialCategory(cat)
                navigateToTab('videos')
              }}
              onSelectConversation={async (id) => {
                await handleSelectConversation(id)
                navigateToTab('chat')
              }}
              onQuickChat={async (prompt) => {
                const conv = await api.createConversation('New Chat')
                setConversations((prev) => [conv, ...prev])
                setActiveConversationId(conv.id)
                setMessages([])
                navigateToTab('chat')
                handleSend({
                  text: prompt,
                  attachments: [],
                  deepThink: false,
                  useRag: true,
                  useTools: true,
                })
              }}
            />
          )}
          {activeTab === 'chat' && (
            <ChatView
              messages={messages}
              draft={draft}
              isStreaming={isStreaming}
              memoryToast={memoryToast}
              errorBanner={errorBanner}
              onSend={handleSend}
              onStop={handleStop}
              onCaptureScreen={handleCaptureScreen}
              onResolveApproval={handleResolveApproval}
            />
          )}
          {activeTab === 'pilot' && <DesktopOperatorPanel />}
          {activeTab === 'cad' && (
            <CadStudioPanel installedModels={status?.lmstudio.installed_models || []} />
          )}
          {activeTab === 'browser' && (
            <PrivateBrowserPanel
              onPopOutPip={(payload) => setFloatingPip(payload)}
              onAskPenelopeAboutPage={async (prompt) => {
                const conv = await api.createConversation('Web Page Discussion')
                setConversations((prev) => [conv, ...prev])
                setActiveConversationId(conv.id)
                setMessages([])
                navigateToTab('chat')
                handleSend({
                  text: prompt,
                  attachments: [],
                  deepThink: false,
                  useRag: false,
                  useTools: true,
                })
              }}
            />
          )}
          {activeTab === 'videos' && (
            <VideoBrowserPanel
              initialCategory={videoInitialCategory}
              onClearInitialCategory={() => setVideoInitialCategory(null)}
              onPopOutPip={(payload) => setFloatingPip(payload)}
              onAskPenelopeAboutVideo={async (prompt) => {
                const conv = await api.createConversation('Video Discussion')
                setConversations((prev) => [conv, ...prev])
                setActiveConversationId(conv.id)
                setMessages([])
                navigateToTab('chat')
                handleSend({
                  text: prompt,
                  attachments: [],
                  deepThink: false,
                  useRag: false,
                  useTools: true,
                })
              }}
            />
          )}
          {activeTab === 'knowledge' && <KnowledgePanel onStatusChanged={refreshStatus} />}
          {activeTab === 'memory' && <MemoryPanel onStatusChanged={refreshStatus} />}
          {activeTab === 'settings' && (
            <SettingsPanel
              installedModels={status?.lmstudio.installed_models || []}
              googleNotice={googleNotice}
              onSaved={() => refreshStatus()}
              onGoogleChanged={() => refreshStatus()}
            />
          )}
        </main>
      </div>

      {/* Persistent Draggable Lower-Right Picture-in-Picture Dock (survives all tab switches!) */}
      <FloatingVideoPip
        item={floatingPip}
        onClose={() => setFloatingPip(null)}
        onReturnToTab={(tab) => navigateToTab(tab)}
      />
    </div>
  )
}
