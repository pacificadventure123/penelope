import { useEffect, useMemo, useRef, useState } from 'react'
import Hls from 'hls.js'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  BookmarkCheck,
  Clapperboard,
  Clock,
  ExternalLink,
  FileText,
  Film,
  History,
  Home,
  ListVideo,
  Maximize2,
  MessageSquarePlus,
  Minimize2,
  Newspaper,
  PictureInPicture2,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Star,
  Trash2,
  Tv,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { LiveNetworkEntry, VideoItem, VideoPlaylist } from '../types'
import type { FloatingPipPayload } from './FloatingVideoPip'

export type VideoBrowseCategory = 'movies' | 'tv' | 'news' | 'live'

interface VideoBrowserPanelProps {
  initialCategory?: VideoBrowseCategory | null
  onClearInitialCategory?: () => void
  onAskPenelopeAboutVideo: (prompt: string) => void
  onPopOutPip?: (payload: FloatingPipPayload) => void
}

type VideoView = 'search' | 'movies' | 'tv' | 'news' | 'live' | 'bookmarks' | 'playlists' | 'history'

const CATEGORY_SUBFILTERS: Record<VideoBrowseCategory, Array<{ id: string; label: string }>> = {
  movies: [
    { id: 'all', label: 'All Free Movies' },
    { id: 'scifi', label: 'Sci-Fi' },
    { id: 'action', label: 'Action' },
    { id: 'thriller', label: 'Thriller & Mystery' },
    { id: 'comedy', label: 'Comedy' },
    { id: 'documentary', label: 'Documentaries' },
    { id: 'classic', label: 'Classics & Noir' },
  ],
  tv: [
    { id: 'all', label: 'All Full Episodes' },
    { id: 'scifi', label: 'Sci-Fi & Tech' },
    { id: 'science', label: 'Nature & Science' },
    { id: 'crime', label: 'Crime & Mystery' },
    { id: 'comedy', label: 'Comedy & Talk' },
    { id: 'history', label: 'History' },
  ],
  news: [
    { id: 'all', label: 'Top Headlines' },
    { id: 'world', label: 'World News' },
    { id: 'us', label: 'US News' },
    { id: 'tech', label: 'Tech & AI' },
    { id: 'finance', label: 'Finance & Markets' },
    { id: 'science', label: 'Science & Space' },
  ],
  live: [
    { id: 'all', label: '24/7 Live News' },
    { id: 'news', label: 'Breaking World Live' },
    { id: 'space', label: 'NASA & Earth Live' },
    { id: 'music', label: 'Lo-Fi & Music Radio' },
    { id: 'nature', label: 'Live Nature & City Cams' },
    { id: 'markets', label: 'Live Markets' },
    { id: 'gaming', label: 'Live Gaming' },
  ],
}

const LIVE_CATEGORY_ORDER: string[] = [
  'Major US Networks',
  'Movies 24/7',
  'HD 1080p',
  'British TV',
  'Sports',
  'World & Business News',
  'TV Series & Entertainment',
  'Documentaries & Science',
  'Kids & Family',
  'Music & Radio',
  'Lifestyle & Community',
]

const COUNTRY_FILTERS: Array<{ id: string; label: string }> = [
  { id: 'ALL', label: 'All English' },
  { id: 'US', label: 'US' },
  { id: 'UK', label: 'UK' },
  { id: 'CA', label: 'Canada' },
  { id: 'AU', label: 'Australia' },
  { id: 'INTL', label: 'International' },
]

const MAJOR_TV_BRANDS: Array<{ id: string; label: string; color: string; regex: RegExp }> = [
  { id: 'FOX', label: 'FOX', color: '#f97316', regex: /\bfox\b/i },
  { id: 'NBC', label: 'NBC', color: '#38bdf8', regex: /\bnbc\b/i },
  { id: 'CBS', label: 'CBS', color: '#3b82f6', regex: /\bcbs\b/i },
  { id: 'ABC', label: 'ABC', color: '#ef4444', regex: /\babc\b/i },
  { id: 'CNN', label: 'CNN', color: '#dc2626', regex: /\bcnn\b/i },
  { id: 'PBS', label: 'PBS', color: '#60a5fa', regex: /\bpbs\b/i },
  { id: 'ION', label: 'ION', color: '#a855f7', regex: /\bion\b/i },
  { id: 'BBC', label: 'BBC', color: '#f43f5e', regex: /\bbbc\b/i },
]

const QUICK_TOPICS = [
  'Local AI LLMs & LM Studio',
  'AMD RX 7800 XT gaming benchmarks',
  'Python FastAPI tutorial',
  'Space & Astrophysics documentary',
  'Lo-fi hip hop beats to work to',
  'Steampunk sci-fi short film',
]

export function VideoBrowserPanel({
  initialCategory,
  onClearInitialCategory,
  onAskPenelopeAboutVideo,
  onPopOutPip,
}: VideoBrowserPanelProps) {
  const [view, setView] = useState<VideoView>('search')
  const [subfilter, setSubfilter] = useState<string>('all')
  const [browseSort, setBrowseSort] = useState<string>('release_newest')
  const [query, setQuery] = useState('')
  const [source, setSource] = useState<'all' | 'youtube' | 'other'>('all')
  const [duration, setDuration] = useState<'any' | 'short' | 'medium' | 'long'>('any')
  const [sort, setSort] = useState<'relevance' | 'release_newest' | 'release_oldest' | 'views'>('relevance')

  const [results, setResults] = useState<VideoItem[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)

  // Live Networks with health check & auto-healing + Full English IPTV Directory
  const [networks, setNetworks] = useState<LiveNetworkEntry[]>([])
  const [networkCategoryFilter, setNetworkCategoryFilter] = useState<string>('Major US Networks')
  const [networkBrandFilter, setNetworkBrandFilter] = useState<string | null>(null)
  const [networkCountryFilter, setNetworkCountryFilter] = useState<string>('ALL')
  const [networkStatusFilter, setNetworkStatusFilter] = useState<'playable' | 'live' | 'all'>('playable')
  const [visibleChannelLimit, setVisibleChannelLimit] = useState<number>(60)
  const [syncingIptv, setSyncingIptv] = useState<boolean>(false)
  const [verifyingSlice, setVerifyingSlice] = useState<boolean>(false)
  const [hdOnlyFilter, setHdOnlyFilter] = useState<boolean>(false)
  const [pinnedOnlyFilter, setPinnedOnlyFilter] = useState<boolean>(false)
  const [pinnedNetworkIds, setPinnedNetworkIds] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem('penelope_pinned_channels')
      return raw ? (JSON.parse(raw) as string[]) : []
    } catch {
      return []
    }
  })
  const [networkSearch, setNetworkSearch] = useState<string>('')
  const [checkingNetworks, setCheckingNetworks] = useState(false)
  const [resolvingNetId, setResolvingNetId] = useState<string | null>(null)
  const [networkNotice, setNetworkNotice] = useState<string | null>(null)
  const hlsVideoRef = useRef<HTMLVideoElement | null>(null)

  const togglePinNetwork = (id: string) => {
    setPinnedNetworkIds((prev) => {
      const next = prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
      try {
        localStorage.setItem('penelope_pinned_channels', JSON.stringify(next))
      } catch {
        // ignore storage quota errors
      }
      return next
    })
  }

  const networkCategories = useMemo(() => {
    const present = new Set(networks.map((n) => n.category))
    const ordered = LIVE_CATEGORY_ORDER.filter((c) => present.has(c))
    const extras = Array.from(present)
      .filter((c) => !LIVE_CATEGORY_ORDER.includes(c))
      .sort()
    return [...ordered, ...extras, 'All']
  }, [networks])

  const filteredNetworks = useMemo(() => {
    const q = networkSearch.trim().toLowerCase()
    const pinnedSet = new Set(pinnedNetworkIds)
    const activeBrand = networkBrandFilter
      ? MAJOR_TV_BRANDS.find((b) => b.id === networkBrandFilter) || null
      : null
    const list = networks.filter((n) => {
      if (networkStatusFilter === 'live' && n.status !== 'live') return false
      if (networkStatusFilter === 'playable' && n.status === 'offline') return false
      if (pinnedOnlyFilter && !pinnedSet.has(n.id)) return false
      if (hdOnlyFilter && !n.is_hd) return false
      if (networkCountryFilter !== 'ALL') {
        const cc = (n.country || 'INTL').toUpperCase()
        if (networkCountryFilter === 'INTL') {
          if (['US', 'UK', 'CA', 'AU'].includes(cc)) return false
        } else if (cc !== networkCountryFilter) {
          return false
        }
      }
      if (activeBrand) {
        if (!activeBrand.regex.test(n.name)) return false
      } else if (!q && networkCategoryFilter !== 'All' && n.category !== networkCategoryFilter) {
        return false
      }
      if (!q) return true
      return (
        n.name.toLowerCase().includes(q) ||
        n.category.toLowerCase().includes(q) ||
        (n.country || '').toLowerCase().includes(q) ||
        (n.quality || '').toLowerCase().includes(q) ||
        (n.video?.title || '').toLowerCase().includes(q)
      )
    })
    return [...list].sort((a, b) => {
      const pinDiff = Number(pinnedSet.has(b.id)) - Number(pinnedSet.has(a.id))
      if (pinDiff !== 0) return pinDiff
      const statusRank = (s: string) => (s === 'live' ? 0 : s === 'ready' ? 1 : 2)
      const stDiff = statusRank(a.status) - statusRank(b.status)
      if (stDiff !== 0) return stDiff
      return Number(Boolean(b.curated)) - Number(Boolean(a.curated))
    })
  }, [
    networks,
    networkCategoryFilter,
    networkBrandFilter,
    networkCountryFilter,
    networkStatusFilter,
    hdOnlyFilter,
    pinnedOnlyFilter,
    pinnedNetworkIds,
    networkSearch,
  ])

  useEffect(() => {
    setVisibleChannelLimit(60)
  }, [
    networkCategoryFilter,
    networkBrandFilter,
    networkCountryFilter,
    networkStatusFilter,
    hdOnlyFilter,
    pinnedOnlyFilter,
    networkSearch,
  ])

  const [bookmarks, setBookmarks] = useState<VideoItem[]>([])
  const [history, setHistory] = useState<VideoItem[]>([])
  const [playlists, setPlaylists] = useState<VideoPlaylist[]>([])
  const [selectedPlaylistId, setSelectedPlaylistId] = useState<string>('pl_watch_later')
  const [newPlaylistName, setNewPlaylistName] = useState('')

  // Active built-in player state
  const [activeVideo, setActiveVideo] = useState<VideoItem | null>(null)
  const [playerMode, setPlayerMode] = useState<'direct' | 'embed' | 'hls'>('direct')
  const [playerError, setPlayerError] = useState<string | null>(null)

  useEffect(() => {
    if (!activeVideo || !hlsVideoRef.current) return
    const isHlsBroadcast = playerMode === 'hls' && Boolean(activeVideo.hls_url)
    const isYtDirect =
      playerMode === 'direct' &&
      (activeVideo.source === 'youtube' ||
        activeVideo.url.includes('youtube.com') ||
        activeVideo.url.includes('youtu.be'))
    if (!isHlsBroadcast && !isYtDirect) return

    const videoEl = hlsVideoRef.current
    const proxiedSrc = isHlsBroadcast
      ? `/api/videos/hls-proxy?url=${encodeURIComponent(activeVideo.hls_url!)}`
      : `/api/videos/yt-hls?url=${encodeURIComponent(activeVideo.url)}`

    if (Hls.isSupported()) {
      const hls = new Hls({ enableWorker: true, lowLatencyMode: isHlsBroadcast })
      hls.loadSource(proxiedSrc)
      hls.attachMedia(videoEl)
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        videoEl.play().catch(() => {})
      })
      hls.on(Hls.Events.ERROR, (_ev, data) => {
        if (data.fatal) {
          hls.destroy()
          if (isHlsBroadcast) {
            setPlayerError('HLS broadcast stream interrupted. Click Check & Auto-Heal to refresh.')
          } else if (activeVideo.embed_url) {
            setPlayerError('Direct stream unavailable for this video. Switched to Embed player.')
            setPlayerMode('embed')
          }
        }
      })
      return () => {
        hls.destroy()
      }
    } else if (videoEl.canPlayType('application/vnd.apple.mpegurl')) {
      videoEl.src = proxiedSrc
      videoEl.play().catch(() => {})
    }
  }, [playerMode, activeVideo?.hls_url, activeVideo?.video_uid, activeVideo?.url, activeVideo?.source, activeVideo?.embed_url])
  const handlePopOutVideoPip = () => {
    if (!activeVideo || !onPopOutPip) return
    const currentTime = hlsVideoRef.current?.currentTime || 0
    try {
      hlsVideoRef.current?.pause()
      if (document.pictureInPictureElement === hlsVideoRef.current) {
        document.exitPictureInPicture().catch(() => {})
      }
    } catch {
      // ignore
    }
    const isHlsBroadcast = playerMode === 'hls' && Boolean(activeVideo.hls_url)
    const isYt =
      activeVideo.source === 'youtube' ||
      activeVideo.url.includes('youtube.com') ||
      activeVideo.url.includes('youtu.be')
    onPopOutPip({
      id: `vb-${activeVideo.video_uid}-${Date.now()}`,
      title: activeVideo.title,
      channel: activeVideo.channel,
      url: activeVideo.url,
      hlsUrl: isHlsBroadcast
        ? `/api/videos/hls-proxy?url=${encodeURIComponent(activeVideo.hls_url!)}`
        : isYt
          ? `/api/videos/yt-hls?url=${encodeURIComponent(activeVideo.url)}`
          : undefined,
      streamUrl: `/api/videos/stream?url=${encodeURIComponent(activeVideo.url)}`,
      embedUrl: activeVideo.embed_url,
      thumbnail: activeVideo.thumbnail,
      isLive: isHlsBroadcast || activeVideo.duration === 'LIVE',
      startTime: currentTime,
      originTab: 'videos',
    })
    // Clear inline player so audio doesn't play twice when docked in Floating PiP
    setActiveVideo(null)
  }

  // Intercept browser's built-in <video> PiP icon so it transfers into Penelope's persistent Floating PiP!
  useEffect(() => {
    const el = hlsVideoRef.current
    if (!el || !activeVideo || !onPopOutPip) return
    const onNativePip = () => {
      handlePopOutVideoPip()
    }
    el.addEventListener('enterpictureinpicture', onNativePip)
    return () => el.removeEventListener('enterpictureinpicture', onNativePip)
  }, [activeVideo?.video_uid, playerMode, onPopOutPip])

  const [theater, setTheater] = useState(false)
  const [videoNavStack, setVideoNavStack] = useState<
    Array<{ view: VideoView; query: string; video: VideoItem | null }>
  >([{ view: 'search', query: '', video: null }])
  const [videoNavIdx, setVideoNavIdx] = useState(0)
  const [summarizing, setSummarizing] = useState(false)
  const [summaryData, setSummaryData] = useState<{
    summary: string
    has_transcript: boolean
    model_used: string
    transcript_excerpt: string
  } | null>(null)
  const [summaryError, setSummaryError] = useState<string | null>(null)
  const [showTranscript, setShowTranscript] = useState(false)
  const [fullTranscript, setFullTranscript] = useState<string | null>(null)
  const [loadingTranscript, setLoadingTranscript] = useState(false)
  const [playlistFeedback, setPlaylistFeedback] = useState<string | null>(null)

  const bookmarkIds = useMemo(
    () => new Set(bookmarks.map((b) => b.video_uid)),
    [bookmarks],
  )

  const refreshLibrary = async () => {
    try {
      const [bms, hist, pls] = await Promise.all([
        api.listVideoBookmarks(),
        api.listVideoHistory(),
        api.listVideoPlaylists(),
      ])
      setBookmarks(bms)
      setHistory(hist)
      setPlaylists(pls)
    } catch {
      // ignore initial load errors
    }
  }

  useEffect(() => {
    refreshLibrary()
  }, [])

  const refreshLiveNetworks = async (forceRecheck = false) => {
    setCheckingNetworks(true)
    setNetworkNotice(null)
    try {
      const list = await api.listLiveNetworks(forceRecheck, true)
      setNetworks(list)
      if (forceRecheck) {
        const liveCount = list.filter((n) => n.status === 'live').length
        const readyCount = list.filter((n) => n.status === 'ready').length
        const healedCount = list.filter((n) => n.healed).length
        setNetworkNotice(
          `Checked core networks: ${liveCount} verified live · ${readyCount} English IPTV directory channels ready` +
            (healedCount > 0 ? ` (${healedCount} auto-healed)` : '.'),
        )
      }
    } catch (err) {
      setNetworkNotice(err instanceof Error ? err.message : 'Network health check failed')
    } finally {
      setCheckingNetworks(false)
    }
  }

  const handleSyncEnglishIptv = async () => {
    setSyncingIptv(true)
    setNetworkNotice('Syncing full public English-speaking IPTV directory (iptv-org)...')
    try {
      const stats = await api.syncEnglishIptv(true)
      const list = await api.listLiveNetworks(false, true)
      setNetworks(list)
      setNetworkNotice(
        `Synced ${list.length.toLocaleString()} English IPTV channels (${stats.verified_live} directory + curated verified live).`,
      )
    } catch (err) {
      setNetworkNotice(err instanceof Error ? err.message : 'English IPTV sync failed')
    } finally {
      setSyncingIptv(false)
    }
  }

  const handleVerifyVisibleIptv = async () => {
    const unverifiedIds = filteredNetworks
      .filter((n) => !n.curated && n.status === 'ready')
      .slice(0, 60)
      .map((n) => n.id)
    if (unverifiedIds.length === 0) {
      setNetworkNotice('All channels in this view have already been verified!')
      return
    }
    setVerifyingSlice(true)
    setNetworkNotice(`Live-checking ${unverifiedIds.length} English IPTV channels in this view...`)
    try {
      const res = await api.verifyEnglishIptv({
        channel_ids: unverifiedIds,
        only_unverified: false,
        limit: unverifiedIds.length,
      })
      const list = await api.listLiveNetworks(false, true)
      setNetworks(list)
      setNetworkNotice(
        `Verified ${res.checked} channels: ${res.live} confirmed LIVE, ${res.offline} offline (hidden by Playable filter).`,
      )
    } catch (err) {
      setNetworkNotice(err instanceof Error ? err.message : 'Batch verification failed')
    } finally {
      setVerifyingSlice(false)
    }
  }

  const handlePlayNetwork = async (net: LiveNetworkEntry) => {
    setResolvingNetId(net.id)
    setNetworkNotice(`Verifying ${net.name} stream is active before loading...`)
    try {
      const verified = await api.resolveLiveNetwork(net.id)
      setNetworks((prev) => prev.map((n) => (n.id === net.id ? verified : n)))
      if (verified.status === 'live' && verified.video) {
        setNetworkNotice(
          verified.healed
            ? `${net.name} link had rotated — auto-healed with a fresh active livestream!`
            : `${net.name} verified live! Loading player...`,
        )
        setTimeout(() => setNetworkNotice(null), 4000)
        await openVideo(verified.video)
      } else {
        setNetworkNotice(`${net.name} has no active public livestream right now. Try another network or check again later.`)
      }
    } catch (err) {
      setNetworkNotice(err instanceof Error ? err.message : `Could not verify ${net.name}`)
    } finally {
      setResolvingNetId(null)
    }
  }

  const loadCategory = async (
    cat: VideoBrowseCategory,
    sub = 'all',
    pushNav = true,
    overrideSort?: string,
  ) => {
    const nextSort =
      overrideSort !== undefined
        ? overrideSort
        : cat === 'news'
          ? 'release_newest'
          : cat === 'movies' || cat === 'tv'
            ? browseSort
            : 'relevance'
    setView(cat)
    setSubfilter(sub)
    if (overrideSort !== undefined) setBrowseSort(overrideSort)
    setSearching(true)
    setSearchError(null)
    if (pushNav) {
      pushVideoNav({ view: cat, query: sub, video: activeVideo })
    }
    if (cat === 'live' && networks.length === 0) {
      refreshLiveNetworks(false)
    }
    try {
      const vids = await api.browseVideos(cat, sub, nextSort, 24)
      setResults(vids)
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : `Failed to load ${cat}`)
    } finally {
      setSearching(false)
    }
  }

  useEffect(() => {
    if (initialCategory) {
      loadCategory(initialCategory, 'all', true)
      onClearInitialCategory?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialCategory])

  const pushVideoNav = (next: { view: VideoView; query: string; video: VideoItem | null }) => {
    setVideoNavStack((prev) => {
      const sliced = prev.slice(0, videoNavIdx + 1)
      return [...sliced, next]
    })
    setVideoNavIdx((i) => i + 1)
  }

  const goVideoNav = (delta: -1 | 1) => {
    const nextIdx = videoNavIdx + delta
    if (nextIdx < 0 || nextIdx >= videoNavStack.length) return
    const entry = videoNavStack[nextIdx]
    setVideoNavIdx(nextIdx)
    setView(entry.view)
    setQuery(entry.query)
    setActiveVideo(entry.video)
    setPlayerError(null)
  }

  const goVideoHome = () => {
    setView('search')
    setQuery('')
    setResults([])
    setActiveVideo(null)
    setPlayerError(null)
    pushVideoNav({ view: 'search', query: '', video: null })
  }

  const runSearch = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? query).trim()
    if (!q) return
    if (overrideQuery !== undefined) setQuery(overrideQuery)
    setView('search')
    setSearching(true)
    setSearchError(null)
    pushVideoNav({ view: 'search', query: q, video: activeVideo })
    try {
      const vids = await api.searchVideos({ q, source, duration, sort, limit: 24 })
      setResults(vids)
      // If the user pasted a direct video URL, open it in the player immediately
      if (q.startsWith('http://') || q.startsWith('https://')) {
        if (vids.length === 1) {
          openVideo(vids[0])
        }
      }
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : 'Video search failed')
    } finally {
      setSearching(false)
    }
  }

  const openVideo = async (video: VideoItem) => {
    const isHls = Boolean(video.hls_url) || video.source === 'hls'
    const isLiveStream = Boolean(video.is_live) || video.duration.toUpperCase() === 'LIVE'
    setActiveVideo(video)
    setPlayerMode(isHls ? 'hls' : isLiveStream ? 'embed' : 'direct')
    setPlayerError(null)
    setSummaryData(null)
    setSummaryError(null)
    setShowTranscript(false)
    setFullTranscript(null)
    setPlaylistFeedback(null)
    pushVideoNav({ view, query, video })
    try {
      await api.recordVideoWatch(video)
      const hist = await api.listVideoHistory()
      setHistory(hist)
    } catch {
      // ignore
    }
  }

  const toggleBookmark = async (video: VideoItem) => {
    if (bookmarkIds.has(video.video_uid)) {
      await api.deleteVideoBookmark(video.video_uid)
    } else {
      await api.saveVideoBookmark(video)
    }
    const bms = await api.listVideoBookmarks()
    setBookmarks(bms)
  }

  const handleAddToPlaylist = async (playlistId: string, video: VideoItem) => {
    await api.addVideoToPlaylist(playlistId, video)
    const pls = await api.listVideoPlaylists()
    setPlaylists(pls)
    const pl = pls.find((p) => p.id === playlistId)
    setPlaylistFeedback(`Added to "${pl?.name || 'Playlist'}"`)
    setTimeout(() => setPlaylistFeedback(null), 2000)
  }

  const handleRemoveFromPlaylist = async (playlistId: string, videoUid: string) => {
    await api.removeVideoFromPlaylist(playlistId, videoUid)
    setPlaylists(await api.listVideoPlaylists())
  }

  const handleCreatePlaylist = async () => {
    if (!newPlaylistName.trim()) return
    const created = await api.createVideoPlaylist(newPlaylistName.trim())
    setNewPlaylistName('')
    const pls = await api.listVideoPlaylists()
    setPlaylists(pls)
    setSelectedPlaylistId(created.id)
  }

  const handleDeletePlaylist = async (id: string) => {
    await api.deleteVideoPlaylist(id)
    const pls = await api.listVideoPlaylists()
    setPlaylists(pls)
    setSelectedPlaylistId('pl_watch_later')
  }

  const handleSummarize = async () => {
    if (!activeVideo) return
    setSummarizing(true)
    setSummaryError(null)
    try {
      const res = await api.summarizeVideo(activeVideo)
      setSummaryData(res)
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : 'Local AI summary failed')
    } finally {
      setSummarizing(false)
    }
  }

  const handleLoadTranscript = async () => {
    if (!activeVideo) return
    if (showTranscript) {
      setShowTranscript(false)
      return
    }
    setShowTranscript(true)
    if (fullTranscript !== null) return
    setLoadingTranscript(true)
    try {
      const tr = await api.getVideoTranscript(activeVideo.video_id)
      setFullTranscript(tr.timestamped_text || '(Transcript was empty)')
    } catch (err) {
      setFullTranscript(
        err instanceof Error ? err.message : 'Captions are unavailable for this video.',
      )
    } finally {
      setLoadingTranscript(false)
    }
  }

  const handleAskInChat = async () => {
    if (!activeVideo) return
    let excerpt = summaryData?.transcript_excerpt || fullTranscript || ''
    if (!excerpt && activeVideo.source === 'youtube' && activeVideo.video_id) {
      try {
        const tr = await api.getVideoTranscript(activeVideo.video_id)
        excerpt = tr.timestamped_text.slice(0, 6000)
      } catch {
        // proceed with title + URL
      }
    }
    const prompt = excerpt
      ? `Let's discuss this video I'm watching:\nTitle: ${activeVideo.title}\nChannel: ${activeVideo.channel}\nURL: ${activeVideo.url}\n\nTranscript excerpt:\n${excerpt.slice(0, 6000)}\n\nGive me a quick overview and ask what I'd like to explore about it.`
      : `Let's discuss this video:\nTitle: ${activeVideo.title}\nChannel: ${activeVideo.channel}\nURL: ${activeVideo.url}\n\nWhat can you tell me about this topic?`
    onAskPenelopeAboutVideo(prompt)
  }

  const renderVideoCard = (
    video: VideoItem,
    extraAction?: { label: string; onClick: () => void },
  ) => {
    const saved = bookmarkIds.has(video.video_uid)
    const isPlaying = activeVideo?.video_uid === video.video_uid
    return (
      <div
        key={video.video_uid}
        className={`group flex flex-col overflow-hidden rounded-xl border bg-[#121624] transition ${
          isPlaying
            ? 'border-indigo-400/60 ring-1 ring-indigo-400/30'
            : 'border-white/8 hover:border-indigo-400/35 hover:bg-[#161b2c]'
        }`}
      >
        <div
          onClick={() => openVideo(video)}
          className="relative aspect-video w-full cursor-pointer overflow-hidden bg-[#080a10]"
        >
          {video.thumbnail ? (
            <img
              src={video.thumbnail}
              alt={video.title}
              loading="lazy"
              className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
            />
          ) : (
            <div className="flex h-full w-full items-center justify-center text-slate-600">
              <Film className="h-10 w-10" />
            </div>
          )}
          <div className="absolute inset-0 flex items-center justify-center bg-black/0 transition group-hover:bg-black/30">
            <div className="flex h-10 w-10 scale-90 items-center justify-center rounded-full bg-indigo-500/90 text-white opacity-0 shadow-lg transition group-hover:scale-100 group-hover:opacity-100">
              <Play className="ml-0.5 h-5 w-5 fill-current" />
            </div>
          </div>
          <span
            title={
              video.release_year
                ? `Actual release year (${video.release_source ? `verified via ${video.release_source}` : 'title/catalog'}) — not YouTube upload time`
                : undefined
            }
            className={`absolute left-2 top-2 rounded px-1.5 py-0.5 text-[10px] font-semibold tracking-wide backdrop-blur ${
              video.release_year
                ? 'bg-emerald-600/90 text-white shadow'
                : 'bg-black/75 uppercase text-slate-200'
            }`}
          >
            {video.release_year
              ? view === 'tv'
                ? `Premiered ${video.release_year}`
                : `Released ${video.release_year}`
              : video.source}
          </span>
          {video.duration && (
            <span
              className={`absolute bottom-2 right-2 rounded px-1.5 py-0.5 font-mono text-[10.5px] font-semibold ${
                video.is_live || video.duration.toUpperCase() === 'LIVE'
                  ? 'flex items-center gap-1 bg-rose-600 text-white'
                  : 'bg-black/80 text-white'
              }`}
            >
              {(video.is_live || video.duration.toUpperCase() === 'LIVE') && (
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white" />
              )}
              {video.duration}
            </span>
          )}
        </div>

        <div className="flex flex-1 flex-col justify-between p-3">
          <div>
            <button
              onClick={() => openVideo(video)}
              className="line-clamp-2 text-left text-xs font-semibold leading-snug text-slate-100 hover:text-indigo-300"
            >
              {video.title}
            </button>
            <div className="mt-1 truncate text-[11px] text-slate-400">{video.channel}</div>
            {(video.release_year || video.views || video.published) && (
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-slate-500">
                {video.release_year && (
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-semibold text-emerald-300">
                    {view === 'tv' ? `Premiered ${video.release_year}` : `Released ${video.release_year}`}
                    {video.release_source &&
                    video.release_source !== 'title' &&
                    video.release_source !== 'upload_date'
                      ? ` · ${video.release_source.toUpperCase()}`
                      : ''}
                  </span>
                )}
                <span className="truncate">
                  {[
                    video.views,
                    video.published
                      ? view === 'movies' || view === 'tv'
                        ? `Posted ${video.published}`
                        : video.published
                      : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </div>
            )}
          </div>

          <div className="mt-2.5 flex items-center justify-between gap-1.5 border-t border-white/6 pt-2">
            <div className="flex items-center gap-1">
              <button
                onClick={() => toggleBookmark(video)}
                title={saved ? 'Remove bookmark' : 'Save bookmark locally'}
                className={`rounded-md p-1.5 transition ${
                  saved
                    ? 'bg-amber-500/15 text-amber-300'
                    : 'text-slate-400 hover:bg-white/10 hover:text-slate-200'
                }`}
              >
                {saved ? (
                  <BookmarkCheck className="h-3.5 w-3.5" />
                ) : (
                  <Bookmark className="h-3.5 w-3.5" />
                )}
              </button>
              <button
                onClick={() => handleAddToPlaylist('pl_watch_later', video)}
                title="Add to Watch Later"
                className="rounded-md p-1.5 text-slate-400 transition hover:bg-white/10 hover:text-indigo-200"
              >
                <Clock className="h-3.5 w-3.5" />
              </button>
            </div>

            {extraAction ? (
              <button
                onClick={extraAction.onClick}
                className="rounded-md px-2 py-1 text-[10.5px] text-rose-300 hover:bg-rose-500/15"
              >
                {extraAction.label}
              </button>
            ) : (
              <button
                onClick={() => openVideo(video)}
                className="rounded-md bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25"
              >
                Watch
              </button>
            )}
          </div>
        </div>
      </div>
    )
  }

  const activePlaylist = playlists.find((p) => p.id === selectedPlaylistId) || playlists[0]

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#0b0d14]">
      {/* Top Video Search & Filter Bar */}
      <div className="shrink-0 border-b border-white/8 bg-[#0f121d] px-5 py-3.5">
        <div className="mx-auto flex max-w-6xl flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {/* Video Browser Back / Forward / Home */}
            <div className="flex items-center gap-0.5 rounded-xl border border-white/10 bg-[#151929] p-0.5">
              <button
                disabled={videoNavIdx <= 0}
                onClick={() => goVideoNav(-1)}
                title="Back"
                className="rounded-lg p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
              </button>
              <button
                disabled={videoNavIdx >= videoNavStack.length - 1}
                onClick={() => goVideoNav(1)}
                title="Forward"
                className="rounded-lg p-1.5 text-slate-200 hover:bg-white/10 disabled:opacity-30"
              >
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={goVideoHome}
                title="Videos Home"
                className="rounded-lg p-1.5 text-slate-200 hover:bg-white/10"
              >
                <Home className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="relative min-w-[240px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && runSearch()}
                placeholder="Search YouTube, Vimeo, Dailymotion — or paste any video URL..."
                className="w-full rounded-xl border border-white/10 bg-[#151929] py-2 pl-9 pr-3 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/50"
              />
            </div>

            <button
              disabled={searching || !query.trim()}
              onClick={() => runSearch()}
              className="flex items-center gap-1.5 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-400 disabled:opacity-45"
            >
              <Search className="h-3.5 w-3.5" />
              {searching ? 'Searching...' : 'Search'}
            </button>

            {/* Sub-Navigation Pills: Browse (Live TV / Movies / TV Shows / News / Explore) | Library */}
            <div className="flex flex-wrap items-center gap-1 rounded-xl border border-white/8 bg-[#141826] p-1 text-xs">
              {(
                [
                  { id: 'live', label: 'Live TV', icon: Radio },
                  { id: 'movies', label: 'Movies', icon: Clapperboard },
                  { id: 'tv', label: 'TV Shows', icon: Tv },
                  { id: 'news', label: 'News', icon: Newspaper },
                  { id: 'search', label: 'Explore', icon: Film },
                ] as const
              ).map((tab) => {
                const Icon = tab.icon
                const isLiveTab = tab.id === 'live'
                const isActive = view === tab.id
                return (
                  <button
                    key={tab.id}
                    onClick={() => {
                      if (
                        tab.id === 'movies' ||
                        tab.id === 'tv' ||
                        tab.id === 'news' ||
                        tab.id === 'live'
                      ) {
                        loadCategory(tab.id, 'all', true)
                      } else {
                        setView(tab.id)
                        pushVideoNav({ view: tab.id, query, video: activeVideo })
                      }
                    }}
                    className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
                      isActive
                        ? isLiveTab
                          ? 'bg-rose-500/25 text-rose-200 ring-1 ring-rose-400/40'
                          : 'bg-indigo-500/25 text-indigo-200'
                        : isLiveTab
                          ? 'text-rose-300/90 hover:bg-rose-500/15 hover:text-rose-200'
                          : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {isLiveTab ? (
                      <span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" />
                    ) : (
                      <Icon className="h-3.5 w-3.5" />
                    )}
                    <span>{tab.label}</span>
                  </button>
                )
              })}

              <span className="mx-0.5 h-4 w-px bg-white/10" />

              {(
                [
                  { id: 'bookmarks', label: `Saved (${bookmarks.length})`, icon: Bookmark },
                  { id: 'playlists', label: 'Playlists', icon: ListVideo },
                  { id: 'history', label: 'History', icon: History },
                ] as const
              ).map((tab) => {
                const Icon = tab.icon
                const isActive = view === tab.id
                return (
                  <button
                    key={tab.id}
                    onClick={() => {
                      setView(tab.id)
                      pushVideoNav({ view: tab.id, query, video: activeVideo })
                    }}
                    className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
                      isActive
                        ? 'bg-indigo-500/25 text-indigo-200'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{tab.label}</span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Category Sub-Filters & Release Date Sort for Movies / TV Shows / News / LIVE */}
          {(view === 'movies' || view === 'tv' || view === 'news' || view === 'live') && (
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-1.5">
                {CATEGORY_SUBFILTERS[view].map((sf) => (
                  <button
                    key={sf.id}
                    disabled={searching}
                    onClick={() => loadCategory(view, sf.id, true)}
                    className={`rounded-full px-3 py-1 font-medium transition ${
                      subfilter === sf.id
                        ? view === 'live'
                          ? 'bg-rose-500 text-white'
                          : 'bg-indigo-500 text-white'
                        : 'border border-white/10 bg-[#141826] text-slate-300 hover:border-indigo-400/40 hover:text-white'
                    }`}
                  >
                    {sf.label}
                  </button>
                ))}
              </div>

              {(view === 'movies' || view === 'tv' || view === 'news') && (
                <div className="flex flex-wrap items-center gap-2">
                  {(view === 'movies' || view === 'tv') && (
                    <span className="hidden rounded-full border border-emerald-400/25 bg-emerald-500/10 px-2.5 py-0.5 text-[10px] font-medium text-emerald-300 md:inline">
                      Sorted by actual release year (IMDb/TVMaze) — not upload date
                    </span>
                  )}
                  <div className="flex items-center gap-1.5">
                    <span className="text-slate-400">Sort:</span>
                    <select
                      value={browseSort}
                      disabled={searching}
                      onChange={(e) => loadCategory(view, subfilter, false, e.target.value)}
                      className="rounded-lg border border-white/10 bg-[#141826] px-2.5 py-1 text-[11px] font-medium text-slate-100 outline-none focus:border-indigo-400/50"
                    >
                      <option value="release_newest">
                        {view === 'news'
                          ? 'Latest Headlines'
                          : 'Actual Release Year (Newest First)'}
                      </option>
                      <option value="release_oldest">
                        {view === 'news'
                          ? 'Oldest First'
                          : 'Actual Release Year (Oldest / Classics)'}
                      </option>
                      <option value="views">Most Popular (Views)</option>
                      <option value="relevance">Relevance</option>
                    </select>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Filter Row */}
          {view === 'search' && (
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <div className="flex items-center gap-1">
                {(['all', 'youtube', 'other'] as const).map((src) => (
                  <button
                    key={src}
                    onClick={() => setSource(src)}
                    className={`rounded-lg px-2.5 py-1 font-medium transition ${
                      source === src
                        ? 'bg-white/12 text-slate-100'
                        : 'text-slate-400 hover:bg-white/6 hover:text-slate-200'
                    }`}
                  >
                    {src === 'all' ? 'All Sources' : src === 'youtube' ? 'YouTube' : 'Vimeo / Other'}
                  </button>
                ))}
              </div>

              <span className="h-3.5 w-px bg-white/10" />

              <select
                value={duration}
                onChange={(e) => setDuration(e.target.value as typeof duration)}
                className="rounded-lg border border-white/8 bg-[#141826] px-2 py-1 text-[11px] text-slate-200 outline-none"
              >
                <option value="any">Any duration</option>
                <option value="short">Short (&lt; 4 min)</option>
                <option value="medium">Medium (4–20 min)</option>
                <option value="long">Long (&gt; 20 min)</option>
              </select>

              <select
                value={sort}
                onChange={(e) => setSort(e.target.value as typeof sort)}
                className="rounded-lg border border-white/8 bg-[#141826] px-2 py-1 text-[11px] text-slate-200 outline-none"
              >
                <option value="relevance">Sort: Relevance</option>
                <option value="release_newest">Sort: Release Date (Newest)</option>
                <option value="release_oldest">Sort: Release Date (Oldest)</option>
                <option value="views">Sort: Most Viewed</option>
              </select>

              <span className="ml-auto hidden text-[10.5px] text-slate-500 md:inline">
                Privacy-enhanced player · Local SQLite library · Local LM Studio summaries
              </span>
            </div>
          )}
        </div>
      </div>

      {/* Main Scrollable Workspace */}
      <div className="flex-1 overflow-y-auto px-5 py-5">
        <div className="mx-auto max-w-6xl space-y-6">
          {/* Built-in Distraction-Free Video Player */}
          {activeVideo && (
            <section className="overflow-hidden rounded-2xl border border-indigo-400/25 bg-[#101422] shadow-2xl shadow-black/40">
              <div className={`grid gap-0 ${theater ? 'grid-cols-1' : 'lg:grid-cols-3'}`}>
                {/* Built-in Player (HLS Broadcast, Direct Stream, or Embed) */}
                <div className={theater ? 'w-full' : 'lg:col-span-2'}>
                  <div className="relative aspect-video w-full bg-black">
                    {playerMode === 'hls' && activeVideo.hls_url ? (
                      <video
                        ref={hlsVideoRef}
                        key={`hls-${activeVideo.video_uid}`}
                        controls
                        autoPlay
                        playsInline
                        className="h-full w-full bg-black"
                      />
                    ) : playerMode === 'direct' ? (
                      <>
                        <video
                          ref={hlsVideoRef}
                          key={`direct-${activeVideo.video_uid}`}
                          src={
                            activeVideo.source === 'youtube' ||
                            activeVideo.url.includes('youtube.com') ||
                            activeVideo.url.includes('youtu.be')
                              ? undefined
                              : `/api/videos/stream?url=${encodeURIComponent(activeVideo.url)}`
                          }
                          poster={activeVideo.thumbnail || undefined}
                          controls
                          autoPlay
                          playsInline
                          onError={() => {
                            if (
                              activeVideo.source === 'youtube' ||
                              activeVideo.url.includes('youtube.com') ||
                              activeVideo.url.includes('youtu.be')
                            ) {
                              return
                            }
                            setPlayerError(
                              'Direct stream unavailable for this video (e.g., live stream or DRM). Switched to Embed player.',
                            )
                            if (activeVideo.embed_url) {
                              setPlayerMode('embed')
                            }
                          }}
                          className="h-full w-full bg-black"
                        />
                      </>
                    ) : activeVideo.embed_url ? (
                      <iframe
                        key={`embed-${activeVideo.embed_url}`}
                        src={activeVideo.embed_url.replace(
                          'youtube-nocookie.com',
                          'www.youtube.com',
                        )}
                        title={activeVideo.title}
                        className="h-full w-full border-0"
                        allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                        allowFullScreen
                        referrerPolicy="origin"
                      />
                    ) : (
                      <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-slate-400">
                        <Film className="h-8 w-8" />
                        <a
                          href={activeVideo.url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-indigo-300 underline"
                        >
                          Open video directly in browser
                        </a>
                      </div>
                    )}
                  </div>

                  {/* Player Metadata & Controls */}
                  <div className="border-t border-white/8 p-4">
                    {playerError && (
                      <div className="mb-2.5 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-200">
                        {playerError}
                      </div>
                    )}
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <h2 className="text-sm font-semibold text-slate-100">
                          {activeVideo.title}
                        </h2>
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-400">
                          <span>{activeVideo.channel}</span>
                          {activeVideo.duration && <span>· {activeVideo.duration}</span>}
                          {activeVideo.views && <span>· {activeVideo.views}</span>}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {onPopOutPip && (
                          <button
                            onClick={handlePopOutVideoPip}
                            title="Float video in draggable lower-right Picture-in-Picture (keeps playing when switching to Browser/Chat/Home)"
                            className="flex items-center gap-1 rounded-lg border border-indigo-400/35 bg-indigo-500/18 px-2.5 py-1 text-[10.5px] font-semibold text-indigo-200 transition hover:bg-indigo-500/30"
                          >
                            <PictureInPicture2 className="h-3.5 w-3.5" />
                            <span>PiP</span>
                          </button>
                        )}
                        <div className="flex items-center rounded-lg border border-white/10 bg-[#151929] p-0.5 text-[10.5px]">
                          <button
                            onClick={() => {
                              setPlayerError(null)
                              setPlayerMode('direct')
                            }}
                            className={`rounded-md px-2 py-1 font-medium transition ${
                              playerMode === 'direct'
                                ? 'bg-indigo-500 text-white'
                                : 'text-slate-400 hover:text-slate-200'
                            }`}
                          >
                            Direct (Ad-Free)
                          </button>
                          <button
                            onClick={() => {
                              setPlayerError(null)
                              setPlayerMode('embed')
                            }}
                            className={`rounded-md px-2 py-1 font-medium transition ${
                              playerMode === 'embed'
                                ? 'bg-indigo-500 text-white'
                                : 'text-slate-400 hover:text-slate-200'
                            }`}
                          >
                            Embed (HD)
                          </button>
                        </div>
                        <button
                          onClick={() => setTheater((t) => !t)}
                          title={theater ? 'Exit theater mode' : 'Theater mode'}
                          className="rounded-lg border border-white/10 p-1.5 text-slate-300 hover:bg-white/10"
                        >
                          {theater ? (
                            <Minimize2 className="h-3.5 w-3.5" />
                          ) : (
                            <Maximize2 className="h-3.5 w-3.5" />
                          )}
                        </button>
                        <button
                          onClick={() => setActiveVideo(null)}
                          title="Close player"
                          className="rounded-lg border border-white/10 p-1.5 text-slate-300 hover:bg-rose-500/20 hover:text-rose-200"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {/* Action Bar */}
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <button
                        disabled={summarizing}
                        onClick={handleSummarize}
                        className="flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-400 disabled:opacity-50"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        {summarizing ? 'Summarizing Locally...' : 'Summarize with Penelope'}
                      </button>

                      <button
                        onClick={handleAskInChat}
                        className="flex items-center gap-1.5 rounded-lg border border-indigo-400/30 bg-indigo-500/12 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/22"
                      >
                        <MessageSquarePlus className="h-3.5 w-3.5" />
                        Ask in Chat
                      </button>

                      {activeVideo.source === 'youtube' && (
                        <button
                          onClick={handleLoadTranscript}
                          className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-white/10"
                        >
                          <FileText className="h-3.5 w-3.5" />
                          {showTranscript ? 'Hide Transcript' : 'Transcript'}
                        </button>
                      )}

                      <button
                        onClick={() => toggleBookmark(activeVideo)}
                        className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs ${
                          bookmarkIds.has(activeVideo.video_uid)
                            ? 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                            : 'border-white/10 bg-white/5 text-slate-200 hover:bg-white/10'
                        }`}
                      >
                        {bookmarkIds.has(activeVideo.video_uid) ? (
                          <BookmarkCheck className="h-3.5 w-3.5" />
                        ) : (
                          <Bookmark className="h-3.5 w-3.5" />
                        )}
                        {bookmarkIds.has(activeVideo.video_uid) ? 'Saved' : 'Save'}
                      </button>

                      <select
                        defaultValue=""
                        onChange={(e) => {
                          if (e.target.value) {
                            handleAddToPlaylist(e.target.value, activeVideo)
                            e.target.value = ''
                          }
                        }}
                        className="rounded-lg border border-white/10 bg-[#151929] px-2.5 py-1.5 text-xs text-slate-200 outline-none"
                      >
                        <option value="">+ Add to Playlist...</option>
                        {playlists.map((pl) => (
                          <option key={pl.id} value={pl.id}>
                            {pl.name} ({pl.items.length})
                          </option>
                        ))}
                      </select>

                      <a
                        href={activeVideo.url}
                        target="_blank"
                        rel="noreferrer"
                        className="ml-auto flex items-center gap-1 rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-white/10"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                        Original
                      </a>
                    </div>

                    {playlistFeedback && (
                      <div className="mt-2 text-xs text-emerald-300">{playlistFeedback}</div>
                    )}
                  </div>
                </div>

                {/* Right Companion Panel: Local AI Summary & Transcript */}
                <div className="flex max-h-[540px] flex-col border-t border-white/8 bg-[#0c101b] p-4 lg:border-l lg:border-t-0">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
                      <Sparkles className="h-3.5 w-3.5" />
                      Penelope Local Video Companion
                    </span>
                    {summaryData?.model_used && (
                      <span className="rounded bg-white/8 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                        {summaryData.model_used}
                      </span>
                    )}
                  </div>

                  <div className="flex-1 overflow-y-auto text-xs">
                    {summaryError && (
                      <div className="mb-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-2.5 text-rose-200">
                        {summaryError}
                      </div>
                    )}

                    {summarizing && (
                      <div className="flex items-center gap-2 py-8 text-indigo-300">
                        <Sparkles className="h-4 w-4 animate-pulse" />
                        <span>Reading transcript & summarizing on your local RX 7800 XT...</span>
                      </div>
                    )}

                    {summaryData && (
                      <div className="penelope-prose text-xs">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {summaryData.summary}
                        </ReactMarkdown>
                      </div>
                    )}

                    {!summarizing && !summaryData && !showTranscript && (
                      <div className="py-8 text-center text-slate-500">
                        Click <strong className="text-slate-300">Summarize with Penelope</strong> to
                        extract timestamped key takeaways using your local LM Studio model, or open
                        the transcript below.
                      </div>
                    )}

                    {showTranscript && (
                      <div className="mt-3 border-t border-white/8 pt-3">
                        <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                          Transcript
                        </div>
                        {loadingTranscript ? (
                          <div className="text-slate-400">Fetching captions...</div>
                        ) : (
                          <pre className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-slate-300">
                            {fullTranscript}
                          </pre>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </section>
          )}

          {/* POPULAR LIVE NETWORKS WALL (Organized TV Guide + Major US Broadcast Networks) */}
          {view === 'live' && (
            <section className="rounded-2xl border border-rose-500/20 bg-[#111523] p-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                    <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-rose-500" />
                    Live TV Guide — All English IPTV &amp; Major Networks
                    {networks.length > 0 && (
                      <span className="rounded-full bg-rose-500/20 px-2 py-0.5 text-[10.5px] font-bold text-rose-200">
                        {networks.filter((n) => n.status !== 'offline').length.toLocaleString()} channels
                      </span>
                    )}
                  </h2>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    FOX, NBC, CBS, ABC, CNN, PBS, BBC &amp; the full public English-speaking IPTV
                    directory ({networks.filter((n) => n.status === 'live').length} verified LIVE ·
                    every channel auto-verified &amp; failover-healed on click).
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    disabled={verifyingSlice || checkingNetworks}
                    onClick={handleVerifyVisibleIptv}
                    className="flex items-center gap-1.5 rounded-lg border border-sky-500/35 bg-sky-500/12 px-2.5 py-1.5 text-[11px] font-semibold text-sky-200 transition hover:bg-sky-500/22 disabled:opacity-50"
                  >
                    <ShieldCheck className={`h-3.5 w-3.5 ${verifyingSlice ? 'animate-pulse' : ''}`} />
                    {verifyingSlice ? 'Verifying...' : 'Verify Visible'}
                  </button>
                  <button
                    disabled={syncingIptv || checkingNetworks}
                    onClick={handleSyncEnglishIptv}
                    className="flex items-center gap-1.5 rounded-lg border border-indigo-400/35 bg-indigo-500/12 px-2.5 py-1.5 text-[11px] font-semibold text-indigo-200 transition hover:bg-indigo-500/22 disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${syncingIptv ? 'animate-spin' : ''}`} />
                    {syncingIptv ? 'Syncing IPTV...' : 'Sync English IPTV'}
                  </button>
                  <button
                    disabled={checkingNetworks}
                    onClick={() => refreshLiveNetworks(true)}
                    className="flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/12 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-200 transition hover:bg-emerald-500/22 disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${checkingNetworks ? 'animate-spin' : ''}`} />
                    {checkingNetworks ? 'Checking Core...' : 'Check Core 185'}
                  </button>
                </div>
              </div>

              {networkNotice && (
                <div className="mb-3 flex items-center gap-2 rounded-lg border border-emerald-400/25 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <span>{networkNotice}</span>
                </div>
              )}

              {networks.length > 0 && (
                <div className="mb-3 space-y-2.5 text-[11px]">
                  {/* 1-Click Major Broadcast Network Brand Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/8 bg-[#0c101b] px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="mr-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                        TV Networks:
                      </span>
                      {MAJOR_TV_BRANDS.map((brand) => {
                        const count = networks.filter(
                          (n) => n.status !== 'offline' && brand.regex.test(n.name),
                        ).length
                        const active = networkBrandFilter === brand.id
                        return (
                          <button
                            key={brand.id}
                            onClick={() =>
                              setNetworkBrandFilter((prev) =>
                                prev === brand.id ? null : brand.id,
                              )
                            }
                            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-bold transition ${
                              active
                                ? 'bg-white text-slate-950 shadow'
                                : 'border border-white/10 bg-[#151a2b] text-slate-200 hover:border-white/25 hover:bg-[#1c233a]'
                            }`}
                          >
                            <span
                              className="h-2 w-2 rounded-full"
                              style={{ backgroundColor: brand.color }}
                            />
                            <span>{brand.label}</span>
                            <span
                              className={`text-[10px] font-medium ${
                                active ? 'text-slate-600' : 'text-slate-400'
                              }`}
                            >
                              {count}
                            </span>
                          </button>
                        )
                      })}
                      {networkBrandFilter && (
                        <button
                          onClick={() => setNetworkBrandFilter(null)}
                          className="rounded-lg px-2 py-1 text-[10.5px] font-medium text-rose-300 hover:bg-rose-500/15"
                        >
                          Clear
                        </button>
                      )}
                    </div>
                    <input
                      type="text"
                      value={networkSearch}
                      onChange={(e) => {
                        setNetworkSearch(e.target.value)
                        if (e.target.value.trim()) setNetworkBrandFilter(null)
                      }}
                      placeholder={`Search all ${networks.filter((n) => n.status !== 'offline').length.toLocaleString()} English channels...`}
                      className="w-56 rounded-lg border border-white/10 bg-[#111523] px-2.5 py-1 text-[11px] text-slate-200 placeholder-slate-500 outline-none focus:border-rose-400/50"
                    />
                  </div>

                  {/* Region & Status Filter Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                        Region:
                      </span>
                      {COUNTRY_FILTERS.map((cf) => {
                        const count = networks.filter((n) => {
                          if (networkStatusFilter === 'live' && n.status !== 'live') return false
                          if (networkStatusFilter === 'playable' && n.status === 'offline') return false
                          const cc = (n.country || 'INTL').toUpperCase()
                          if (cf.id === 'ALL') return true
                          if (cf.id === 'INTL') return !['US', 'UK', 'CA', 'AU'].includes(cc)
                          return cc === cf.id
                        }).length
                        const active = networkCountryFilter === cf.id
                        return (
                          <button
                            key={cf.id}
                            onClick={() => {
                              setNetworkCountryFilter(cf.id)
                              setNetworkBrandFilter(null)
                              if (cf.id !== 'ALL' && cf.id !== 'US' && networkCategoryFilter === 'Major US Networks') {
                                setNetworkCategoryFilter('All')
                              }
                            }}
                            className={`rounded-md px-2 py-0.5 text-[10.5px] font-medium transition ${
                              active
                                ? 'bg-indigo-500 text-white'
                                : 'border border-white/10 bg-[#151a2b] text-slate-300 hover:text-white'
                            }`}
                          >
                            {cf.label} ({count.toLocaleString()})
                          </button>
                        )
                      })}
                    </div>

                    <div className="flex items-center gap-1 rounded-lg border border-white/10 bg-[#0c101b] p-0.5 text-[10.5px]">
                      {(
                        [
                          { id: 'playable', label: 'All Playable' },
                          { id: 'live', label: `Verified Live (${networks.filter((n) => n.status === 'live').length})` },
                          { id: 'all', label: 'Include Offline' },
                        ] as const
                      ).map((st) => (
                        <button
                          key={st.id}
                          onClick={() => setNetworkStatusFilter(st.id)}
                          className={`rounded-md px-2 py-0.5 font-medium transition ${
                            networkStatusFilter === st.id
                              ? 'bg-emerald-500/25 text-emerald-200'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          {st.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Clean TV Guide Category Tabs */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {pinnedNetworkIds.length > 0 && (
                      <button
                        onClick={() => setPinnedOnlyFilter((v) => !v)}
                        className={`flex items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold transition ${
                          pinnedOnlyFilter
                            ? 'bg-amber-400 text-slate-950 ring-1 ring-amber-200'
                            : 'border border-amber-400/35 bg-amber-500/12 text-amber-200 hover:bg-amber-500/22'
                        }`}
                      >
                        <Star className="h-3 w-3 fill-current" />
                        Pinned ({pinnedNetworkIds.length})
                      </button>
                    )}
                    <button
                      onClick={() => setHdOnlyFilter((v) => !v)}
                      className={`rounded-full px-2.5 py-0.5 font-semibold transition ${
                        hdOnlyFilter
                          ? 'bg-sky-500 text-slate-950 ring-1 ring-sky-300'
                          : 'border border-sky-400/35 bg-sky-500/12 text-sky-200 hover:bg-sky-500/22'
                      }`}
                    >
                      HD ({networks.filter((n) => n.status !== 'offline' && n.is_hd).length.toLocaleString()})
                    </button>
                    {networkCategories.map((cat) => {
                      const catCount = networks.filter((n) => {
                        if (networkStatusFilter === 'live' && n.status !== 'live') return false
                        if (networkStatusFilter === 'playable' && n.status === 'offline') return false
                        if (networkCountryFilter !== 'ALL') {
                          const cc = (n.country || 'INTL').toUpperCase()
                          if (networkCountryFilter === 'INTL') {
                            if (['US', 'UK', 'CA', 'AU'].includes(cc)) return false
                          } else if (cc !== networkCountryFilter) {
                            return false
                          }
                        }
                        return cat === 'All' ? true : n.category === cat
                      }).length
                      return (
                        <button
                          key={cat}
                          onClick={() => {
                            setNetworkCategoryFilter(cat)
                            setNetworkBrandFilter(null)
                          }}
                          className={`rounded-full px-2.5 py-0.5 font-medium transition ${
                            !networkBrandFilter && networkCategoryFilter === cat
                              ? 'bg-rose-500 text-white'
                              : 'border border-white/10 bg-[#151a2b] text-slate-300 hover:text-white'
                          }`}
                        >
                          {cat} ({catCount.toLocaleString()})
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}

              {checkingNetworks && networks.length === 0 ? (
                <div className="grid gap-2.5 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                  {Array.from({ length: 8 }).map((_, i) => (
                    <div
                      key={i}
                      className="h-20 animate-pulse rounded-xl border border-white/8 bg-[#161b2c]"
                    />
                  ))}
                </div>
              ) : (
                <>
                <div className="grid gap-2.5 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                  {filteredNetworks.slice(0, visibleChannelLimit).map((net) => {
                    const isLive = net.status === 'live' && Boolean(net.video)
                    const isReady = net.status === 'ready' && Boolean(net.video)
                    const isCheckingThis = resolvingNetId === net.id
                    const isQuestionable = net.source_tier === 'questionable'
                    const isRelay = net.source_tier === 'relay'
                    const isPinned = pinnedNetworkIds.includes(net.id)
                    return (
                      <div
                        key={net.id}
                        title={net.source_note || undefined}
                        onClick={() => !isCheckingThis && handlePlayNetwork(net)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if ((e.key === 'Enter' || e.key === ' ') && !isCheckingThis) {
                            e.preventDefault()
                            handlePlayNetwork(net)
                          }
                        }}
                        className={`group flex cursor-pointer flex-col justify-between rounded-xl border p-3 text-left transition ${
                          isQuestionable
                            ? 'border-amber-400/50 bg-amber-500/8 hover:border-amber-300/70'
                            : isRelay
                              ? 'border-amber-500/25 bg-[#151a2b] hover:border-amber-400/50'
                              : isLive || isReady
                                ? 'border-white/10 bg-[#151a2b] hover:border-rose-400/45 hover:bg-[#1a2035]'
                                : 'border-white/6 bg-[#101320] opacity-75 hover:opacity-100'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex min-w-0 items-center gap-2 text-xs font-semibold text-slate-100">
                            <span
                              className="h-2.5 w-2.5 shrink-0 rounded-full"
                              style={{ backgroundColor: net.badge_color }}
                            />
                            <span className="truncate">{net.name}</span>
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              title={isPinned ? 'Unpin channel' : 'Pin channel to top'}
                              onClick={(e) => {
                                e.stopPropagation()
                                togglePinNetwork(net.id)
                              }}
                              className={`rounded p-0.5 transition ${
                                isPinned
                                  ? 'text-amber-300 hover:text-amber-200'
                                  : 'text-slate-600 opacity-0 hover:text-amber-300 group-hover:opacity-100'
                              }`}
                            >
                              <Star className={`h-3 w-3 ${isPinned ? 'fill-current' : ''}`} />
                            </button>
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                isCheckingThis
                                  ? 'bg-indigo-500/20 text-indigo-200'
                                  : isLive
                                    ? 'bg-emerald-500/15 text-emerald-300'
                                    : isReady
                                      ? 'bg-sky-500/15 text-sky-300'
                                      : 'bg-slate-700/60 text-slate-400'
                              }`}
                            >
                              {isCheckingThis
                                ? 'Verifying...'
                                : isLive
                                  ? '● LIVE'
                                  : isReady
                                    ? '▶ Ready'
                                    : 'Offline'}
                            </span>
                          </div>
                        </div>
                        <div className="mt-1.5 flex items-center justify-between gap-1.5 text-[10.5px] text-slate-400">
                          <span className="truncate">
                            {net.video?.title || `${net.category} · Click to verify & play`}
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            {net.country && net.country !== 'INTL' && (
                              <span className="rounded bg-white/8 px-1.5 py-0.5 text-[9.5px] font-semibold text-slate-300">
                                {net.country}
                              </span>
                            )}
                            {net.is_hd && net.quality && (
                              <span className="rounded bg-sky-500/18 px-1.5 py-0.5 text-[9.5px] font-bold text-sky-300">
                                {net.quality}
                              </span>
                            )}
                            {(isQuestionable || isRelay) && (
                              <span
                                className={`rounded px-1.5 py-0.5 text-[9.5px] font-semibold ${
                                  isQuestionable
                                    ? 'bg-amber-500/25 text-amber-200'
                                    : 'bg-amber-500/12 text-amber-300/90'
                                }`}
                              >
                                {isQuestionable ? 'Verify Source' : 'Public Relay'}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
                {filteredNetworks.length > visibleChannelLimit && (
                  <div className="mt-3 flex items-center justify-center gap-2">
                    <button
                      onClick={() => setVisibleChannelLimit((n) => n + 80)}
                      className="rounded-lg border border-white/12 bg-[#161b2d] px-4 py-1.5 text-xs font-semibold text-slate-200 transition hover:border-rose-400/50 hover:bg-[#1e2540]"
                    >
                      Show More Channels ({visibleChannelLimit} of {filteredNetworks.length.toLocaleString()})
                    </button>
                    {filteredNetworks.length <= 400 && (
                      <button
                        onClick={() => setVisibleChannelLimit(filteredNetworks.length)}
                        className="rounded-lg border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/10"
                      >
                        Show All {filteredNetworks.length}
                      </button>
                    )}
                  </div>
                )}
                </>
              )}

              <div className="mt-3 rounded-lg border border-white/8 bg-[#0c0f18] px-3 py-2 text-[10.5px] leading-relaxed text-slate-400">
                <strong className="text-slate-300">Research &amp; Public Stream Notice:</strong>{' '}
                Penelope only indexes publicly accessible open-internet streams and does not host,
                re-broadcast, or bypass protected/DRM channels. Streams marked{' '}
                <span className="font-medium text-amber-300">Public Relay</span> or{' '}
                <span className="font-medium text-amber-200">Verify Source</span> route via
                third-party public relays rather than official broadcaster CDNs—please verify local
                availability and rights in your jurisdiction.
              </div>
            </section>
          )}

          {/* SEARCH & CATEGORY BROWSE VIEW (Explore / Movies / TV Shows / News / LIVE) */}
          {(view === 'search' ||
            view === 'movies' ||
            view === 'tv' ||
            view === 'news' ||
            view === 'live') && (
            <>
              {searchError && (
                <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
                  {searchError}
                </div>
              )}

              {searching ? (
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {Array.from({ length: 8 }).map((_, i) => (
                    <div
                      key={i}
                      className="h-56 animate-pulse rounded-xl border border-white/8 bg-[#121624]"
                    />
                  ))}
                </div>
              ) : results.length === 0 ? (
                <div className="flex flex-col items-center justify-center rounded-2xl border border-white/8 bg-[#111522] px-6 py-10 text-center">
                  <Film className="mb-3 h-10 w-10 text-indigo-400" />
                  <h2 className="text-base font-semibold text-slate-100">
                    Penelope Video &amp; Live TV Hub
                  </h2>
                  <p className="mt-1 max-w-lg text-xs text-slate-400">
                    Jump straight into live US broadcast networks (FOX, NBC, CBS, ABC, CNN, PBS,
                    ION), full movies &amp; TV shows sorted by actual release year, or ad-free video
                    search.
                  </p>
                  <div className="mt-5 grid w-full max-w-3xl gap-2.5 text-left sm:grid-cols-2 lg:grid-cols-4">
                    <button
                      onClick={() => loadCategory('live', 'all', true)}
                      className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3.5 transition hover:border-rose-400/60 hover:bg-rose-500/18"
                    >
                      <div className="flex items-center gap-2 text-xs font-bold text-rose-200">
                        <span className="h-2 w-2 animate-pulse rounded-full bg-rose-500" />
                        Live TV Guide
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        FOX, NBC, CBS, ABC, CNN, PBS, ION + 180+ live channels
                      </p>
                    </button>
                    <button
                      onClick={() => loadCategory('movies', 'all', true)}
                      className="rounded-xl border border-indigo-400/30 bg-indigo-500/10 p-3.5 transition hover:border-indigo-400/60 hover:bg-indigo-500/18"
                    >
                      <div className="flex items-center gap-2 text-xs font-bold text-indigo-200">
                        <Clapperboard className="h-3.5 w-3.5" />
                        Full Movies
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        Sorted by actual release year (IMDb verified)
                      </p>
                    </button>
                    <button
                      onClick={() => loadCategory('tv', 'all', true)}
                      className="rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3.5 transition hover:border-emerald-400/60 hover:bg-emerald-500/18"
                    >
                      <div className="flex items-center gap-2 text-xs font-bold text-emerald-200">
                        <Tv className="h-3.5 w-3.5" />
                        TV Shows
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        Full episodes sorted by actual premiere year
                      </p>
                    </button>
                    <button
                      onClick={() => loadCategory('news', 'all', true)}
                      className="rounded-xl border border-amber-400/30 bg-amber-500/10 p-3.5 transition hover:border-amber-400/60 hover:bg-amber-500/18"
                    >
                      <div className="flex items-center gap-2 text-xs font-bold text-amber-200">
                        <Newspaper className="h-3.5 w-3.5" />
                        Breaking News
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        Latest world, US, tech &amp; market updates
                      </p>
                    </button>
                  </div>
                  <div className="mt-5 flex max-w-xl flex-wrap justify-center gap-2">
                    {QUICK_TOPICS.map((topic) => (
                      <button
                        key={topic}
                        onClick={() => runSearch(topic)}
                        className="rounded-full border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-300 transition hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-indigo-200"
                      >
                        {topic}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="space-y-3">
                  {view === 'live' && (
                    <div className="flex items-center justify-between border-t border-white/8 pt-4">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                        More Live Streams on YouTube
                      </h3>
                      <span className="text-[11px] text-slate-500">
                        {results.length} live feeds
                      </span>
                    </div>
                  )}
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                    {results.map((v) => renderVideoCard(v))}
                  </div>
                </div>
              )}
            </>
          )}

          {/* BOOKMARKS VIEW */}
          {view === 'bookmarks' && (
            <div>
              <h2 className="mb-3 text-sm font-semibold text-slate-200">
                Saved Bookmarks ({bookmarks.length})
              </h2>
              {bookmarks.length === 0 ? (
                <div className="rounded-xl border border-white/8 bg-[#121624] py-10 text-center text-xs text-slate-500">
                  No bookmarked videos yet. Click the bookmark icon on any video to save it locally.
                </div>
              ) : (
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {bookmarks.map((v) => renderVideoCard(v))}
                </div>
              )}
            </div>
          )}

          {/* PLAYLISTS VIEW */}
          {view === 'playlists' && (
            <div className="grid gap-5 lg:grid-cols-4">
              <div className="space-y-3 rounded-xl border border-white/8 bg-[#121624] p-3.5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Local Playlists
                </h3>
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={newPlaylistName}
                    onChange={(e) => setNewPlaylistName(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleCreatePlaylist()}
                    placeholder="New playlist..."
                    className="min-w-0 flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-1.5 text-xs text-slate-200 outline-none"
                  />
                  <button
                    onClick={handleCreatePlaylist}
                    className="rounded-lg bg-indigo-500 p-1.5 text-white hover:bg-indigo-400"
                  >
                    <Plus className="h-4 w-4" />
                  </button>
                </div>
                <div className="space-y-1">
                  {playlists.map((pl) => (
                    <div
                      key={pl.id}
                      onClick={() => setSelectedPlaylistId(pl.id)}
                      className={`flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-xs ${
                        activePlaylist?.id === pl.id
                          ? 'bg-indigo-500/20 text-indigo-200'
                          : 'text-slate-300 hover:bg-white/6'
                      }`}
                    >
                      <span className="truncate">
                        {pl.name} ({pl.items.length})
                      </span>
                      {pl.id !== 'pl_watch_later' && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            handleDeletePlaylist(pl.id)
                          }}
                          className="rounded p-1 text-slate-500 hover:text-rose-300"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="lg:col-span-3">
                <h2 className="mb-3 text-sm font-semibold text-slate-200">
                  {activePlaylist?.name || 'Playlist'} ({activePlaylist?.items.length || 0})
                </h2>
                {!activePlaylist || activePlaylist.items.length === 0 ? (
                  <div className="rounded-xl border border-white/8 bg-[#121624] py-10 text-center text-xs text-slate-500">
                    This playlist is empty. Add videos from Search or the player bar.
                  </div>
                ) : (
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                    {activePlaylist.items.map((v) =>
                      renderVideoCard(v, {
                        label: 'Remove',
                        onClick: () => handleRemoveFromPlaylist(activePlaylist.id, v.video_uid),
                      }),
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* HISTORY VIEW */}
          {view === 'history' && (
            <div>
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-200">
                  Local Watch History ({history.length})
                </h2>
                {history.length > 0 && (
                  <button
                    onClick={async () => {
                      await api.clearVideoHistory()
                      setHistory([])
                    }}
                    className="flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs text-rose-200 hover:bg-rose-500/20"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Clear History
                  </button>
                )}
              </div>
              {history.length === 0 ? (
                <div className="rounded-xl border border-white/8 bg-[#121624] py-10 text-center text-xs text-slate-500">
                  No watch history yet. Everything you watch is stored strictly locally on your PC.
                </div>
              ) : (
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {history.map((v) => renderVideoCard(v))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
