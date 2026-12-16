import type {
  AIActivityStatus,
  AppsInventoryResponse,
  Attachment,
  AuditEntry,
  BrowserPageResponse,
  CADKernelStatus,
  CADProject,
  CADTemplate,
  CADVisualInspection,
  ChatMessage,
  Conversation,
  EngineeringMaterial,
  Gen3DProvider,
  GoogleStatus,
  KBSearchResult,
  KBSource,
  LiveNetworkEntry,
  MemoryItem,
  OperatorInspectElement,
  OperatorStatus,
  Settings,
  ShopHubStatus,
  SystemStatus,
  VPNStatus,
  VideoItem,
  VideoPlaylist,
} from './types'

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`
    try {
      const data = await resp.json()
      detail = data.detail || data.message || detail
    } catch {
      detail = (await resp.text()) || detail
    }
    throw new Error(detail)
  }
  return resp.json() as Promise<T>
}

export const api = {
  getStatus: () => jsonFetch<SystemStatus>('/api/status'),

  getAiActivity: () => jsonFetch<AIActivityStatus>('/api/ai-activity'),

  setWebToggle: (enabled: boolean) =>
    jsonFetch<{ web_access_enabled: boolean }>('/api/web-toggle', {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    }),

  loadModel: (model_key: string, context_length?: number) =>
    jsonFetch<{ ok: boolean; identifier: string; estimated_vram_gb: number }>('/api/models/load', {
      method: 'POST',
      body: JSON.stringify({ model_key, context_length }),
    }),

  freeVram: (stop_server = false) =>
    jsonFetch<{ ok: boolean; estimated_vram_gb: number }>('/api/models/free-vram', {
      method: 'POST',
      body: JSON.stringify({ stop_server }),
    }),

  getSettings: () => jsonFetch<Settings>('/api/settings'),

  updateSettings: (patch: Partial<Settings>) =>
    jsonFetch<Settings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),

  listConversations: (q = '') =>
    jsonFetch<Conversation[]>(`/api/conversations${q ? `?q=${encodeURIComponent(q)}` : ''}`),

  createConversation: (title = 'New Chat') =>
    jsonFetch<Conversation>('/api/conversations', {
      method: 'POST',
      body: JSON.stringify({ title }),
    }),

  renameConversation: (id: string, title: string) =>
    jsonFetch<Conversation>(`/api/conversations/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),

  deleteConversation: (id: string) =>
    jsonFetch<{ ok: boolean }>(`/api/conversations/${id}`, { method: 'DELETE' }),

  getMessages: (conversationId: string) =>
    jsonFetch<ChatMessage[]>(`/api/conversations/${conversationId}/messages`),

  resolveApproval: (approvalId: string, approved: boolean) =>
    jsonFetch<{ ok: boolean; approved: boolean }>(`/api/approvals/${approvalId}`, {
      method: 'POST',
      body: JSON.stringify({ approved }),
    }),

  captureScreen: (monitor_index = 1) =>
    jsonFetch<{
      name: string
      path: string
      width: number
      height: number
      mime: string
      data_url: string
    }>('/api/vision/capture-screen', {
      method: 'POST',
      body: JSON.stringify({ monitor_index }),
    }),

  listKBSources: () => jsonFetch<KBSource[]>('/api/knowledge/sources'),

  indexKBPath: (path: string) =>
    jsonFetch<{
      source_id: string
      indexed_files: number
      skipped_files: number
      new_chunks: number
      total_files: number
      total_chunks: number
      errors: string[]
    }>('/api/knowledge/index-path', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),

  uploadKBFile: async (file: File) => {
    const form = new FormData()
    form.append('file', file)
    const resp = await fetch('/api/knowledge/upload', { method: 'POST', body: form })
    if (!resp.ok) {
      throw new Error((await resp.text()) || `Upload failed (${resp.status})`)
    }
    return resp.json()
  },

  deleteKBSource: (id: string) =>
    jsonFetch<{ ok: boolean }>(`/api/knowledge/sources/${id}`, { method: 'DELETE' }),

  searchKB: (query: string, top_k = 5) =>
    jsonFetch<KBSearchResult[]>('/api/knowledge/search', {
      method: 'POST',
      body: JSON.stringify({ query, top_k }),
    }),

  listMemories: () => jsonFetch<MemoryItem[]>('/api/memories'),

  addMemory: (content: string, category = 'fact', pinned = false) =>
    jsonFetch<MemoryItem>('/api/memories', {
      method: 'POST',
      body: JSON.stringify({ content, category, pinned }),
    }),

  updateMemory: (
    id: string,
    patch: { content?: string; category?: string; pinned?: boolean },
  ) =>
    jsonFetch<MemoryItem>(`/api/memories/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),

  deleteMemory: (id: string) =>
    jsonFetch<{ ok: boolean }>(`/api/memories/${id}`, { method: 'DELETE' }),

  getAuditLog: (limit = 40) => jsonFetch<AuditEntry[]>(`/api/audit?limit=${limit}`),

  getGoogleStatus: () => jsonFetch<GoogleStatus>('/api/google/status'),

  uploadGoogleCredentials: async (file: File): Promise<GoogleStatus> => {
    const form = new FormData()
    form.append('file', file)
    const resp = await fetch('/api/google/credentials/upload', { method: 'POST', body: form })
    if (!resp.ok) {
      let detail = `Upload failed (${resp.status})`
      try {
        const d = await resp.json()
        detail = d.detail || detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return resp.json()
  },

  saveGoogleManualCredentials: (client_id: string, client_secret: string) =>
    jsonFetch<GoogleStatus>('/api/google/credentials/manual', {
      method: 'POST',
      body: JSON.stringify({ client_id, client_secret }),
    }),

  clearGoogleCredentials: () =>
    jsonFetch<GoogleStatus>('/api/google/credentials', { method: 'DELETE' }),

  getGoogleAuthUrl: () =>
    jsonFetch<{ auth_url: string; redirect_uri: string }>('/api/google/auth-url'),

  disconnectGoogle: () =>
    jsonFetch<GoogleStatus>('/api/google/disconnect', { method: 'POST' }),

  verifyPenelopeDriveFolder: () =>
    jsonFetch<{
      folder_id: string
      folder_name: string
      web_link: string
      is_private: boolean
      file_count: number
      shared_children: string[]
    }>('/api/google/penelope-folder/verify', { method: 'POST' }),

  // ---------- Video Search Browser ----------
  searchVideos: (params: {
    q: string
    source?: string
    duration?: string
    sort?: string
    live_only?: boolean
    limit?: number
  }) => {
    const qs = new URLSearchParams({
      q: params.q,
      source: params.source || 'all',
      duration: params.duration || 'any',
      sort: params.sort || 'relevance',
      live_only: params.live_only ? 'true' : 'false',
      limit: String(params.limit || 24),
    })
    return jsonFetch<VideoItem[]>(`/api/videos/search?${qs.toString()}`)
  },

  browseVideos: (
    category: 'movies' | 'tv' | 'news' | 'live',
    subfilter = 'all',
    sort = '',
    limit = 24,
  ) => {
    const qs = new URLSearchParams({
      category,
      subfilter,
      limit: String(limit),
    })
    if (sort) qs.set('sort', sort)
    return jsonFetch<VideoItem[]>(`/api/videos/browse?${qs.toString()}`)
  },

  listLiveNetworks: (forceRecheck = false, includeDirectory = true) =>
    jsonFetch<LiveNetworkEntry[]>(
      `/api/videos/live-networks?force_recheck=${forceRecheck ? 'true' : 'false'}&include_directory=${includeDirectory ? 'true' : 'false'}`,
    ),

  syncEnglishIptv: (force = true) =>
    jsonFetch<{
      total: number
      verified_live: number
      verified_offline: number
      unverified: number
      synced_at: string
      by_country: Record<string, number>
      by_category: Record<string, number>
    }>(`/api/videos/iptv-english/sync?force=${force ? 'true' : 'false'}`, {
      method: 'POST',
    }),

  verifyEnglishIptv: (params: {
    category?: string
    country?: string
    channel_ids?: string[]
    only_unverified?: boolean
    limit?: number
  }) =>
    jsonFetch<{
      checked: number
      live: number
      offline: number
      stats: { total: number; verified_live: number; verified_offline: number; unverified: number }
    }>('/api/videos/iptv-english/verify', {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  resolveLiveNetwork: (networkId: string) =>
    jsonFetch<LiveNetworkEntry>(
      `/api/videos/live-networks/${encodeURIComponent(networkId)}/resolve`,
      { method: 'POST' },
    ),

  getVideoTranscript: (videoId: string) =>
    jsonFetch<{
      video_id: string
      segment_count: number
      timestamped_text: string
      plain_text: string
    }>(`/api/videos/transcript/${encodeURIComponent(videoId)}`),

  summarizeVideo: (video: VideoItem) =>
    jsonFetch<{
      summary: string
      has_transcript: boolean
      model_used: string
      transcript_excerpt: string
    }>('/api/videos/summarize', {
      method: 'POST',
      body: JSON.stringify({
        video_id: video.video_id,
        title: video.title,
        channel: video.channel,
        url: video.url,
        description: video.description || '',
      }),
    }),

  listVideoBookmarks: () => jsonFetch<VideoItem[]>('/api/videos/bookmarks'),

  saveVideoBookmark: (video: VideoItem) =>
    jsonFetch<VideoItem>('/api/videos/bookmarks', {
      method: 'POST',
      body: JSON.stringify(video),
    }),

  deleteVideoBookmark: (videoUid: string) =>
    jsonFetch<{ ok: boolean }>(`/api/videos/bookmarks/${encodeURIComponent(videoUid)}`, {
      method: 'DELETE',
    }),

  listVideoHistory: () => jsonFetch<VideoItem[]>('/api/videos/history'),

  recordVideoWatch: (video: VideoItem) =>
    jsonFetch<VideoItem>('/api/videos/history', {
      method: 'POST',
      body: JSON.stringify(video),
    }),

  clearVideoHistory: () =>
    jsonFetch<{ ok: boolean }>('/api/videos/history', { method: 'DELETE' }),

  listVideoPlaylists: () => jsonFetch<VideoPlaylist[]>('/api/videos/playlists'),

  createVideoPlaylist: (name: string) =>
    jsonFetch<VideoPlaylist>('/api/videos/playlists', {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),

  deleteVideoPlaylist: (playlistId: string) =>
    jsonFetch<{ ok: boolean }>(`/api/videos/playlists/${encodeURIComponent(playlistId)}`, {
      method: 'DELETE',
    }),

  addVideoToPlaylist: (playlistId: string, video: VideoItem) =>
    jsonFetch<VideoItem>(`/api/videos/playlists/${encodeURIComponent(playlistId)}/items`, {
      method: 'POST',
      body: JSON.stringify(video),
    }),

  removeVideoFromPlaylist: (playlistId: string, videoUid: string) =>
    jsonFetch<{ ok: boolean }>(
      `/api/videos/playlists/${encodeURIComponent(playlistId)}/items/${encodeURIComponent(videoUid)}`,
      { method: 'DELETE' },
    ),

  // ---------- Private Browser & Real VPN ----------
  getVPNStatus: (lookupIp = true) =>
    jsonFetch<VPNStatus>(`/api/vpn/status?lookup_ip=${lookupIp ? 'true' : 'false'}`),

  updateVPNConfig: (payload: {
    vpn_mode: string
    vpn_proxy_url: string
    vpn_kill_switch: boolean
  }) =>
    jsonFetch<VPNStatus>('/api/vpn/config', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  setTailscaleExitNode: (exit_node: string) =>
    jsonFetch<VPNStatus>('/api/vpn/tailscale-exit-node', {
      method: 'POST',
      body: JSON.stringify({ exit_node }),
    }),

  torConnect: () => jsonFetch<VPNStatus>('/api/vpn/tor/connect', { method: 'POST' }),

  torDisconnect: () => jsonFetch<VPNStatus>('/api/vpn/tor/disconnect', { method: 'POST' }),

  torNewIp: () => jsonFetch<VPNStatus>('/api/vpn/tor/new-ip', { method: 'POST' }),

  browserNavigate: (payload: {
    target: string
    block_images: boolean
    reader_mode: boolean
    addons?: Record<string, boolean>
  }) =>
    jsonFetch<BrowserPageResponse>('/api/browser/navigate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  browserLaunchEphemeral: (url: string) =>
    jsonFetch<{
      ok: boolean
      browser: string
      url: string
      proxy_applied: boolean
      vpn_label: string
      ephemeral_profiles_count: number
    }>('/api/browser/launch-ephemeral', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),

  browserBurnSession: () =>
    jsonFetch<{
      ok: boolean
      windows_closed: number
      profiles_wiped: number
      remaining_locked: number
    }>('/api/browser/burn', { method: 'POST' }),

  browserSummarizePage: (payload: { title: string; url: string; text: string }) =>
    jsonFetch<{ summary: string; model_used: string }>('/api/browser/summarize', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Penelope Pilot (Local Windows Desktop Operator + UI-TARS)
  getOperatorStatus: () => jsonFetch<OperatorStatus>('/api/operator/status'),

  inspectDesktop: (monitorIndex = 1, includeUia = true) =>
    jsonFetch<{
      width: number
      height: number
      active_window: string
      element_count: number
      elements: OperatorInspectElement[]
      captured_at: number
    }>(
      `/api/operator/inspect?monitor_index=${monitorIndex}&include_uia=${includeUia ? 'true' : 'false'}`,
      { method: 'POST' },
    ),

  startOperator: (payload: {
    goal: string
    brain: 'hybrid' | 'ui_tars'
    model_key?: string
    confirm_mode?: 'sensitive' | 'every_step' | 'auto'
    show_overlay?: boolean
    dry_run?: boolean
    max_steps?: number
    monitor_index?: number
  }) =>
    jsonFetch<OperatorStatus>('/api/operator/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  stopOperator: () =>
    jsonFetch<{ ok: boolean; status: string; reason: string }>('/api/operator/stop', {
      method: 'POST',
    }),

  approveOperator: (decision: 'approve' | 'skip' | 'abort') =>
    jsonFetch<{ ok: boolean; decision?: string; detail?: string }>('/api/operator/approve', {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),

  installUiTars: () =>
    jsonFetch<OperatorStatus['uitars_install']>('/api/operator/ui-tars/install', {
      method: 'POST',
    }),

  // Penelope CAD Studio (Local Prompt-to-3D/2D CAD + OpenCASCADE B-Rep)
  getCadKernelStatus: () => jsonFetch<CADKernelStatus>('/api/cad/kernel-status'),

  listCadMaterials: () => jsonFetch<EngineeringMaterial[]>('/api/cad/materials'),

  importCadFile: async (file: File): Promise<CADProject> => {
    const form = new FormData()
    form.append('file', file)
    const resp = await fetch('/api/cad/import', { method: 'POST', body: form })
    if (!resp.ok) {
      let detail = `CAD import failed (${resp.status})`
      try {
        const data = await resp.json()
        detail = data.detail || detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return resp.json() as Promise<CADProject>
  },

  applyCadDirectOp: (
    projectId: string,
    payload: {
      op: string
      factor?: number
      axis?: string
      radius?: number
      length?: number
      thickness?: number
      open_face?: string
      count?: number
      dx?: number
      dy?: number
      dz?: number
    },
  ) =>
    jsonFetch<CADProject>(`/api/cad/projects/${encodeURIComponent(projectId)}/op`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  sketchTo3d: (payload: {
    title: string
    plane: 'XY' | 'XZ' | 'YZ'
    operation: 'extrude' | 'revolve'
    depth: number
    bevel: number
    shapes: Array<Record<string, unknown>>
  }) =>
    jsonFetch<CADProject>('/api/cad/sketch-to-3d', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listCadTemplates: () => jsonFetch<CADTemplate[]>('/api/cad/templates'),

  listCadProjects: () => jsonFetch<CADProject[]>('/api/cad/projects'),

  getCadProject: (id: string) =>
    jsonFetch<CADProject>(`/api/cad/projects/${encodeURIComponent(id)}`),

  deleteCadProject: (id: string) =>
    jsonFetch<{ ok: boolean; id: string }>(`/api/cad/projects/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  buildCadTemplate: (templateId: string) =>
    jsonFetch<CADProject>(`/api/cad/templates/${encodeURIComponent(templateId)}`, {
      method: 'POST',
    }),

  enhanceCadPrompt: (payload: {
    prompt: string
    design_mode?: '3d_solid' | '3d_print' | '2d_drawing'
    existing_code?: string
    model_key?: string
  }) =>
    jsonFetch<{
      enhanced_prompt: string
      original_prompt: string
      model_used: string
      elapsed_ms: number
    }>('/api/cad/enhance-prompt', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  generateCadFromPrompt: (payload: {
    prompt: string
    existing_code?: string
    project_id?: string | null
    model_key?: string
    design_mode?: '3d_solid' | '3d_print' | '2d_drawing'
    quality?: 'draft' | 'standard' | 'ultra'
    use_vision_critic?: boolean
    engine_mode?: 'auto' | 'ai_3d' | 'brep_llm' | 'presets'
    gen3d_provider?: string
    gen3d_custom_url?: string
    hf_token?: string
  }) =>
    jsonFetch<CADProject>('/api/cad/generate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  visualInspectCad: (projectId: string, auto_fix = false) =>
    jsonFetch<{
      inspection: CADVisualInspection
      project: CADProject
      repaired: boolean
    }>(`/api/cad/projects/${encodeURIComponent(projectId)}/visual-inspect`, {
      method: 'POST',
      body: JSON.stringify({ auto_fix }),
    }),

  listGen3dProviders: () => jsonFetch<Gen3DProvider[]>('/api/cad/gen3d/providers'),

  listCadDesktopApps: () =>
    jsonFetch<{
      apps: Array<{
        id: string
        name: string
        format: string
        role: string
        installed: boolean
        path: string
      }>
    }>('/api/cad/desktop-apps'),

  openCadInDesktopApp: (projectId: string, appId: string) =>
    jsonFetch<{ ok: boolean; app_id: string; app_name: string; file: string; format: string }>(
      `/api/cad/projects/${encodeURIComponent(projectId)}/open-in-app`,
      {
        method: 'POST',
        body: JSON.stringify({ app_id: appId }),
      },
    ),

  attachCadFeature: (
    projectId: string,
    payload: {
      feature_type: 'tow_hook' | 'mounting_tab' | 'boss' | 'hole' | 'slice_bottom'
      x: number
      y: number
      z: number
      nx: number
      ny: number
      nz: number
      size_mm?: number
      protrusion_mm?: number
      material?: string
    },
  ) =>
    jsonFetch<CADProject>(`/api/cad/projects/${encodeURIComponent(projectId)}/attach-feature`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  generateGen3dMesh: async (payload: {
    prompt: string
    provider: string
    custom_url?: string
    target_length_mm?: number
    with_texture?: boolean
    hf_token?: string
    image?: File | null
  }): Promise<CADProject> => {
    const form = new FormData()
    form.append('prompt', payload.prompt || '')
    form.append('provider', payload.provider || 'auto_studio')
    form.append('custom_url', payload.custom_url || '')
    form.append('target_length_mm', String(payload.target_length_mm || 160))
    form.append('with_texture', payload.with_texture === false ? 'false' : 'true')
    if (payload.hf_token) form.append('hf_token', payload.hf_token)
    if (payload.image) form.append('image', payload.image)
    const resp = await fetch('/api/cad/gen3d/generate', { method: 'POST', body: form })
    if (!resp.ok) {
      let detail = `Generative 3D failed (${resp.status})`
      try {
        const d = await resp.json()
        detail = d.detail || detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return resp.json() as Promise<CADProject>
  },

  runCadCode: (payload: {
    code: string
    project_id?: string | null
    title?: string
    prompt?: string
  }) =>
    jsonFetch<CADProject>('/api/cad/run-code', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateCadParams: (projectId: string, params: Record<string, number>) =>
    jsonFetch<CADProject>(`/api/cad/projects/${encodeURIComponent(projectId)}/params`, {
      method: 'POST',
      body: JSON.stringify({ params }),
    }),

  restoreCadVersion: (projectId: string, version: number) =>
    jsonFetch<CADProject>(
      `/api/cad/projects/${encodeURIComponent(projectId)}/restore/${version}`,
      { method: 'POST' },
    ),

  // Unified Shop Hub & Custom Apps Cleanup
  getShopHubStatus: () => jsonFetch<ShopHubStatus>('/api/hub/shop/status'),

  sendShopDogChat: (message: string, mode = 'smart') =>
    jsonFetch<{ reply: string; source: string; snapshot?: Record<string, unknown> }>(
      '/api/hub/shop/shopdog/chat',
      {
        method: 'POST',
        body: JSON.stringify({ message, mode }),
      },
    ),

  restartShopDog: () =>
    jsonFetch<{ ok: boolean; stderr?: string }>('/api/hub/shop/shopdog/restart', {
      method: 'POST',
    }),

  getAppsInventory: () => jsonFetch<AppsInventoryResponse>('/api/hub/apps/inventory'),

  performAppAction: (appId: string, action: string) =>
    jsonFetch<{ ok: boolean; message: string; moved?: string[] }>('/api/hub/apps/action', {
      method: 'POST',
      body: JSON.stringify({ app_id: appId, action }),
    }),

  // Live Paint Studio & Human Paint Speed Slider
  getPaintSpeed: () =>
    jsonFetch<{ speed: number; instant: boolean; updated_at: number; studio_window_open: boolean }>(
      '/api/operator/paint/speed',
    ),

  setPaintSpeed: (speed: number, instant = false) =>
    jsonFetch<{ speed: number; instant: boolean; updated_at: number; studio_window_open: boolean }>(
      '/api/operator/paint/speed',
      {
        method: 'POST',
        body: JSON.stringify({ speed, instant }),
      },
    ),

  openLivePaintStudio: () =>
    jsonFetch<{ ok: boolean; speed: number; instant: boolean }>('/api/operator/paint/studio/open', {
      method: 'POST',
    }),

  paintPortraitLive: (payload: {
    subject: string
    mode?: 'turbo' | 'studio' | 'gallery'
    lighting?: string
    pose?: string
    seed?: number
    show_in_paint?: boolean
    paint_speed?: number
    instant?: boolean
  }) =>
    jsonFetch<{
      ok: boolean
      image_path: string
      shown_in_paint: boolean
      meta: Record<string, unknown>
    }>('/api/operator/paint/portrait', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Universal Penelope Paint & Picture Studio
  createPainting: (payload: {
    prompt: string
    style?: string
    aspect?: string
    mode?: 'turbo' | 'studio' | 'gallery'
    lighting?: string
    seed?: number
    show_on_monitor2?: boolean
    paint_speed?: number
    instant?: boolean
  }) =>
    jsonFetch<{
      filename: string
      image_url: string
      image_path: string
      subject: string
      category: string
      style: string
      aspect: string
      width: number
      height: number
      elapsed_s: number
      shown_on_monitor2: boolean
    }>('/api/paint/create', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getPaintGallery: (limit = 16) =>
    jsonFetch<{
      items: Array<{
        filename: string
        image_url: string
        subject: string
        category: string
        style: string
        aspect: string
        elapsed_s?: number
        created_at?: number
      }>
    }>(`/api/paint/gallery?limit=${limit}`),

  replayPaintingOnMonitor2: (filename: string, banner = '', speed?: number, instant?: boolean) =>
    jsonFetch<{ ok: boolean; window_active: boolean }>('/api/paint/replay-monitor2', {
      method: 'POST',
      body: JSON.stringify({ filename, banner, speed, instant }),
    }),

  openPaintingInMsPaint: (filename: string) =>
    jsonFetch<{ ok: boolean; file: string }>('/api/paint/open-mspaint', {
      method: 'POST',
      body: JSON.stringify({ filename }),
    }),

  clearOperatorHistory: () =>
    jsonFetch<{ ok: boolean; detail?: string }>('/api/operator/clear', {
      method: 'POST',
    }),
}

export interface StreamCallbacks {
  onEvent: (event: string, data: Record<string, unknown>) => void
  signal?: AbortSignal
}

export async function streamChat(
  payload: {
    conversation_id: string
    message: string
    attachments: Attachment[]
    route_mode: string
    deep_think: boolean
    use_rag: boolean
    use_tools: boolean
  },
  callbacks: StreamCallbacks,
): Promise<void> {
  const resp = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: callbacks.signal,
  })
  if (!resp.ok || !resp.body) {
    const text = await resp.text()
    throw new Error(text || `Stream error (${resp.status})`)
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    // Split SSE frames separated by double newline
    const frames = buffer.split('\n\n')
    buffer = frames.pop() ?? ''

    for (const frame of frames) {
      let evName = 'message'
      const dataLines: string[] = []
      for (const line of frame.split('\n')) {
        if (line.startsWith('event:')) {
          evName = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trim())
        }
      }
      if (!dataLines.length) continue
      try {
        const parsed = JSON.parse(dataLines.join('\n'))
        callbacks.onEvent(evName, parsed)
      } catch {
        // Ignore malformed frame
      }
    }
  }
}
