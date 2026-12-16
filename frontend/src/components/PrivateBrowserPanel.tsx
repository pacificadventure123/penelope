import { useCallback, useEffect, useRef, useState } from 'react'
import Hls from 'hls.js'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  Code2,
  Cookie,
  Copy,
  ExternalLink,
  Flame,
  Globe,
  Home,
  ImageOff,
  Link2,
  Lock,
  MessageSquarePlus,
  Moon,
  PictureInPicture2,
  Play,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Star,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { api } from '../api'
import type { BrowserInspector, BrowserVideoPlayer, VPNStatus } from '../types'
import type { FloatingPipPayload } from './FloatingVideoPip'

interface PrivateBrowserPanelProps {
  onAskPenelopeAboutPage: (prompt: string) => void
  onPopOutPip?: (payload: FloatingPipPayload) => void
}

interface BrowserAddons {
  adblock: boolean
  clearurls: boolean
  cookie_killer: boolean
  dark_reader: boolean
  yt_enhancer: boolean
}

const DEFAULT_ADDONS: BrowserAddons = {
  adblock: true,
  clearurls: true,
  cookie_killer: true,
  dark_reader: false,
  yt_enhancer: true,
}

const ADDON_CATALOG: Array<{
  key: keyof BrowserAddons
  name: string
  project: string
  desc: string
  icon: typeof ShieldCheck
  accent: string
}> = [
  {
    key: 'adblock',
    name: 'uBlock Shield',
    project: 'EasyList / EasyPrivacy Rules',
    desc: 'Blocks ad domains, tracking scripts, beacons & ad slots',
    icon: ShieldCheck,
    accent: 'text-emerald-300',
  },
  {
    key: 'clearurls',
    name: 'ClearURLs',
    project: 'Open-Source URL Sanitizer',
    desc: 'Strips utm_*, fbclid, gclid, si & referral trackers from links',
    icon: Link2,
    accent: 'text-sky-300',
  },
  {
    key: 'cookie_killer',
    name: 'Consent-O-Matic',
    project: 'Cookie & Annoyance Blocker',
    desc: 'Removes GDPR cookie banners, consent walls & newsletter modals',
    icon: Cookie,
    accent: 'text-amber-300',
  },
  {
    key: 'dark_reader',
    name: 'Dark Reader',
    project: 'Dynamic Color-Safe Dark Mode',
    desc: 'Transforms bright websites to dark mode while preserving media colors',
    icon: Moon,
    accent: 'text-indigo-300',
  },
  {
    key: 'yt_enhancer',
    name: 'YouTube Enhancer',
    project: 'Ad-Free Native Streamer',
    desc: 'Direct HTML5 playback, speed controls & zero YouTube tracking',
    icon: Play,
    accent: 'text-rose-300',
  },
]

interface BookmarkEntry {
  title: string
  url: string
}

interface BrowserTab {
  id: string
  title: string
  url: string
  inputUrl: string
  html: string
  readerText: string
  blockedTrackers: number
  statusCode: number
  videoPlayer: BrowserVideoPlayer | null
  inspector: BrowserInspector | null
  history: string[]
  historyIndex: number
  loading: boolean
  error: string | null
  summary: { text: string; model: string } | null
  summarizing: boolean
}

function extractYouTubeVideoId(raw: string): string | null {
  try {
    const normalized = raw.startsWith('http') ? raw : `https://${raw}`
    const u = new URL(normalized)
    const host = u.hostname.toLowerCase()
    if (host.includes('youtu.be')) {
      const seg = u.pathname.replace(/^\/+/, '').split('/')[0]
      return seg && seg.length >= 6 ? seg : null
    }
    if (host.includes('youtube.com') || host.includes('youtube-nocookie.com')) {
      if (u.pathname === '/watch') return u.searchParams.get('v')
      for (const prefix of ['/shorts/', '/embed/', '/live/']) {
        if (u.pathname.startsWith(prefix)) {
          return u.pathname.slice(prefix.length).split('/')[0] || null
        }
      }
    }
  } catch {
    // ignore non-URL search queries
  }
  return null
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
    statusCode: 0,
    videoPlayer: null,
    inspector: null,
    history: [],
    historyIndex: -1,
    loading: false,
    error: null,
    summary: null,
    summarizing: false,
  }
}

const SPEED_DIAL_GROUPS: Array<{
  group: string
  items: Array<{ label: string; cat: string; target: string; accent: string }>
}> = [
  {
    group: 'Video & Entertainment',
    items: [
      { label: 'YouTube (Ad-Free)', cat: 'Video', target: 'https://www.youtube.com/', accent: 'border-rose-500/30 hover:border-rose-400/60' },
      { label: 'IGN Gaming', cat: 'Gaming', target: 'https://feeds.feedburner.com/ign/all', accent: 'border-rose-500/20 hover:border-rose-400/50' },
      { label: 'PC Gamer', cat: 'Gaming', target: 'https://www.pcgamer.com/rss/', accent: 'border-rose-500/20 hover:border-rose-400/50' },
      { label: 'NPR Music', cat: 'Music', target: 'https://feeds.npr.org/1039/rss.xml', accent: 'border-fuchsia-500/25 hover:border-fuchsia-400/50' },
      { label: 'Pitchfork', cat: 'Music', target: 'https://pitchfork.com/feed/feed-news/rss', accent: 'border-fuchsia-500/25 hover:border-fuchsia-400/50' },
      { label: 'BBC Sport', cat: 'Sports', target: 'https://feeds.bbci.co.uk/sport/rss.xml', accent: 'border-amber-500/25 hover:border-amber-400/50' },
    ],
  },
  {
    group: 'News, Finance & Science',
    items: [
      { label: 'BBC News', cat: 'News', target: 'https://www.bbc.com/news', accent: 'border-sky-500/25 hover:border-sky-400/55' },
      { label: 'NPR News', cat: 'News', target: 'https://feeds.npr.org/1001/rss.xml', accent: 'border-sky-500/25 hover:border-sky-400/55' },
      { label: 'Al Jazeera', cat: 'News', target: 'https://www.aljazeera.com/xml/rss/all.xml', accent: 'border-sky-500/25 hover:border-sky-400/55' },
      { label: 'MarketWatch', cat: 'Finance', target: 'https://feeds.content.dowjones.io/public/rss/mw_topstories', accent: 'border-emerald-500/25 hover:border-emerald-400/55' },
      { label: 'SEC Filings', cat: 'Finance', target: 'https://www.sec.gov/news/pressreleases.rss', accent: 'border-emerald-500/25 hover:border-emerald-400/55' },
      { label: 'NASA Space', cat: 'Science', target: 'https://www.nasa.gov/news-release/feed/', accent: 'border-indigo-500/25 hover:border-indigo-400/55' },
      { label: 'National Weather', cat: 'Weather', target: 'https://www.weather.gov/', accent: 'border-cyan-500/25 hover:border-cyan-400/55' },
      { label: 'WHO Health', cat: 'Health', target: 'https://www.who.int/rss-feeds/news-english.xml', accent: 'border-teal-500/25 hover:border-teal-400/55' },
    ],
  },
  {
    group: 'Tech, Dev & Open Source',
    items: [
      { label: 'Hacker News', cat: 'Tech', target: 'https://news.ycombinator.com/', accent: 'border-orange-500/25 hover:border-orange-400/55' },
      { label: 'GitHub', cat: 'Tech', target: 'https://github.com/fastapi/fastapi', accent: 'border-slate-500/30 hover:border-indigo-400/55' },
      { label: 'Lobste.rs', cat: 'Community', target: 'https://lobste.rs/', accent: 'border-indigo-500/25 hover:border-indigo-400/55' },
      { label: 'Slashdot', cat: 'Community', target: 'https://slashdot.org/', accent: 'border-emerald-500/25 hover:border-emerald-400/55' },
      { label: 'LWN Linux', cat: 'Open Source', target: 'https://lwn.net/', accent: 'border-violet-500/25 hover:border-violet-400/55' },
      { label: 'Arch Linux', cat: 'Open Source', target: 'https://archlinux.org/', accent: 'border-sky-500/25 hover:border-sky-400/55' },
      { label: 'Python Docs', cat: 'Reference', target: 'https://docs.python.org/3/', accent: 'border-blue-500/25 hover:border-blue-400/55' },
      { label: 'Check Exit IP', cat: 'Privacy', target: 'https://ipwho.is/', accent: 'border-emerald-500/30 hover:border-emerald-400/60' },
    ],
  },
  {
    group: 'Research, Books, History & Travel',
    items: [
      { label: 'Wikipedia', cat: 'Reference', target: 'https://en.wikipedia.org/wiki/Artificial_intelligence', accent: 'border-indigo-500/25 hover:border-indigo-400/55' },
      { label: 'arXiv AI', cat: 'Education', target: 'https://arxiv.org/list/cs.AI/recent', accent: 'border-purple-500/25 hover:border-purple-400/55' },
      { label: 'MIT OCW', cat: 'Education', target: 'https://ocw.mit.edu/', accent: 'border-purple-500/25 hover:border-purple-400/55' },
      { label: 'Project Gutenberg', cat: 'Books', target: 'https://www.gutenberg.org/', accent: 'border-amber-500/25 hover:border-amber-400/55' },
      { label: 'Smithsonian', cat: 'History', target: 'https://www.smithsonianmag.com/rss/latest_articles/', accent: 'border-amber-500/25 hover:border-amber-400/55' },
      { label: 'Library of Congress', cat: 'History', target: 'https://www.loc.gov/', accent: 'border-amber-500/25 hover:border-amber-400/55' },
      { label: 'Atlas Obscura', cat: 'Travel', target: 'https://www.atlasobscura.com/feeds/latest', accent: 'border-teal-500/25 hover:border-teal-400/55' },
      { label: 'National Parks', cat: 'Travel', target: 'https://www.nps.gov/index.htm', accent: 'border-emerald-500/25 hover:border-emerald-400/55' },
    ],
  },
]

export function PrivateBrowserPanel({
  onAskPenelopeAboutPage,
  onPopOutPip,
}: PrivateBrowserPanelProps) {
  const [tabs, setTabs] = useState<BrowserTab[]>(() => [createBlankTab()])
  const [activeTabId, setActiveTabId] = useState<string>(() => tabs[0].id)

  const [readerMode, setReaderMode] = useState(false)
  const [blockImages, setBlockImages] = useState(false)
  const [zoom, setZoom] = useState(100)

  // Open-source Add-ons Suite (persisted locally)
  const [addons, setAddons] = useState<BrowserAddons>(() => {
    try {
      const raw = localStorage.getItem('penelope_browser_addons')
      return raw ? { ...DEFAULT_ADDONS, ...(JSON.parse(raw) as Partial<BrowserAddons>) } : DEFAULT_ADDONS
    } catch {
      return DEFAULT_ADDONS
    }
  })
  const [addonsOpen, setAddonsOpen] = useState(false)
  const [inspectorOpen, setInspectorOpen] = useState(false)
  const [copiedKey, setCopiedKey] = useState<string | null>(null)

  // Local Bookmarks Bar (zero cloud sync)
  const [bookmarks, setBookmarks] = useState<BookmarkEntry[]>(() => {
    try {
      const raw = localStorage.getItem('penelope_browser_bookmarks')
      return raw ? (JSON.parse(raw) as BookmarkEntry[]) : []
    } catch {
      return []
    }
  })

  // YouTube native player state
  const [ytMode, setYtMode] = useState<'direct' | 'embed'>('direct')
  const [ytSpeed, setYtSpeed] = useState<number>(1)
  const [ytError, setYtError] = useState<string | null>(null)
  const [ytStats, setYtStats] = useState<{ res: string; loadMs: number | null }>({ res: '', loadMs: null })
  const [ytRelated, setYtRelated] = useState<
    Array<{ video_id: string; title: string; url: string; channel: string; duration: string; views: string; thumbnail: string }>
  >([])
  const [ytRelatedSearch, setYtRelatedSearch] = useState('')
  const ytClickStartRef = useRef<number>(0)
  const ytVideoRef = useRef<HTMLVideoElement | null>(null)

  // Hero New Tab search input
  const [heroQuery, setHeroQuery] = useState('')

  // VPN State
  const [vpn, setVpn] = useState<VPNStatus | null>(null)
  const [vpnOpen, setVpnOpen] = useState(false)
  const [vpnBusy, setVpnBusy] = useState(false)
  const [vpnMode, setVpnMode] = useState('system')
  const [proxyUrl, setProxyUrl] = useState('')
  const [killSwitch, setKillSwitch] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  const activeTab = tabs.find((t) => t.id === activeTabId) || tabs[0]
  const activeAddonCount = Object.values(addons).filter(Boolean).length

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

  // Attach hls.js locked to Full HD resolution (1080p) from Frame 1
  useEffect(() => {
    const vp = activeTab.videoPlayer
    if (!vp || ytMode !== 'direct' || !ytVideoRef.current) return
    const videoEl = ytVideoRef.current
    const hlsSrc = vp.hls_url
    setYtStats({ res: '', loadMs: null })
    const onPlaying = () => {
      const elapsed = ytClickStartRef.current
        ? Math.round(performance.now() - ytClickStartRef.current)
        : null
      const res =
        videoEl.videoWidth && videoEl.videoHeight
          ? `${videoEl.videoWidth}x${videoEl.videoHeight}`
          : ''
      setYtStats((prev) => ({
        res: res || prev.res,
        loadMs: prev.loadMs ?? elapsed,
      }))
    }
    const onResize = () => {
      if (videoEl.videoWidth && videoEl.videoHeight) {
        setYtStats((prev) => ({
          ...prev,
          res: `${videoEl.videoWidth}x${videoEl.videoHeight}`,
        }))
      }
    }
    videoEl.addEventListener('playing', onPlaying)
    videoEl.addEventListener('resize', onResize)

    if (hlsSrc && Hls.isSupported()) {
      const hls = new Hls({
        enableWorker: true,
        maxBufferLength: 20,
        maxMaxBufferLength: 40,
        capLevelToPlayerSize: false,
        startLevel: 0, // Master manifest is sorted highest-HD (1080p) first!
      })
      hls.loadSource(hlsSrc)
      hls.attachMedia(videoEl)
      hls.on(Hls.Events.MANIFEST_PARSED, (_ev, data) => {
        // Lock onto highest full-HD level immediately
        let bestIdx = 0
        let bestHeight = 0
        data.levels.forEach((lvl, idx) => {
          if ((lvl.height || 0) >= bestHeight) {
            bestHeight = lvl.height || 0
            bestIdx = idx
          }
        })
        hls.currentLevel = bestIdx
        hls.nextLevel = bestIdx
        videoEl.playbackRate = ytSpeed
        videoEl.play().catch(() => {})
      })
      hls.on(Hls.Events.ERROR, (_ev, data) => {
        if (data.fatal) {
          hls.destroy()
          setYtError('Switched automatically to HD Embed player for this video.')
          setYtMode('embed')
        }
      })
      return () => {
        videoEl.removeEventListener('playing', onPlaying)
        videoEl.removeEventListener('resize', onResize)
        hls.destroy()
      }
    } else {
      videoEl.src = hlsSrc || vp.stream_url
      videoEl.play().catch(() => {})
      return () => {
        videoEl.removeEventListener('playing', onPlaying)
        videoEl.removeEventListener('resize', onResize)
      }
    }
  }, [activeTab.videoPlayer?.video_id, ytMode])

  useEffect(() => {
    if (ytVideoRef.current) {
      ytVideoRef.current.playbackRate = ytSpeed
    }
  }, [ytSpeed, activeTab.videoPlayer?.video_id])

  const handlePopOutYouTubePip = useCallback(() => {
    const vp = activeTab.videoPlayer
    if (!vp || !onPopOutPip) return
    const currentTime = ytVideoRef.current?.currentTime || 0
    try {
      ytVideoRef.current?.pause()
      if (document.pictureInPictureElement === ytVideoRef.current) {
        document.exitPictureInPicture().catch(() => {})
      }
    } catch {
      // ignore
    }
    onPopOutPip({
      id: `yt-${vp.video_id}-${Date.now()}`,
      title: vp.title,
      channel: vp.channel,
      url: vp.url,
      hlsUrl: vp.hls_url,
      streamUrl: vp.stream_url,
      embedUrl: vp.embed_url,
      thumbnail: vp.thumbnail,
      isLive: false,
      startTime: currentTime,
      originTab: 'browser',
    })
  }, [activeTab.videoPlayer, onPopOutPip])

  // Intercept browser's built-in <video> PiP button so it hands off to Penelope's persistent draggable dock!
  useEffect(() => {
    const el = ytVideoRef.current
    if (!el || !onPopOutPip || !activeTab.videoPlayer) return
    const onNativePip = () => {
      handlePopOutYouTubePip()
    }
    el.addEventListener('enterpictureinpicture', onNativePip)
    return () => el.removeEventListener('enterpictureinpicture', onNativePip)
  }, [activeTab.videoPlayer?.video_id, ytMode, handlePopOutYouTubePip, onPopOutPip])

  // Load Up Next related HD videos asynchronously via same-origin API (never blocks playback!)
  useEffect(() => {
    const vp = activeTab.videoPlayer
    if (!vp) {
      setYtRelated([])
      return
    }
    const q =
      vp.title && !vp.title.startsWith('Loading')
        ? vp.title.slice(0, 60)
        : '4k hd documentary science tech'
    let cancelled = false
    fetch(`/api/videos/search?q=${encodeURIComponent(q)}&source=youtube&limit=10`)
      .then((r) => (r.ok ? r.json() : []))
      .then((items) => {
        if (cancelled || !Array.isArray(items)) return
        setYtRelated(items.filter((it) => it.video_id !== vp.video_id).slice(0, 8))
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [activeTab.videoPlayer?.video_id, activeTab.videoPlayer?.title])

  const updateTab = useCallback((tabId: string, updater: (t: BrowserTab) => BrowserTab) => {
    setTabs((prev) => prev.map((t) => (t.id === tabId ? updater(t) : t)))
  }, [])

  const navigateTab = useCallback(
    async (
      tabId: string,
      target: string,
      options?: {
        pushHistory?: boolean
        overrideReader?: boolean
        overrideBlockImg?: boolean
        overrideAddons?: BrowserAddons
      },
    ) => {
      const clean = target.trim()
      if (!clean) return
      const pushHistory = options?.pushHistory ?? true
      const useReader = options?.overrideReader ?? readerMode
      const useBlockImg = options?.overrideBlockImg ?? blockImages
      const useAddons = options?.overrideAddons ?? addons

      setYtMode('direct')
      setYtError(null)
      setYtSpeed(1)
      ytClickStartRef.current = performance.now()

      // Zero-latency client-side YouTube Watch mount: start 1080p HLS streaming at t=0ms
      // without waiting for /api/browser/navigate to return metadata or Up Next cards!
      const instantYtId = useAddons.yt_enhancer ? extractYouTubeVideoId(clean) : null
      const instantWatchUrl = instantYtId ? `https://www.youtube.com/watch?v=${instantYtId}` : ''
      const instantPlayer: BrowserVideoPlayer | null = instantYtId
        ? {
            video_id: instantYtId,
            title: 'Loading Full HD YouTube...',
            channel: 'YouTube',
            url: instantWatchUrl,
            hls_url: `/api/videos/yt-hls?url=${encodeURIComponent(instantWatchUrl)}`,
            stream_url: `/api/videos/stream?url=${encodeURIComponent(instantWatchUrl)}`,
            embed_url: `https://www.youtube.com/embed/${instantYtId}?autoplay=1&rel=0`,
            thumbnail: `https://i.ytimg.com/vi/${instantYtId}/hqdefault.jpg`,
          }
        : null

      updateTab(tabId, (t) => ({
        ...t,
        inputUrl: clean,
        loading: true,
        error: null,
        summary: null,
        ...(instantPlayer
          ? {
              url: instantWatchUrl,
              videoPlayer: instantPlayer,
              html: t.videoPlayer ? t.html : '<!doctype html><html><body style="background:#0b0f19"></body></html>',
            }
          : {}),
      }))

      try {
        const res = await api.browserNavigate({
          target: clean,
          block_images: useBlockImg,
          reader_mode: useReader,
          addons: { ...useAddons },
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
            statusCode: res.status_code,
            videoPlayer: res.video_player || null,
            inspector: res.inspector || null,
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
    [readerMode, blockImages, addons, updateTab],
  )

  const toggleAddon = (key: keyof BrowserAddons) => {
    const next: BrowserAddons = { ...addons, [key]: !addons[key] }
    setAddons(next)
    try {
      localStorage.setItem('penelope_browser_addons', JSON.stringify(next))
    } catch {
      // ignore
    }
    if (activeTab.url && !activeTab.url.startsWith('penelope://')) {
      navigateTab(activeTab.id, activeTab.url, { pushHistory: false, overrideAddons: next })
    }
  }

  const isBookmarked = Boolean(activeTab.url && bookmarks.some((b) => b.url === activeTab.url))

  const toggleBookmark = () => {
    if (!activeTab.url) return
    setBookmarks((prev) => {
      const exists = prev.some((b) => b.url === activeTab.url)
      const next = exists
        ? prev.filter((b) => b.url !== activeTab.url)
        : [{ title: activeTab.title.slice(0, 32) || activeTab.url, url: activeTab.url }, ...prev].slice(0, 18)
      try {
        localStorage.setItem('penelope_browser_bookmarks', JSON.stringify(next))
      } catch {
        // ignore
      }
      return next
    })
  }

  const copyText = (key: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {})
    setCopiedKey(key)
    setTimeout(() => setCopiedKey(null), 1500)
  }

  // Listen to in-iframe link clicks, form submits & YouTube hover pre-warms
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      if (!ev.data || typeof ev.data.url !== 'string') return
      if (ev.data.type === 'penelope-browser-nav') {
        navigateTab(activeTabId, ev.data.url)
      } else if (ev.data.type === 'penelope-yt-prewarm') {
        fetch(`/api/videos/yt-prewarm?url=${encodeURIComponent(ev.data.url)}`, {
          method: 'POST',
        }).catch(() => {})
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
      statusCode: 0,
      videoPlayer: null,
      inspector: null,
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
      `Session burned: cleared all tabs, asset cache, in-memory history & wiped ${res.profiles_wiped} temp profile(s).`,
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

  // Decide iframe canvas background: dark for Penelope native adapters / Reader Mode / Dark Reader, light for authentic web pages
  const isDarkCanvas =
    readerMode ||
    addons.dark_reader ||
    activeTab.html.includes('id="penelope-private-style"')

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#090c14]">
      {/* VPN Shield & Privacy HUD */}
      <div className="shrink-0 border-b border-white/8 bg-gradient-to-r from-[#0d1220] via-[#101628] to-[#0d1220] px-4 py-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {/* Live VPN Shield Status */}
            <button
              onClick={() => {
                setVpnOpen((v) => !v)
                setAddonsOpen(false)
              }}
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
            {vpn?.tor_installed &&
              (vpn.mode === 'tor' && vpn.vpn_active ? (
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
              ))}

            {/* Live Exit IP & Location */}
            {vpn?.exit_ip && (
              <div className="hidden items-center gap-1.5 rounded-lg border border-white/8 bg-[#13192a] px-2.5 py-1 text-[11px] text-slate-300 md:flex">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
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
              title="Instantly clear all tabs, cache, history, and wipe temporary isolated browser profiles"
              className="flex items-center gap-1.5 rounded-lg bg-rose-500/18 px-2.5 py-1 text-[11px] font-semibold text-rose-200 ring-1 ring-rose-500/35 transition hover:bg-rose-500/30"
            >
              <Flame className="h-3.5 w-3.5" />
              <span>Burn</span>
            </button>
          </div>
        </div>

        {/* Expandable Real VPN Configuration Drawer */}
        {vpnOpen && (
          <div className="mt-2.5 rounded-xl border border-white/10 bg-[#121726] p-3.5 text-xs shadow-xl">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="font-semibold text-slate-200">
                VPN &amp; Proxy Tunnel Routing (Real Network Tunnel)
              </div>
              <button onClick={() => setVpnOpen(false)} className="text-slate-400 hover:text-slate-200">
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
                    desc: 'Routes through built-in open-source Tor SOCKS5 tunnel',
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
                    tailnet yet.
                  </div>
                )}
              </div>
            )}

            {vpn?.error && (
              <div className="mt-2.5 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-200">
                {vpn.error}
              </div>
            )}
          </div>
        )}

        {/* Expandable Open-Source Add-ons Suite Drawer */}
        {addonsOpen && (
          <div className="mt-2.5 rounded-xl border border-indigo-400/25 bg-[#111626] p-3.5 text-xs shadow-2xl">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Puzzle className="h-4 w-4 text-indigo-300" />
                <span className="font-semibold text-slate-100">
                  Open-Source Browser Add-ons Suite
                </span>
                <span className="rounded-full bg-indigo-500/20 px-2 py-0.5 text-[10px] font-semibold text-indigo-200">
                  {activeAddonCount}/{ADDON_CATALOG.length} Active
                </span>
              </div>
              <button onClick={() => setAddonsOpen(false)} className="text-slate-400 hover:text-slate-200">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="grid gap-2.5 md:grid-cols-3 lg:grid-cols-5">
              {ADDON_CATALOG.map((addon) => {
                const Icon = addon.icon
                const enabled = addons[addon.key]
                return (
                  <button
                    key={addon.key}
                    onClick={() => toggleAddon(addon.key)}
                    className={`flex flex-col justify-between rounded-xl border p-3 text-left transition ${
                      enabled
                        ? 'border-indigo-400/45 bg-indigo-500/12 shadow-inner'
                        : 'border-white/8 bg-[#0b0f1a] opacity-70 hover:opacity-100'
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <Icon className={`h-4 w-4 ${addon.accent}`} />
                        <span
                          className={`rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase ${
                            enabled
                              ? 'bg-emerald-500/20 text-emerald-300'
                              : 'bg-slate-700/60 text-slate-400'
                          }`}
                        >
                          {enabled ? 'ON' : 'OFF'}
                        </span>
                      </div>
                      <div className="mt-2 font-semibold text-slate-100">{addon.name}</div>
                      <div className="text-[10px] font-medium text-indigo-300/80">{addon.project}</div>
                    </div>
                    <div className="mt-1.5 text-[10.5px] leading-snug text-slate-400">
                      {addon.desc}
                    </div>
                  </button>
                )
              })}
            </div>
          </div>
        )}

        {notice && (
          <div className="mt-2 rounded-lg border border-indigo-400/30 bg-indigo-500/12 px-3 py-1.5 text-[11px] text-indigo-200">
            {notice}
          </div>
        )}
      </div>

      {/* Modern Tab Strip */}
      <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-white/8 bg-[#0b0e17] px-3 pt-1.5">
        {tabs.map((tab) => {
          const isActive = tab.id === activeTab.id
          return (
            <div
              key={tab.id}
              onClick={() => setActiveTabId(tab.id)}
              className={`group flex max-w-[220px] cursor-pointer items-center gap-2 rounded-t-xl border-x border-t px-3 py-1.5 text-[11px] transition ${
                isActive
                  ? 'border-white/12 bg-[#141a2b] font-medium text-slate-100'
                  : 'border-transparent bg-transparent text-slate-400 hover:bg-white/5 hover:text-slate-200'
              }`}
            >
              {tab.videoPlayer ? (
                <Play className="h-3 w-3 shrink-0 text-rose-400" />
              ) : (
                <Globe className="h-3 w-3 shrink-0 text-indigo-400" />
              )}
              <span className="truncate">{tab.loading ? 'Loading...' : tab.title}</span>
              <button
                aria-label="Close tab"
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

      {/* Modern Omnibox & Add-on Extensions Toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-white/8 bg-[#141a2b] px-3 py-2">
        <div className="flex items-center gap-0.5 rounded-lg border border-white/10 bg-[#0b0e18] p-0.5">
          <button
            disabled={activeTab.historyIndex <= 0}
            onClick={handleBack}
            title="Back"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button
            disabled={activeTab.historyIndex >= activeTab.history.length - 1}
            onClick={handleForward}
            title="Forward"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          <button
            disabled={!activeTab.url || activeTab.loading}
            onClick={() => activeTab.url && navigateTab(activeTab.id, activeTab.url, { pushHistory: false })}
            title="Reload"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${activeTab.loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            onClick={handleTabHome}
            title="New Tab / Speed Dial"
            className="rounded-md p-1.5 text-slate-200 hover:bg-white/10"
          >
            <Home className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Sleek Address / Omnibox with HTTPS Lock + Bookmark Star */}
        <div className="flex min-w-[220px] flex-1 items-center gap-1.5 rounded-xl border border-white/12 bg-[#0a0e18] px-2.5 py-1 focus-within:border-indigo-400/60">
          <Lock className={`h-3.5 w-3.5 shrink-0 ${activeTab.url.startsWith('https://') ? 'text-emerald-400' : 'text-slate-500'}`} />
          <input
            type="text"
            value={activeTab.inputUrl}
            onChange={(e) => updateTab(activeTab.id, (t) => ({ ...t, inputUrl: e.target.value }))}
            onKeyDown={(e) => e.key === 'Enter' && navigateTab(activeTab.id, activeTab.inputUrl)}
            placeholder="Search privately or enter any URL..."
            className="w-full bg-transparent text-xs text-slate-100 placeholder-slate-500 outline-none"
          />
          {activeTab.url && (
            <button
              onClick={toggleBookmark}
              title={isBookmarked ? 'Remove Bookmark' : 'Bookmark this page locally'}
              className={`rounded p-1 transition ${
                isBookmarked ? 'text-amber-300' : 'text-slate-500 hover:text-amber-300'
              }`}
            >
              <Star className={`h-3.5 w-3.5 ${isBookmarked ? 'fill-current' : ''}`} />
            </button>
          )}
        </div>

        {/* Open-Source Add-ons Suite Button */}
        <button
          onClick={() => {
            setAddonsOpen((v) => !v)
            setVpnOpen(false)
          }}
          title="Open-Source Add-ons Suite (uBlock, ClearURLs, Consent-O-Matic, Dark Reader, YouTube Enhancer)"
          className={`flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold transition ${
            addonsOpen
              ? 'bg-indigo-500 text-white'
              : 'border border-indigo-400/30 bg-indigo-500/15 text-indigo-200 hover:bg-indigo-500/25'
          }`}
        >
          <Puzzle className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Add-ons</span>
          <span className="rounded-full bg-black/30 px-1.5 py-0.2 text-[10px]">
            {activeAddonCount}
          </span>
        </button>

        {/* Quick Dark Reader Toggle */}
        <button
          onClick={() => toggleAddon('dark_reader')}
          title="Toggle Dark Reader (Dynamic color-safe dark mode for bright websites)"
          className={`rounded-lg p-1.5 transition ${
            addons.dark_reader
              ? 'bg-indigo-500/25 text-indigo-200 ring-1 ring-indigo-400/40'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Moon className="h-3.5 w-3.5" />
        </button>

        {/* Reader Mode */}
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
          <span className="hidden xl:inline">Reader</span>
        </button>

        {/* Block Images Toggle */}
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
          title="Block remote images for ultra-low bandwidth / max stealth"
          className={`rounded-lg p-1.5 transition ${
            blockImages
              ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-400/40'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <ImageOff className="h-3.5 w-3.5" />
        </button>

        {/* Zoom Controls */}
        <div className="hidden items-center gap-0.5 rounded-lg border border-white/8 bg-[#0b0e18] p-0.5 xl:flex">
          <button
            onClick={() => setZoom((z) => Math.max(75, z - 10))}
            title="Zoom Out"
            className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-slate-200"
          >
            <ZoomOut className="h-3 w-3" />
          </button>
          <button
            onClick={() => setZoom(100)}
            title="Reset Zoom"
            className="px-1 font-mono text-[10px] text-slate-300 hover:text-white"
          >
            {zoom}%
          </button>
          <button
            onClick={() => setZoom((z) => Math.min(140, z + 10))}
            title="Zoom In"
            className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-slate-200"
          >
            <ZoomIn className="h-3 w-3" />
          </button>
        </div>

        {/* Tech-Savvy DevTools / Inspector Drawer Toggle */}
        <button
          onClick={() => setInspectorOpen((v) => !v)}
          title="Toggle DevTools & Privacy Inspector"
          className={`flex items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] font-medium transition ${
            inspectorOpen
              ? 'bg-cyan-500/25 text-cyan-200 ring-1 ring-cyan-400/40'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Code2 className="h-3.5 w-3.5" />
          <span className="hidden xl:inline">Inspect</span>
        </button>

        {/* Local AI Page Summarize */}
        {activeTab.readerText && (
          <>
            <button
              disabled={activeTab.summarizing}
              onClick={handleSummarize}
              title="Summarize this page locally on your RX 7800 XT"
              className="flex items-center gap-1 rounded-lg bg-indigo-500/20 px-2.5 py-1.5 text-[11px] font-semibold text-indigo-200 ring-1 ring-indigo-400/35 hover:bg-indigo-500/30 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span className="hidden md:inline">
                {activeTab.summarizing ? 'Summarizing...' : 'AI Summary'}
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
          title="Open in a fully isolated Ephemeral InPrivate/Incognito window (with VPN proxy applied)"
          className="flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/12 px-2.5 py-1.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/22"
        >
          <ExternalLink className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">Isolated</span>
        </button>
      </div>

      {/* Local Bookmarks Bar */}
      {bookmarks.length > 0 && (
        <div className="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-white/6 bg-[#0f1422] px-3 py-1 text-[11px]">
          <Star className="h-3 w-3 shrink-0 text-amber-400" />
          {bookmarks.map((bm) => (
            <button
              key={bm.url}
              onClick={() => navigateTab(activeTab.id, bm.url)}
              className="shrink-0 rounded-md border border-white/8 bg-[#151c2f] px-2 py-0.5 text-slate-300 transition hover:border-indigo-400/40 hover:text-white"
            >
              {bm.title}
            </button>
          ))}
        </div>
      )}

      {/* Main Viewport + Optional DevTools Inspector / AI Summary Drawers */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
          {/* Live Shield Telemetry Bar */}
          {activeTab.url && (
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-white/6 bg-[#0c101b] px-4 py-1 text-[10.5px]">
              <div className="flex flex-wrap items-center gap-3 text-emerald-300">
                <span className="flex items-center gap-1 font-medium">
                  <ShieldCheck className="h-3 w-3" />
                  Blocked {activeTab.blockedTrackers} scripts/trackers
                </span>
                {activeTab.inspector && activeTab.inspector.cleaned_params > 0 && (
                  <span className="text-sky-300">
                    · ClearURLs cleaned {activeTab.inspector.cleaned_params} params
                  </span>
                )}
                {activeTab.inspector && activeTab.inspector.annoyances_removed > 0 && (
                  <span className="text-amber-300">
                    · {activeTab.inspector.annoyances_removed} banners removed
                  </span>
                )}
                {activeTab.inspector && (
                  <span className="font-mono text-slate-400">
                    · {activeTab.inspector.response_ms}ms · {activeTab.inspector.stylesheets_count} CSS
                  </span>
                )}
              </div>
              <span className="max-w-xs truncate font-mono text-slate-500">{activeTab.url}</span>
            </div>
          )}

          {activeTab.error && (
            <div className="m-4 rounded-xl border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-200">
              <div className="font-semibold">Blocked / Could Not Load Page</div>
              <div className="mt-1">{activeTab.error}</div>
            </div>
          )}

          {/* NEW TAB TECH-SAVVY SPEED DIAL DASHBOARD */}
          {!activeTab.html && !activeTab.loading ? (
            <div className="flex-1 overflow-y-auto px-6 py-8">
              <div className="mx-auto max-w-5xl">
                <div className="rounded-2xl border border-white/10 bg-gradient-to-br from-[#12182b] via-[#0f1424] to-[#141126] p-6 shadow-2xl">
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div className="flex items-center gap-3">
                      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-400/40">
                        <ShieldCheck className="h-6 w-6" />
                      </div>
                      <div>
                        <h2 className="text-lg font-bold tracking-tight text-slate-100">
                          Penelope Private Browser
                        </h2>
                        <p className="text-xs text-slate-400">
                          Real-CSS Tor/VPN Proxy · Zero Cookies · Native Ad-Free YouTube ·{' '}
                          {activeAddonCount} Open-Source Add-ons Active
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {ADDON_CATALOG.filter((a) => addons[a.key]).map((a) => (
                        <span
                          key={a.key}
                          className="rounded-full border border-white/10 bg-white/5 px-2.5 py-0.5 text-[10.5px] font-medium text-slate-300"
                        >
                          {a.name}
                        </span>
                      ))}
                    </div>
                  </div>

                  {/* Hero Private Search Omnibox */}
                  <div className="mt-5 flex items-center gap-2 rounded-xl border border-white/12 bg-[#090d17] p-1.5 focus-within:border-indigo-400/60">
                    <Search className="ml-2.5 h-4 w-4 text-slate-400" />
                    <input
                      type="text"
                      value={heroQuery}
                      onChange={(e) => setHeroQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && heroQuery.trim()) {
                          navigateTab(activeTab.id, heroQuery)
                          setHeroQuery('')
                        }
                      }}
                      placeholder="Search the web privately or enter any URL (e.g. youtube.com, github.com, bbc.com)..."
                      className="flex-1 bg-transparent px-2 py-1.5 text-sm text-slate-100 placeholder-slate-500 outline-none"
                    />
                    <button
                      onClick={() => {
                        if (heroQuery.trim()) {
                          navigateTab(activeTab.id, heroQuery)
                          setHeroQuery('')
                        }
                      }}
                      className="rounded-lg bg-indigo-500 px-4 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-400"
                    >
                      Go Private
                    </button>
                  </div>
                </div>

                {/* Categorized Speed Dial Grid */}
                <div className="mt-6 space-y-5">
                  {SPEED_DIAL_GROUPS.map((grp) => (
                    <div key={grp.group}>
                      <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        {grp.group}
                      </div>
                      <div className="grid gap-2 sm:grid-cols-2 md:grid-cols-4">
                        {grp.items.map((s) => (
                          <button
                            key={s.label}
                            onClick={() => navigateTab(activeTab.id, s.target)}
                            className={`flex items-center justify-between rounded-xl border bg-[#111626] px-3.5 py-2.5 text-left transition hover:bg-[#171e33] ${s.accent}`}
                          >
                            <span className="truncate text-xs font-semibold text-slate-100">
                              {s.label}
                            </span>
                            <span className="ml-2 shrink-0 rounded bg-white/8 px-1.5 py-0.5 text-[9.5px] font-medium text-indigo-300">
                              {s.cat}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : activeTab.videoPlayer ? (
            /* NATIVE SAME-ORIGIN YOUTUBE WATCH VIEW (GUARANTEED PLAYBACK!) */
            <div className="flex min-h-0 flex-1 flex-col overflow-y-auto bg-[#0b0f19]">
              <div className="mx-auto w-full max-w-5xl px-5 pt-4">
                <div className="overflow-hidden rounded-2xl border border-white/10 bg-black shadow-2xl">
                  <div className="relative aspect-video w-full bg-black">
                    {ytMode === 'direct' ? (
                      <video
                        ref={ytVideoRef}
                        key={`pb-direct-${activeTab.videoPlayer.video_id}`}
                        poster={blockImages ? undefined : activeTab.videoPlayer.thumbnail}
                        controls
                        autoPlay
                        playsInline
                        className="h-full w-full bg-black"
                      />
                    ) : (
                      <iframe
                        key={`pb-embed-${activeTab.videoPlayer.video_id}`}
                        src={activeTab.videoPlayer.embed_url}
                        title={activeTab.videoPlayer.title}
                        className="h-full w-full border-0"
                        allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                        allowFullScreen
                        referrerPolicy="origin"
                      />
                    )}
                  </div>

                  {/* Sleek YouTube Enhancer Control Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 bg-[#121726] px-4 py-3">
                    <div className="min-w-0 flex-1">
                      <h1 className="truncate text-sm font-bold text-slate-100">
                        {activeTab.videoPlayer.title}
                      </h1>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-400">
                        <span>{activeTab.videoPlayer.channel} · Ad-Free Full HD Player</span>
                        {ytStats.res && (
                          <span className="rounded bg-sky-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-sky-300">
                            {ytStats.res}
                          </span>
                        )}
                        {ytStats.loadMs !== null && (
                          <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
                            Started in {(ytStats.loadMs / 1000).toFixed(2)}s
                          </span>
                        )}
                        {ytError && <span className="text-amber-300">({ytError})</span>}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <div className="flex items-center rounded-lg border border-white/10 bg-[#0a0e18] p-0.5">
                        <button
                          onClick={() => {
                            setYtError(null)
                            setYtMode('direct')
                          }}
                          className={`rounded-md px-2.5 py-1 font-semibold transition ${
                            ytMode === 'direct'
                              ? 'bg-rose-500 text-white'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          Direct (Ad-Free)
                        </button>
                        <button
                          onClick={() => {
                            setYtError(null)
                            setYtMode('embed')
                          }}
                          className={`rounded-md px-2.5 py-1 font-semibold transition ${
                            ytMode === 'embed'
                              ? 'bg-indigo-500 text-white'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          Embed (HD)
                        </button>
                      </div>

                      {ytMode === 'direct' && (
                        <div className="flex items-center gap-0.5 rounded-lg border border-white/10 bg-[#0a0e18] p-0.5">
                          {[1, 1.25, 1.5, 2].map((spd) => (
                            <button
                              key={spd}
                              onClick={() => setYtSpeed(spd)}
                              className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                                ytSpeed === spd
                                  ? 'bg-indigo-500/30 text-indigo-200'
                                  : 'text-slate-400 hover:text-slate-200'
                              }`}
                            >
                              {spd}x
                            </button>
                          ))}
                        </div>
                      )}

                      {onPopOutPip && (
                        <button
                          onClick={handlePopOutYouTubePip}
                          title="Float video in draggable lower-right Picture-in-Picture (keeps playing across all tabs)"
                          className="flex items-center gap-1 rounded-lg border border-indigo-400/35 bg-indigo-500/18 px-2.5 py-1 font-semibold text-indigo-200 transition hover:bg-indigo-500/30"
                        >
                          <PictureInPicture2 className="h-3.5 w-3.5" />
                          <span>PiP</span>
                        </button>
                      )}

                      <button
                        onClick={() => navigateTab(activeTab.id, 'https://www.youtube.com/')}
                        className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 font-medium text-slate-200 hover:bg-white/10"
                      >
                        YouTube Home
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              {/* Native React Up Next & Related HD Videos (with Hover Pre-Warm!) */}
              <div className="mx-auto w-full max-w-5xl px-5 py-5">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-100">
                    Up Next &amp; Related HD Videos
                  </h3>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={ytRelatedSearch}
                      onChange={(e) => setYtRelatedSearch(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && ytRelatedSearch.trim()) {
                          navigateTab(
                            activeTab.id,
                            `https://www.youtube.com/results?search_query=${encodeURIComponent(ytRelatedSearch.trim())}`,
                          )
                          setYtRelatedSearch('')
                        }
                      }}
                      placeholder="Search YouTube privately..."
                      className="w-56 rounded-full border border-white/12 bg-[#121726] px-3 py-1 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-rose-400/60"
                    />
                    <button
                      onClick={() => {
                        if (ytRelatedSearch.trim()) {
                          navigateTab(
                            activeTab.id,
                            `https://www.youtube.com/results?search_query=${encodeURIComponent(ytRelatedSearch.trim())}`,
                          )
                          setYtRelatedSearch('')
                        }
                      }}
                      className="rounded-full bg-rose-500 px-3 py-1 text-xs font-semibold text-white hover:bg-rose-400"
                    >
                      Search
                    </button>
                  </div>
                </div>

                {ytRelated.length === 0 ? (
                  <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-4">
                    {Array.from({ length: 4 }).map((_, i) => (
                      <div key={i} className="h-44 animate-pulse rounded-xl border border-white/8 bg-[#121726]" />
                    ))}
                  </div>
                ) : (
                  <div className="grid gap-3.5 sm:grid-cols-2 md:grid-cols-4">
                    {ytRelated.map((item) => (
                      <button
                        key={item.video_id}
                        onMouseEnter={() => {
                          fetch(`/api/videos/yt-prewarm?url=${encodeURIComponent(item.url)}`, {
                            method: 'POST',
                          }).catch(() => {})
                        }}
                        onClick={() => navigateTab(activeTab.id, item.url)}
                        className="group flex flex-col overflow-hidden rounded-xl border border-white/8 bg-[#121726] text-left transition hover:-translate-y-0.5 hover:border-rose-400/50"
                      >
                        {!blockImages && item.thumbnail && (
                          <div className="relative aspect-video w-full overflow-hidden bg-black">
                            <img
                              src={item.thumbnail}
                              alt={item.title}
                              referrerPolicy="no-referrer"
                              loading="lazy"
                              className="h-full w-full object-cover transition group-hover:scale-105"
                            />
                            {item.duration && (
                              <span className="absolute right-1.5 bottom-1.5 rounded bg-black/85 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-100">
                                {item.duration}
                              </span>
                            )}
                          </div>
                        )}
                        <div className="p-2.5">
                          <div className="line-clamp-2 text-xs font-semibold leading-snug text-slate-100 group-hover:text-rose-200">
                            {item.title}
                          </div>
                          <div className="mt-1 truncate text-[11px] text-slate-400">
                            {item.channel}
                            {item.views ? ` · ${item.views}` : ''}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            /* AUTHENTIC REAL-CSS WEBSITE VIEWPORT */
            <div className="relative flex-1 overflow-hidden">
              {activeTab.loading && (
                <div className="absolute inset-x-0 top-0 z-10 h-0.5 animate-pulse bg-gradient-to-r from-indigo-500 via-cyan-400 to-emerald-400" />
              )}
              <iframe
                key={`${activeTab.id}-${activeTab.url}-${readerMode}-${blockImages}-${addons.dark_reader}`}
                title={activeTab.title}
                sandbox="allow-scripts allow-forms allow-popups"
                allowFullScreen
                srcDoc={activeTab.html}
                style={
                  zoom === 100
                    ? undefined
                    : {
                        width: `${(10000 / zoom).toFixed(2)}%`,
                        height: `${(10000 / zoom).toFixed(2)}%`,
                        transform: `scale(${zoom / 100})`,
                        transformOrigin: '0 0',
                      }
                }
                className={`h-full w-full border-0 ${isDarkCanvas ? 'bg-[#0b0f19]' : 'bg-white'}`}
              />
            </div>
          )}
        </div>

        {/* Tech-Savvy DevTools / Privacy Inspector Drawer */}
        {inspectorOpen && (
          <aside className="flex w-80 shrink-0 flex-col border-l border-white/10 bg-[#0d1220] p-4 text-xs">
            <div className="mb-3 flex items-center justify-between">
              <span className="flex items-center gap-1.5 font-semibold text-cyan-300">
                <Code2 className="h-4 w-4" />
                DevTools &amp; Privacy Inspector
              </span>
              <button onClick={() => setInspectorOpen(false)} className="text-slate-500 hover:text-slate-200">
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 space-y-4 overflow-y-auto pr-1">
              {/* Telemetry Grid */}
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-lg border border-white/8 bg-[#12182b] p-2">
                  <div className="text-[10px] text-slate-400">HTTP / Latency</div>
                  <div className="mt-0.5 font-mono font-semibold text-emerald-300">
                    {activeTab.statusCode || '—'} · {activeTab.inspector?.response_ms ?? 0}ms
                  </div>
                </div>
                <div className="rounded-lg border border-white/8 bg-[#12182b] p-2">
                  <div className="text-[10px] text-slate-400">Blocked / Cleaned</div>
                  <div className="mt-0.5 font-mono font-semibold text-amber-300">
                    {activeTab.blockedTrackers} / {activeTab.inspector?.cleaned_params ?? 0}
                  </div>
                </div>
                <div className="rounded-lg border border-white/8 bg-[#12182b] p-2">
                  <div className="text-[10px] text-slate-400">Proxied CSS / Imgs</div>
                  <div className="mt-0.5 font-mono font-semibold text-indigo-300">
                    {activeTab.inspector?.stylesheets_count ?? 0} / {activeTab.inspector?.images_count ?? 0}
                  </div>
                </div>
                <div className="rounded-lg border border-white/8 bg-[#12182b] p-2">
                  <div className="text-[10px] text-slate-400">Links / Banners Cut</div>
                  <div className="mt-0.5 font-mono font-semibold text-sky-300">
                    {activeTab.inspector?.links_count ?? 0} / {activeTab.inspector?.annoyances_removed ?? 0}
                  </div>
                </div>
              </div>

              {/* Tunnel Route */}
              <div className="rounded-lg border border-white/8 bg-[#12182b] p-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  Active Tunnel Route
                </div>
                <div className="mt-1 font-mono text-[11px] text-slate-200">
                  {vpn?.vpn_label || 'Direct'} · {vpn?.exit_ip || 'checking...'}
                </div>
                {vpn?.country && (
                  <div className="text-[10.5px] text-slate-400">
                    {[vpn.city, vpn.country, vpn.org].filter(Boolean).join(' · ')}
                  </div>
                )}
              </div>

              {/* Quick Copy Actions */}
              {activeTab.url && (
                <div className="flex gap-2">
                  <button
                    onClick={() => copyText('url', activeTab.url)}
                    className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-white/10 bg-white/5 py-1.5 text-[11px] text-slate-200 hover:bg-white/10"
                  >
                    {copiedKey === 'url' ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                    Copy URL
                  </button>
                  <button
                    onClick={() => copyText('text', activeTab.readerText)}
                    className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-white/10 bg-white/5 py-1.5 text-[11px] text-slate-200 hover:bg-white/10"
                  >
                    {copiedKey === 'text' ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                    Copy Text
                  </button>
                </div>
              )}

              {/* Page Headings Outline */}
              {activeTab.inspector && activeTab.inspector.headings.length > 0 && (
                <div>
                  <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Document Outline ({activeTab.inspector.headings.length})
                  </div>
                  <ul className="space-y-1 text-[11px] text-slate-300">
                    {activeTab.inspector.headings.slice(0, 12).map((h, i) => (
                      <li key={i} className="truncate rounded bg-white/4 px-2 py-1">
                        {h}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Meta Tags */}
              {activeTab.inspector && Object.keys(activeTab.inspector.meta_tags).length > 0 && (
                <div>
                  <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Meta / OpenGraph Tags
                  </div>
                  <div className="space-y-1.5 font-mono text-[10px]">
                    {Object.entries(activeTab.inspector.meta_tags).map(([k, v]) => (
                      <div key={k} className="rounded border border-white/6 bg-[#0a0e18] p-1.5">
                        <div className="text-cyan-300">{k}</div>
                        <div className="mt-0.5 break-words text-slate-400">{v}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </aside>
        )}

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
