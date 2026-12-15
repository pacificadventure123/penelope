export interface InstalledModel {
  model_key: string
  display_name: string
  type: 'llm' | 'embedding' | string
  size_bytes: number
  size_gb: number
  params: string
  architecture: string
  quantization: string
  vision: boolean
  trained_for_tool_use: boolean
  max_context_length: number
}

export interface LoadedModel {
  identifier: string
  model_key: string
  type: string
  size_bytes: number
  context_length: number | null
  vision: boolean
  status: string
}

export interface GoogleStatus {
  configured: boolean
  client_type: string | null
  client_id_preview: string
  signed_in: boolean
  email: string
  name: string
  picture: string
  redirect_uri: string
  services: string[]
}

export interface AIActivityTask {
  id: string
  kind: string
  label: string
  model_key: string
  started_at: number
  elapsed_ms: number
}

export interface AIActivityStatus {
  active: boolean
  count: number
  label: string
  model_key: string
  kind: string
  elapsed_ms: number
  tasks: AIActivityTask[]
  recent_done: {
    label: string
    model_key: string
    kind: string
    elapsed_ms: number
    finished_at: number
  } | null
}

export interface SystemStatus {
  app_name: string
  version: string
  offline_only_llm: boolean
  web_access_enabled: boolean
  lmstudio: {
    server: {
      running: boolean
      port: number
      base_url: string
    }
    installed_models: InstalledModel[]
    loaded_models: LoadedModel[]
    estimated_vram_gb: number
    vram_budget_gb: number
    error: string | null
  }
  stats: {
    kb_sources: number
    kb_chunks: number
    memories: number
  }
  google?: GoogleStatus
  ai_activity?: AIActivityStatus
}

export interface Settings {
  assistant_name: string
  fast_model: string
  smart_model: string
  vision_model: string
  embedding_model: string
  default_route_mode: string
  context_length: number
  temperature: number
  allowed_folders: string[]
  unrestricted_filesystem: boolean
  auto_approve_readonly: boolean
  auto_extract_memory: boolean
  rag_top_k: number
  web_search_provider: string
  brave_api_key: string
  tavily_api_key: string
  searxng_url: string
  google_tools_enabled: boolean
  penelope_drive_folder_id: string
  penelope_drive_folder_name: string
  restrict_drive_to_penelope_folder: boolean
  vpn_mode: string
  vpn_proxy_url: string
  vpn_kill_switch: boolean
  system_prompt: string
}

export interface Conversation {
  id: string
  title: string
  model_override: string | null
  created_at: string
  updated_at: string
}

export interface Attachment {
  name: string
  mime: string
  data_url: string
}

export interface Citation {
  index: number
  file_path: string
  file_name: string
  chunk_index: number
  snippet: string
  score: number
}

export interface ToolEvent {
  call_id: string
  tool_name: string
  arguments: Record<string, unknown>
  decision: string
  preview?: string
  output?: string
}

export interface PendingApproval {
  approval_id: string
  call_id: string
  tool_name: string
  arguments: Record<string, unknown>
  preview: string
  resolving?: boolean
}

export interface ChatMessage {
  id: string
  conversation_id: string
  role: 'user' | 'assistant'
  content: string
  reasoning?: string | null
  model_used?: string | null
  attachments: Attachment[]
  citations: Citation[]
  tool_events: ToolEvent[]
  tokens_per_sec?: number | null
  created_at: string
}

export interface KBSource {
  id: string
  path: string
  kind: string
  file_count: number
  chunk_count: number
  last_indexed_at: string | null
}

export interface KBSearchResult {
  id: number
  file_path: string
  chunk_index: number
  content: string
  score: number
}

export interface MemoryItem {
  id: string
  content: string
  category: 'preference' | 'fact' | 'project' | 'note' | string
  pinned: boolean
  source: string
  created_at: string
  updated_at: string
}

export interface AuditEntry {
  id: number
  conversation_id: string | null
  tool_name: string
  arguments: Record<string, unknown>
  decision: string
  output_preview: string
  created_at: string
}

export interface VideoItem {
  video_uid: string
  source: string
  video_id: string
  url: string
  embed_url: string
  hls_url?: string
  title: string
  channel: string
  thumbnail: string
  duration: string
  is_live?: boolean
  release_year?: number | null
  release_source?: string
  views?: string
  published?: string
  description?: string
  saved_at?: string
  watched_at?: string
}

export interface LiveNetworkEntry {
  id: string
  name: string
  category: string
  country?: string
  logo?: string
  curated?: boolean
  geo_blocked?: boolean
  not_24_7?: boolean
  badge_color: string
  status: 'live' | 'ready' | 'offline' | string
  quality?: string
  is_hd?: boolean
  source_tier?: 'official' | 'relay' | 'questionable' | string
  source_note?: string
  checked_at: string
  healed?: boolean
  video: VideoItem | null
}

export interface VideoPlaylist {
  id: string
  name: string
  created_at: string
  items: VideoItem[]
}

export interface TailscaleExitNode {
  id: string
  ip: string
  name: string
  country: string
  city: string
  online: boolean
  active: boolean
}

export interface VPNStatus {
  mode: 'system' | 'tailscale' | 'proxy' | 'tor' | string
  vpn_active: boolean
  vpn_label: string
  kill_switch: boolean
  proxy_configured: boolean
  proxy_display: string
  system_vpn_adapters: string[]
  tailscale: {
    installed: boolean
    running: boolean
    active_exit_node: string | null
    exit_nodes: TailscaleExitNode[]
  }
  tor_installed?: boolean
  tor_running?: boolean
  exit_ip: string
  country: string
  city: string
  org: string
  error: string | null
}

export interface BrowserVideoPlayer {
  video_id: string
  title: string
  channel: string
  url: string
  hls_url?: string
  stream_url: string
  embed_url: string
  thumbnail: string
}

export interface BrowserInspector {
  response_ms: number
  cleaned_params: number
  annoyances_removed: number
  stylesheets_count: number
  images_count: number
  links_count: number
  headings: string[]
  meta_tags: Record<string, string>
  active_addons?: Record<string, boolean>
}

export interface BrowserPageResponse {
  url: string
  final_url: string
  title: string
  html: string
  reader_text: string
  blocked_trackers: number
  status_code: number
  vpn: VPNStatus
  video_player?: BrowserVideoPlayer | null
  inspector?: BrowserInspector | null
}

export interface OperatorStep {
  step: number
  thought: string
  action: string
  target?: string
  x?: number | null
  y?: number | null
  detail: string
  ms: number
  status: 'ok' | 'done' | 'paused' | 'skipped' | 'error' | string
  dry_run?: boolean
  raw_uitars?: string
}

export interface OperatorPendingApproval {
  step: number
  action: string
  thought: string
  target: string
  text: string
  keys: string[]
  reason: string
  sensitive: boolean
}

export interface OperatorStatus {
  status: 'idle' | 'running' | 'waiting_approval' | 'completed' | 'stopped' | 'error' | string
  task_id: string | null
  goal: string
  brain: 'hybrid' | 'ui_tars' | string
  model_key: string
  confirm_mode: 'sensitive' | 'every_step' | 'auto' | string
  show_overlay: boolean
  dry_run: boolean
  max_steps: number
  current_step: number
  status_message: string
  summary: string
  error: string | null
  started_at: string | null
  finished_at: string | null
  active_window: string
  detected_elements: number
  steps: OperatorStep[]
  pending_approval: OperatorPendingApproval | null
  models: {
    vision_models: InstalledModel[]
    uitars_models: InstalledModel[]
    uitars_installed: boolean
    default_hybrid_model: string
    default_uitars_model: string
    loaded_llm_keys: string[]
    uitars_hf_spec: string
  }
  monitors: Array<{
    index: number
    left: number
    top: number
    width: number
    height: number
    primary: boolean
  }>
  uitars_install: {
    running: boolean
    done: boolean
    ok: boolean
    repo: string
    log: string
    error: string | null
  }
  has_frame: boolean
  frame_ts: number
}

export interface OperatorInspectElement {
  id: number
  name: string
  control_type: string
  x: number
  y: number
  w: number
  h: number
  cx: number
  cy: number
  window: string
}

export interface CADStats {
  has_3d: boolean
  has_2d: boolean
  entities_2d: number
  width_mm: number
  depth_mm: number
  height_mm: number
  triangles: number
  vertices: number
  volume_cm3: number
  surface_area_cm2?: number
  watertight: boolean
  connected_components?: number
  material_parts?: number
  part_names?: string[]
  has_step?: boolean
  center_of_mass_mm?: [number, number, number]
  inertia_diag?: [number, number, number]
  material_masses_g?: Record<string, number>
  pla_grams?: number
  est_cost_usd?: number
  est_print_min?: number
  fits_256_bed?: boolean
}

export interface EngineeringMaterial {
  id: string
  name: string
  density_g_cm3: number
  yield_mpa: number
  cost_per_kg: number
  infill_factor: number
  category: string
}

export interface CADKernelStatus {
  opencascade_available: boolean
  kernel_name: string
  build123d_version: string
  formats_export: string[]
  formats_import: string[]
  capabilities: string[]
}

export interface CADParameter {
  name: string
  label: string
  value: number
  min: number
  max: number
  step: number
  is_int: boolean
  note?: string
}

export interface CADHistoryEntry {
  version: number
  timestamp: string
  prompt: string
  model_used: string
}

export interface CADVisualInspection {
  available: boolean
  visual_score: number
  looks_like_target: boolean
  summary: string
  defects: string[]
  fix_instructions: string
  model_used: string
  auto_repaired?: boolean
}

export interface Gen3DProvider {
  id: string
  name: string
  space: string
  supports_text: boolean
  supports_image: boolean
  requires_online: boolean
  description: string
}

export interface CADProject {
  id: string
  title: string
  prompt: string
  model_used: string
  stats: CADStats
  created_at: string
  updated_at: string
  exports: string[]
  code?: string
  parameters?: CADParameter[]
  history?: CADHistoryEntry[]
  blueprint_svg?: string
  generation_ms?: number
  auto_healed?: boolean
  quality_score?: number
  visual_inspection?: CADVisualInspection
}

export interface CADTemplate {
  id: string
  title: string
  category?: string
  prompt: string
}

export type SidebarTab =
  | 'home'
  | 'chat'
  | 'pilot'
  | 'cad'
  | 'browser'
  | 'videos'
  | 'knowledge'
  | 'memory'
  | 'settings'
