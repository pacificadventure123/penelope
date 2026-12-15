import { useCallback, useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  ExternalLink,
  Flame,
  Globe,
  Home,
  ImageOff,
  Lock,
  MessageSquarePlus,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { VPNStatus } from '../types'

interface PrivateBrowserPanelProps {
  onAskPenelopeAboutPage: (prompt: string) => void
}

interface BrowserTab {
  id: string
  title: string
  url: string
  inputUrl: string
  html: string
  readerText: string
  blockedTrackers: number
  history: string[]
  historyIndex: number
  loading: boolean
  error: string | null
  summary: { text: string; model: string } | null
  summarizing: boolean
}

function createBlankTab(): BrowserTab {
  return {
    id: `tab_${Math.random().toString(36).slice(2, 9)}`,
    title: 'New Private Tab',
    url: '',
    inputUrl: '',
    html: '',
    readerText: '',
    blockedTrackers: 0,
    history: [],
    historyIndex: -1,
    loading: false,
    error: null,
    summary: null,
    summarizing: false,
  }
}

const QUICK_SITES = [
  { label: 'YouTube (Ad-Free)', cat: 'Video', target: 'https://www.youtube.com/' },
  { label: 'Wikipedia', cat: 'Reference', target: 'https://en.wikipedia.org/wiki/Artificial_intelligence' },
  { label: 'Python Docs', cat: 'Reference', target: 'https://docs.python.org/3/' },
  { label: 'BBC News', cat: 'News', target: 'https://www.bbc.com/news' },
  { label: 'NPR News', cat: 'News', target: 'https://feeds.npr.org/1001/rss.xml' },
  { label: 'Al Jazeera', cat: 'News', target: 'https://www.aljazeera.com/xml/rss/all.xml' },
  { label: 'Hacker News', cat: 'Tech', target: 'https://news.ycombinator.com/' },
  { label: 'GitHub', cat: 'Tech', target: 'https://github.com/fastapi/fastapi' },
  { label: 'Lobste.rs', cat: 'Community', target: 'https://lobste.rs/' },
  { label: 'Slashdot', cat: 'Community', target: 'https://slashdot.org/' },
  { label: 'MarketWatch', cat: 'Finance', target: 'https://feeds.content.dowjones.io/public/rss/mw_topstories' },
  { label: 'SEC Filings', cat: 'Finance', target: 'https://www.sec.gov/news/pressreleases.rss' },
  { label: 'arXiv AI', cat: 'Education', target: 'https://arxiv.org/list/cs.AI/recent' },
  { label: 'MIT OCW', cat: 'Education', target: 'https://ocw.mit.edu/' },
  { label: 'BBC Sport', cat: 'Sports', target: 'https://feeds.bbci.co.uk/sport/rss.xml' },
  { label: 'IGN Gaming', cat: 'Gaming', target: 'https://feeds.feedburner.com/ign/all' },
  { label: 'PC Gamer', cat: 'Gaming', target: 'https://www.pcgamer.com/rss/' },
  { label: 'WHO Health', cat: 'Health', target: 'https://www.who.int/rss-feeds/news-english.xml' },
  { label: 'MedlinePlus', cat: 'Health', target: 'https://medlineplus.gov/' },
  { label: 'NPR Music', cat: 'Music', target: 'https://feeds.npr.org/1039/rss.xml' },
  { label: 'Pitchfork', cat: 'Music', target: 'https://pitchfork.com/feed/feed-news/rss' },
  { label: 'Atlas Obscura', cat: 'Travel', target: 'https://www.atlasobscura.com/feeds/latest' },
  { label: 'National Parks', cat: 'Travel', target: 'https://www.nps.gov/index.htm' },
  { label: 'Smithsonian', cat: 'History', target: 'https://www.smithsonianmag.com/rss/latest_articles/' },
  { label: 'Library of Congress', cat: 'History', target: 'https://www.loc.gov/' },
  { label: 'NASA Space', cat: 'Science', target: 'https://www.nasa.gov/news-release/feed/' },
  { label: 'Project Gutenberg', cat: 'Books', target: 'https://www.gutenberg.org/' },
  { label: 'LWN Linux', cat: 'Open Source', target: 'https://lwn.net/' },
  { label: 'National Weather', cat: 'Weather', target: 'https://www.weather.gov/' },
  { label: 'Check Exit IP', cat: 'Privacy', target: 'https://ipwho.is/' },
]

export function PrivateBrowserPanel({ onAskPenelopeAboutPage }: PrivateBrowserPanelProps) {
  const [tabs, setTabs] = useState<BrowserTab[]>(() => [createBlankTab()])
  const [activeTabId, setActiveTabId] = useState<string>(() => tabs[0].id)

  const [readerMode, setReaderMode] = useState(false)
  const [blockImages, setBlockImages] = useState(false)

  // VPN State
  const [vpn, setVpn] = useState<VPNStatus | null>(null)
  const [vpnOpen, setVpnOpen] = useState(false)
  const [vpnBusy, setVpnBusy] = useState(false)
  const [vpnMode, setVpnMode] = useState('system')
  const [proxyUrl, setProxyUrl] = useState('')
  const [killSwitch, setKillSwitch] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const activeTab = tabs.find((t) => t.id === activeTabId) || tabs[0]

  const refreshVpn = useCallback(async (lookupIp = true) => {
    setVpnBusy(true)
    try {
      const [st, settings] = await Promise.all([api.getVPNStatus(lookupIp), api.getSettings()])
      setVpn(st)
      setVpnMode(settings.vpn_mode || 'system')
      setProxyUrl(settings.vpn_proxy_url || '')
      setKillSwitch(Boolean(settings.vpn_kill_switch))
    } catch {
      // ignore
    } finally {
      setVpnBusy(false)
    }
  }, [])

  useEffect(() => {
    refreshVpn(true)
  }, [refreshVpn])

  const updateTab = useCallback((tabId: string, updater: (t: BrowserTab) => BrowserTab) => {
    setTabs((prev) => prev.map((t) => (t.id === tabId ? updater(t) : t)))
  }, [])

  const navigateTab = useCallback(
    async (
      tabId: string,
      target: string,
      options?: { pushHistory?: boolean; overrideReader?: boolean; overrideBlockImg?: boolean },
    ) => {
      const clean = target.trim()
      if (!clean) return
      const pushHistory = options?.pushHistory ?? true
      const useReader = options?.overrideReader ?? readerMode
      const useBlockImg = options?.overrideBlockImg ?? blockImages

      updateTab(tabId, (t) => ({
        ...t,
        inputUrl: clean,
        loading: true,
        error: null,
        summary: null,
      }))

      try {
        const res = await api.browserNavigate({
          target: clean,
          block_images: useBlockImg,
          reader_mode: useReader,
        })
        if (res.vpn) setVpn((prev) => ({ ...(prev || res.vpn), ...res.vpn }))
        updateTab(tabId, (t) => {
          const nextHistory = pushHistory
            ? [...t.history.slice(0, t.historyIndex + 1), res.final_url]
            : t.history
          const nextIdx = pushHistory ? nextHistory.length - 1 : t.historyIndex
          return {
            ...t,
            title: res.title || res.final_url,
            url: res.final_url,
            inputUrl: res.final_url,
            html: res.html,
            readerText: res.reader_text,
            blockedTrackers: res.blocked_trackers,
            history: nextHistory,
            historyIndex: nextIdx,
            loading: false,
            error: null,
          }
        })
      } catch (err) {
        updateTab(tabId, (t) => ({
          ...t,
          loading: false,
          error: err instanceof Error ? err.message : 'Failed to load page',
        }))
      }
    },
    [readerMode, blockImages, updateTab],
  )

  // Listen to in-iframe link clicks so navigation stays inside Penelope's Private Browser
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      if (ev.data && ev.data.type === 'penelope-browser-nav' && typeof ev.data.url === 'string') {
        navigateTab(activeTabId, ev.data.url)
      }
    }
    window.addEventListener('message', onMsg)
    return () => window.removeEventListener('message', onMsg)
  }, [activeTabId, navigateTab])

  const handleTabHome = () => {
    updateTab(activeTab.id, (t) => ({
      ...t,
      title: 'New Private Tab',
      url: '',
      inputUrl: '',
      html: '',
      readerText: '',
      blockedTrackers: 0,
      error: null,
      summary: null,
    }))
  }

  const handleBack = () => {
    if (activeTab.historyIndex <= 0) return
    const nextIdx = activeTab.historyIndex - 1
    const url = activeTab.history[nextIdx]
    updateTab(activeTab.id, (t) => ({ ...t, historyIndex: nextIdx }))
    navigateTab(activeTab.id, url, { pushHistory: false })
  }

  const handleForward = () => {
    if (activeTab.historyIndex >= activeTab.history.length - 1) return
    const nextIdx = activeTab.historyIndex + 1
    const url = activeTab.history[nextIdx]
    updateTab(activeTab.id, (t) => ({ ...t, historyIndex: nextIdx }))
    navigateTab(activeTab.id, url, { pushHistory: false })
  }

  const handleNewTab = () => {
    const t = createBlankTab()
    setTabs((prev) => [...prev, t])
    setActiveTabId(t.id)
  }

  const handleCloseTab = (id: string) => {
    setTabs((prev) => {
      const remaining = prev.filter((t) => t.id !== id)
      if (remaining.length === 0) {
        const fresh = createBlankTab()
        setActiveTabId(fresh.id)
        return [fresh]
      }
      if (activeTabId === id) {
        setActiveTabId(remaining[remaining.length - 1].id)
      }
      return remaining
    })
  }

  const handleSaveVpn = async (
    nextMode = vpnMode,
    nextProxy = proxyUrl,
    nextKill = killSwitch,
  ) => {
    setVpnBusy(true)
    try {
      const st = await api.updateVPNConfig({
        vpn_mode: nextMode,
        vpn_proxy_url: nextProxy,
        vpn_kill_switch: nextKill,
      })
      setVpn(st)
      setVpnMode(st.mode)
      setKillSwitch(st.kill_switch)
      setNotice(`VPN updated: ${st.vpn_label}`)
      setTimeout(() => setNotice(null), 2500)
    } finally {
      setVpnBusy(false)
    }
  }

  const handleTailscaleExit = async (ip: string) => {
    setVpnBusy(true)
    try {
      const st = await api.setTailscaleExitNode(ip)
      setVpn(st)
      setNotice(ip ? `Routed via Tailscale Exit Node ${ip}` : 'Disconnected Tailscale Exit Node')
      setTimeout(() => setNotice(null), 2500)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Tailscale exit node change failed')
    } finally {
      setVpnBusy(false)
    }
  }

  const handleTorConnect = async () => {
    setVpnBusy(true)
    setNotice('Starting built-in open-source Tor tunnel (first bootstrap takes ~5–15s)...')
    try {
      const st = await api.torConnect()
      setVpn(st)
      setVpnMode('tor')
      setNotice(
        st.exit_ip
          ? `Built-in Tor VPN Connected! Masked Exit IP: ${st.exit_ip}${st.country ? ` (${st.country})` : ''}`
          : 'Built-in Tor VPN Connected!',
      )
      setTimeout(() => setNotice(null), 4500)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Failed to start built-in Tor')
    } finally {
      setVpnBusy(false)
    }
  }

  const handleTorDisconnect = async () => {
    setVpnBusy(true)
    try {
      const st = await api.torDisconnect()
      setVpn(st)
      setVpnMode(st.mode)
      setNotice('Built-in Tor VPN disconnected.')
      setTimeout(() => setNotice(null), 2500)
    } finally {
      setVpnBusy(false)
    }
  }

  const handleTorNewIp = async () => {
    setVpnBusy(true)
    setNotice('Switching Tor exit circuit for a new IP...')
    try {
      const st = await api.torNewIp()
      setVpn(st)
      setNotice(
        st.exit_ip
          ? `New Exit IP: ${st.exit_ip}${st.country ? ` (${st.country})` : ''}`
          : 'Switched to a fresh Tor circuit!',
      )
      setTimeout(() => setNotice(null), 4000)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Could not switch Tor IP')
    } finally {
      setVpnBusy(false)
    }
  }

  const handleOpenIsolatedWindow = async () => {
    const target = activeTab.url || activeTab.inputUrl || 'https://duckduckgo.com'
    try {
      const res = await api.browserLaunchEphemeral(target)
      setNotice(
        `Opened isolated ${res.browser} window (${res.proxy_applied ? 'VPN proxy enforced' : res.vpn_label}). Click Burn Session to wipe its temp profile.`,
      )
      setTimeout(() => setNotice(null), 4500)
    } catch (err) {
      updateTab(activeTab.id, (t) => ({
        ...t,
        error: err instanceof Error ? err.message : 'Could not open isolated window',
      }))
    }
  }

  const handleBurnSession = async () => {
    const res = await api.browserBurnSession()
    const fresh = createBlankTab()
    setTabs([fresh])
    setActiveTabId(fresh.id)
    setNotice(
      `Session burned: cleared all tabs, in-memory history, and wiped ${res.profiles_wiped} temporary browser profile(s).`,
    )
    setTimeout(() => setNotice(null), 3500)
  }

  const handleSummarize = async () => {
    if (!activeTab.readerText) return
    updateTab(activeTab.id, (t) => ({ ...t, summarizing: true }))
    try {
      const res = await api.browserSummarizePage({
        title: activeTab.title,
        url: activeTab.url,
        text: activeTab.readerText,
      })
      updateTab(activeTab.id, (t) => ({
        ...t,
        summarizing: false,
        summary: { text: res.summary, model: res.model_used },
      }))
    } catch (err) {
      updateTab(activeTab.id, (t) => ({
        ...t,
        summarizing: false,
        error: err instanceof Error ? err.message : 'Local summary failed',
      }))
    }
  }

  const handleAskInChat = () => {
    if (!activeTab.url) return
    const prompt = `I'm reading this page in Penelope's Private Browser:\nTitle: ${activeTab.title}\nURL: ${activeTab.url}\n\nExtracted page text:\n${activeTab.readerText.slice(0, 7000)}\n\nSummarize the key insights and let me know what I should look at closer.`
    onAskPenelopeAboutPage(prompt)
  }

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#0b0d14]">
      {/* VPN Shield & Privacy HUD */}
      <div className="shrink-0 border-b border-white/8 bg-[#0e121e] px-4 py-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {/* Live VPN Shield Status */}
            <button
              onClick={() => setVpnOpen((v) => !v)}
              className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                vpn?.vpn_active
                  ? 'bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/35 hover:bg-emerald-500/22'
                  : 'bg-amber-500/15 text-amber-200 ring-1 ring-amber-400/35 hover:bg-amber-500/22'
              }`}
            >
              {vpn?.vpn_active ? (
                <ShieldCheck className="h-3.5 w-3.5" />
              ) : (
                <ShieldAlert className="h-3.5 w-3.5" />
              )}
              <span>{vpn ? vpn.vpn_label : 'Checking VPN...'}</span>
              <SlidersHorizontal className="ml-0.5 h-3 w-3 opacity-70" />
            </button>

            {/* 1-Click Built-In Open-Source Tor VPN Button */}
            {vpn?.tor_installed && (
              vpn.mode === 'tor' && vpn.vpn_active ? (
                <div className="flex items-center gap-1.5">
                  <button
                    disabled={vpnBusy}
                    onClick={handleTorNewIp}
                    title="Request a brand-new Tor exit node & IP address"
                    className="rounded-lg border border-indigo-400/35 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-semibold text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-50"
                  >
                    Switch IP
                  </button>
                  <button
                    disabled={vpnBusy}
                    onClick={handleTorDisconnect}
                    className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-medium text-slate-300 transition hover:bg-rose-500/20 hover:text-rose-200 disabled:opacity-50"
                  >
                    Disconnect
                  </button>
                </div>
              ) : (
                <button
                  disabled={vpnBusy}
                  onClick={handleTorConnect}
                  title="Start Penelope's built-in open-source Tor network tunnel (100% free, no account)"
                  className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-1 text-[11px] font-semibold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-50"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{vpnBusy ? 'Connecting...' : 'Connect Built-in VPN'}</span>
                </button>
              )
            )}

            {/* Live Exit IP & Location */}
            {vpn?.exit_ip && (
              <div className="hidden items-center gap-1.5 rounded-lg border border-white/8 bg-[#141928] px-2.5 py-1 text-[11px] text-slate-300 md:flex">
                <span className="font-mono text-indigo-300">{vpn.exit_ip}</span>
                {(vpn.city || vpn.country) && (
                  <span className="text-slate-400">
                    · {[vpn.city, vpn.country].filter(Boolean).join(', ')}
                  </span>
                )}
              </div>
            )}

            <button
              disabled={vpnBusy}
              onClick={() => refreshVpn(true)}
              title="Re-verify Exit IP & VPN status"
              className="rounded-lg border border-white/8 p-1.5 text-slate-400 hover:bg-white/10 hover:text-slate-200 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${vpnBusy ? 'animate-spin' : ''}`} />
            </button>
          </div>

          <div className="flex items-center gap-2">
            {/* Kill-Switch Toggle */}
            <button
              onClick={() => handleSaveVpn(vpnMode, proxyUrl, !killSwitch)}
              title="When ON, blocks all browsing unless a verified VPN tunnel or proxy is active"
              className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${
                killSwitch
                  ? 'bg-rose-500/20 text-rose-200 ring-1 ring-rose-400/40'
                  : 'border border-white/10 bg-[#141928] text-slate-400 hover:text-slate-200'
              }`}
            >
              <Lock className="h-3 w-3" />
              <span>Kill-Switch: {killSwitch ? 'ON' : 'OFF'}</span>
            </button>

            {/* Burn Session Button */}
            <button
              onClick={handleBurnSession}
              title="Instantly clear all tabs, history, and wipe temporary isolated browser profiles"
              className="flex items-center gap-1.5 rounded-lg bg-rose-500/18 px-2.5 py-1 text-[11px] font-semibold text-rose-200 ring-1 ring-rose-500/35 transition hover:bg-rose-500/30"
            >
              <Flame className="h-3.5 w-3.5" />
              <span>Burn Session</span>
            </button>
          </div>
        </div>

        {/* Expandable Real VPN Configuration Drawer */}
        {vpnOpen && (
          <div className="mt-2.5 rounded-xl border border-white/10 bg-[#121726] p-3.5 text-xs">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="font-semibold text-slate-200">
                VPN &amp; Proxy Tunnel Routing (Real Network Tunnel)
              </div>
              <button
                onClick={() => setVpnOpen(false)}
                className="text-slate-400 hover:text-slate-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid gap-3 md:grid-cols-4">
              {(
                [
                  {
                    id: 'system',
                    title: 'Auto / System VPN',
                    desc: 'Uses WireGuard, Mullvad, ProtonVPN, NordVPN, or Tailscale',
                  },
                  {
                    id: 'tailscale',
                    title: 'Tailscale Exit Node',
                    desc: vpn?.tailscale.installed
                      ? `${vpn.tailscale.exit_nodes.length} exit node(s) available`
                      : 'Tailscale not detected',
                  },
                  {
                    id: 'proxy',
                    title: 'SOCKS5 / HTTP Proxy',
                    desc: 'Per-app VPN proxy (Mullvad/Nord/custom) without affecting Windows',
                  },
                  {
                    id: 'tor',
                    title: 'Tor Onion Proxy',
                    desc: 'Routes through local Tor SOCKS5 (127.0.0.1:9050 / 9150)',
                  },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  onClick={() => {
                    setVpnMode(opt.id)
                    if (opt.id === 'tor') {
                      handleTorConnect()
                    } else if (opt.id !== 'proxy') {
                      handleSaveVpn(opt.id, proxyUrl, killSwitch)
                    }
                  }}
                  className={`rounded-lg border p-2.5 text-left transition ${
                    vpnMode === opt.id
                      ? 'border-indigo-400/50 bg-indigo-500/15 text-indigo-100'
                      : 'border-white/8 bg-[#0b0e18] text-slate-300 hover:border-white/20'
                  }`}
                >
                  <div className="font-semibold">{opt.title}</div>
                  <div className="mt-0.5 text-[10.5px] text-slate-400">{opt.desc}</div>
                </button>
              ))}
            </div>

            {vpnMode === 'proxy' && (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={proxyUrl}
                  onChange={(e) => setProxyUrl(e.target.value)}
                  placeholder="socks5h://user:pass@proxy-host:1080 or http://127.0.0.1:8080"
                  className="min-w-[260px] flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-1.5 font-mono text-xs text-slate-100 outline-none focus:border-indigo-400/50"
                />
                <button
                  disabled={vpnBusy}
                  onClick={() => handleSaveVpn('proxy', proxyUrl, killSwitch)}
                  className="rounded-lg bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50"
                >
                  Apply Proxy &amp; Test IP
                </button>
              </div>
            )}

            {vpnMode === 'tailscale' && (
              <div className="mt-3 rounded-lg border border-white/8 bg-[#0b0e18] p-2.5">
                {vpn?.tailscale.exit_nodes.length ? (
                  <div className="flex flex-wrap items-center gap-2">
                    {vpn.tailscale.exit_nodes.map((node) => (
                      <button
                        key={node.id}
                        disabled={vpnBusy || !node.online}
                        onClick={() => handleTailscaleExit(node.active ? '' : node.ip)}
                        className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                          node.active
                            ? 'bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-400/40'
                            : 'border border-white/10 bg-white/5 text-slate-300 hover:bg-white/10'
                        }`}
                      >
                        {node.name} {node.country ? `(${node.country})` : ''}{' '}
                        {node.active ? '· Connected' : ''}
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="text-[11px] text-slate-400">
                    Tailscale is running on your PC, but no Exit Nodes are configured on your
                    tailnet yet. Add a Tailscale Exit Node (or enable Tailscale&apos;s Mullvad
                    add-on) and click Refresh to route through it with 1 click.
                  </div>
                )}
              </div>
            )}

            {vpn?.error && (
              <div className="mt-2.5 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-200">
                {vpn.error}
              </div>
            )}

            {vpn?.exit_ip && (
              <div className="mt-2.5 text-[11px] text-slate-400">
                Current Exit IP: <span className="font-mono text-slate-200">{vpn.exit_ip}</span>
                {vpn.org ? ` · ISP/Org: ${vpn.org}` : ''}
                {vpn.country ? ` · ${[vpn.city, vpn.country].filter(Boolean).join(', ')}` : ''}
              </div>
            )}
          </div>
        )}

        {notice && (
          <div className="mt-2 rounded-lg border border-indigo-400/30 bg-indigo-500/12 px-3 py-1.5 text-[11px] text-indigo-200">
            {notice}
          </div>
        )}
      </div>

      {/* Private Tab Strip */}
      <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-white/8 bg-[#0c0f18] px-3 pt-1.5">
        {tabs.map((tab) => {
          const isActive = tab.id === activeTab.id
          return (
            <div
              key={tab.id}
              onClick={() => setActiveTabId(tab.id)}
              className={`group flex max-w-[200px] cursor-pointer items-center gap-2 rounded-t-lg border-x border-t px-3 py-1.5 text-[11px] transition ${
                isActive
                  ? 'border-white/10 bg-[#141928] text-slate-100'
                  : 'border-transparent bg-transparent text-slate-400 hover:bg-white/5 hover:text-slate-200'
              }`}
            >
              <Globe className="h-3 w-3 shrink-0 text-indigo-400" />
              <span className="truncate">{tab.loading ? 'Loading...' : tab.title}</span>
              <button
                onClick={(e) => {
                  e.stopPropagation()
                  handleCloseTab(tab.id)
                }}
                className="rounded p-0.5 text-slate-500 hover:bg-white/10 hover:text-slate-200"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          )
        })}
        <button
          onClick={handleNewTab}
          title="New Private Tab"
          className="mb-1 rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-slate-100"
        >
          <Plus className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Navigation Address Bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-white/8 bg-[#141928] px-3 py-2">
        <div className="flex items-center gap-0.5 rounded-lg border border-white/10 bg-[#0b0e18] p-0.5">
          <button
            disabled={activeTab.historyIndex <= 0}
            onClick={handleBack}
            title="Tab Back"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button
            disabled={activeTab.historyIndex >= activeTab.history.length - 1}
            onClick={handleForward}
            title="Tab Forward"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={handleTabHome}
            title="Private Browser Home"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10"
          >
            <Home className="h-3.5 w-3.5" />
          </button>
          <button
            disabled={!activeTab.url || activeTab.loading}
            onClick={() => navigateTab(activeTab.id, activeTab.url, { pushHistory: false })}
            title="Reload Page"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${activeTab.loading ? 'animate-spin' : ''}`} />
          </button>
        </div>

        {/* Address / Search Bar */}
        <input
          type="text"
          value={activeTab.inputUrl}
          onChange={(e) =>
            updateTab(activeTab.id, (t) => ({ ...t, inputUrl: e.target.value }))
          }
          onKeyDown={(e) => e.key === 'Enter' && navigateTab(activeTab.id, activeTab.inputUrl)}
          placeholder="Enter URL or private search query (zero cookies, zero trackers)..."
          className="min-w-[200px] flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/50"
        />

        {/* Privacy & AI Page Controls */}
        <button
          onClick={() => {
            const next = !readerMode
            setReaderMode(next)
            if (activeTab.url && !activeTab.url.startsWith('penelope://')) {
              navigateTab(activeTab.id, activeTab.url, {
                pushHistory: false,
                overrideReader: next,
              })
            }
          }}
          title="Distraction-free Reader Mode"
          className={`flex items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] font-medium transition ${
            readerMode
              ? 'bg-indigo-500/25 text-indigo-200 ring-1 ring-indigo-400/40'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <BookOpen className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Reader</span>
        </button>

        <button
          onClick={() => {
            const next = !blockImages
            setBlockImages(next)
            if (activeTab.url && !activeTab.url.startsWith('penelope://')) {
              navigateTab(activeTab.id, activeTab.url, {
                pushHistory: false,
                overrideBlockImg: next,
              })
            }
          }}
          title="Block all remote images for maximum privacy"
          className={`flex items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] font-medium transition ${
            blockImages
              ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-400/40'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <ImageOff className="h-3.5 w-3.5" />
        </button>

        {activeTab.readerText && (
          <>
            <button
              disabled={activeTab.summarizing}
              onClick={handleSummarize}
              title="Summarize this page locally with LM Studio"
              className="flex items-center gap-1 rounded-lg bg-indigo-500/20 px-2.5 py-1.5 text-[11px] font-semibold text-indigo-200 ring-1 ring-indigo-400/35 hover:bg-indigo-500/30 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span className="hidden md:inline">
                {activeTab.summarizing ? 'Summarizing...' : 'Summarize'}
              </span>
            </button>
            <button
              onClick={handleAskInChat}
              title="Discuss this page with Penelope in Chat"
              className="rounded-lg border border-white/10 p-1.5 text-slate-300 hover:bg-white/10 hover:text-indigo-200"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" />
            </button>
          </>
        )}

        <button
          onClick={handleOpenIsolatedWindow}
          title="Open in a fully isolated Ephemeral InPrivate/Incognito window (with VPN proxy applied) for interactive JS web apps"
          className="flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/12 px-2.5 py-1.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/22"
        >
          <ExternalLink className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Isolated Window</span>
        </button>
      </div>

      {/* Main Viewport + Optional Local AI Summary Drawer */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="relative flex min-w-0 flex-1 flex-col">
          {activeTab.blockedTrackers > 0 && (
            <div className="flex items-center justify-between border-b border-white/6 bg-[#0d111c] px-4 py-1 text-[10.5px] text-emerald-300">
              <span>
                Shield Active · Stripped {activeTab.blockedTrackers} scripts, ads &amp; trackers ·
                Zero cookies stored
              </span>
              <span className="truncate font-mono text-slate-500">{activeTab.url}</span>
            </div>
          )}

          {activeTab.error && (
            <div className="m-4 rounded-xl border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-200">
              <div className="font-semibold">Blocked / Could Not Load Page</div>
              <div className="mt-1">{activeTab.error}</div>
            </div>
          )}

          {!activeTab.html && !activeTab.loading ? (
            <div className="flex flex-1 flex-col items-center justify-center px-6 text-center">
              <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-500/15 text-indigo-300 ring-1 ring-indigo-400/30">
                <ShieldCheck className="h-7 w-7" />
              </div>
              <h2 className="text-lg font-semibold text-slate-100">
                Penelope Private Browser
              </h2>
              <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-400">
                Zero cookies, zero saved history, scripts &amp; trackers stripped automatically.
                Click the VPN shield badge above to route through a System VPN, Tailscale Exit
                Node, SOCKS5/HTTP VPN proxy, or Tor—with optional Kill-Switch protection.
              </p>

              <div className="mt-6 flex max-w-3xl flex-wrap justify-center gap-2">
                {QUICK_SITES.map((s) => (
                  <button
                    key={s.label}
                    onClick={() => navigateTab(activeTab.id, s.target)}
                    className="flex items-center gap-1.5 rounded-full border border-white/10 bg-[#141826] px-3 py-1.5 text-xs text-slate-200 transition hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-indigo-200"
                  >
                    <span className="rounded bg-white/8 px-1.5 py-0.5 text-[9.5px] font-medium text-indigo-300/90">
                      {s.cat}
                    </span>
                    <span>{s.label}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <iframe
              key={`${activeTab.id}-${activeTab.url}-${readerMode}-${blockImages}`}
              title={activeTab.title}
              sandbox="allow-scripts"
              srcDoc={activeTab.html}
              className="h-full w-full flex-1 border-0 bg-[#0d1018]"
            />
          )}
        </div>

        {/* Local AI Page Summary Side Drawer */}
        {activeTab.summary && (
          <aside className="flex w-80 shrink-0 flex-col border-l border-white/8 bg-[#0e121e] p-4">
            <div className="mb-2 flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
                <Sparkles className="h-3.5 w-3.5" />
                Local AI Summary
              </span>
              <button
                onClick={() => updateTab(activeTab.id, (t) => ({ ...t, summary: null }))}
                className="text-slate-500 hover:text-slate-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mb-2 font-mono text-[10px] text-slate-500">
              {activeTab.summary.model}
            </div>
            <div className="penelope-prose flex-1 overflow-y-auto text-xs">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{activeTab.summary.text}</ReactMarkdown>
            </div>
          </aside>
        )}
      </div>
    </div>
  )
}
